"""Naver Stock / Finance DataProvider with FinanceDataReader & pykrx fallback.

Covers 2026 Naver Stock endpoints (`stock.naver.com/api`, `m.stock.naver.com/api`,
`fchart.stock.naver.com`) with Graceful Degradation so partial failures never
abort the batch pipeline.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any

import FinanceDataReader as fdr
import pandas as pd
from bs4 import BeautifulSoup

from src.config import KST, HttpConfig
from src.providers.base import (
    DataProvider,
    InvestorKind,
    RankingKind,
    RawSectorConstituent,
    RawSectorGroup,
    SectorGroupKind,
    StockOverviewInfo,
)
from src.schemas import (
    DisclosureItem,
    FxPulse,
    IndexPulse,
    InvestorFlowPoint,
    MarketBreadth,
    MarketInvestorFlow,
    MarketPulse,
    MarketStatus,
    MarketType,
    NewsHeadline,
    RankedStockItem,
)
from src.utils.filters import (
    classify_security,
    krw_to_100m,
    million_krw_to_100m,
    parse_float,
    parse_int,
)
from src.utils.http import PoliteHttpClient

logger = logging.getLogger(__name__)

FCHART_ROW_RE = re.compile(r'<item\s+data="([^"]+)"\s*/>')


def _normalize_market_status(raw_status: str | None) -> MarketStatus:
    status = (raw_status or "").upper().strip()
    if status == "OPEN":
        return "OPEN"
    if status in ("CLOSE", "CLOSED"):
        return "CLOSE"
    if "PRE" in status:
        return "PRE_MARKET"
    if "POST" in status or "AFTER" in status:
        return "POST_MARKET"
    return "UNKNOWN"


def _format_ymd(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return raw


class NaverDataProvider(DataProvider):
    """Primary zero-cost KRX data collector backed by Naver Stock + FDR fallback."""

    provider_name = "naver"

    def __init__(self, http_config: HttpConfig | None = None) -> None:
        super().__init__()
        self.http = PoliteHttpClient(http_config)

    # ------------------------------------------------------------------
    # 1. Market Pulse (KOSPI / KOSDAQ / Breadth / Investor / FX)
    # ------------------------------------------------------------------

    def _fetch_single_index_pulse(
        self,
        index_code: MarketType,
        *,
        is_market_close: bool,
    ) -> tuple[IndexPulse, MarketStatus]:
        name = "코스피" if index_code == "KOSPI" else "코스닥"
        today_str = dt.datetime.now(tz=KST).strftime("%Y-%m-%d")

        try:
            basic = self.http.get_json(
                f"https://m.stock.naver.com/api/index/{index_code}/basic",
                referer="https://m.stock.naver.com/",
            )
            integ = self.http.get_json(
                f"https://m.stock.naver.com/api/index/{index_code}/integration",
                referer="https://m.stock.naver.com/",
            )

            price = parse_float(basic.get("closePrice"))
            raw_change = parse_float(basic.get("compareToPreviousClosePrice"))
            cmp_info = basic.get("compareToPreviousPrice") or {}
            if cmp_info.get("name") in ("FALLING", "LOWER_LIMIT") and raw_change > 0:
                raw_change = -raw_change
            change_pct = parse_float(basic.get("fluctuationsRatio"))
            if cmp_info.get("name") in ("FALLING", "LOWER_LIMIT") and change_pct > 0:
                change_pct = -change_pct

            market_status = _normalize_market_status(basic.get("marketStatus"))

            info_map: dict[str, str] = {
                entry.get("code", ""): entry.get("value", "")
                for entry in (integ.get("totalInfos") or [])
                if isinstance(entry, dict)
            }

            up_down = integ.get("upDownStockInfo") or {}
            upper = parse_int(up_down.get("upperCount"))
            rising = parse_int(up_down.get("riseCount"))
            steady = parse_int(up_down.get("steadyCount"))
            falling = parse_int(up_down.get("fallCount"))
            lower = parse_int(up_down.get("lowerCount"))
            total_issues = upper + rising + steady + falling + lower
            advance_ratio = (
                round((upper + rising) / total_issues, 4) if total_issues > 0 else 0.5
            )

            deal = integ.get("dealTrendInfo") or {}
            investor_flow = MarketInvestorFlow(
                bizdate=_format_ymd(str(deal.get("bizdate") or today_str)),
                foreign_100m=parse_float(deal.get("foreignValue")),
                institution_100m=parse_float(deal.get("institutionalValue")),
                individual_100m=parse_float(deal.get("personalValue")),
                is_provisional=not is_market_close and market_status != "CLOSE",
            )

            pulse = IndexPulse(
                code=index_code,
                name=name,
                price=price,
                change=raw_change,
                change_pct=change_pct,
                open_price=parse_float(info_map.get("openPrice")) or None,
                high_price=parse_float(info_map.get("highPrice")) or None,
                low_price=parse_float(info_map.get("lowPrice")) or None,
                traded_at=basic.get("localTradedAt"),
                breadth=MarketBreadth(
                    upper_limit=upper,
                    rising=rising,
                    steady=steady,
                    falling=falling,
                    lower_limit=lower,
                    advance_ratio=advance_ratio,
                ),
                investor_flow=investor_flow,
            )
            return pulse, market_status

        except Exception as exc:
            logger.warning("Naver index pulse failed for %s (%s); trying FDR fallback", index_code, exc)
            fdr_symbol = "KS11" if index_code == "KOSPI" else "KQ11"
            try:
                start_d = (dt.datetime.now(tz=KST) - dt.timedelta(days=14)).strftime("%Y-%m-%d")
                df = fdr.DataReader(fdr_symbol, start_d)
                if df is not None and not df.empty:
                    last = df.iloc[-1]
                    prev_close = float(df.iloc[-2]["Close"]) if len(df) >= 2 else float(last["Close"])
                    close_val = float(last["Close"])
                    diff = round(close_val - prev_close, 2)
                    pct = round((diff / prev_close) * 100.0, 2) if prev_close else 0.0
                    self.record_warning(
                        f"market_pulse.{index_code.lower()}",
                        f"Naver index API degraded ({exc}); used FinanceDataReader fallback.",
                        fallback_used=True,
                    )
                    return (
                        IndexPulse(
                            code=index_code,
                            name=name,
                            price=close_val,
                            change=diff,
                            change_pct=pct,
                            open_price=float(last.get("Open", close_val)),
                            high_price=float(last.get("High", close_val)),
                            low_price=float(last.get("Low", close_val)),
                            breadth=MarketBreadth(),
                            investor_flow=MarketInvestorFlow(
                                bizdate=today_str,
                                is_provisional=not is_market_close,
                            ),
                        ),
                        "UNKNOWN",
                    )
            except Exception as fdr_exc:
                logger.error("FDR fallback also failed for %s: %s", index_code, fdr_exc)

            self.record_warning(
                f"market_pulse.{index_code.lower()}",
                f"Failed to load {index_code} pulse: {exc}",
                fallback_used=False,
            )
            return (
                IndexPulse(
                    code=index_code,
                    name=name,
                    price=0.0,
                    change=0.0,
                    change_pct=0.0,
                    breadth=MarketBreadth(),
                    investor_flow=MarketInvestorFlow(bizdate=today_str),
                ),
                "UNKNOWN",
            )

    def _fetch_usd_krw(self) -> FxPulse | None:
        try:
            payload = self.http.get_json(
                "https://m.stock.naver.com/front-api/marketIndex/productDetail",
                params={"category": "exchange", "reutersCode": "FX_USDKRW"},
                referer="https://m.stock.naver.com/",
            )
            res = payload.get("result") or {}
            rate = parse_float(res.get("closePrice"))
            if rate <= 0:
                raise ValueError("Empty closePrice in FX_USDKRW")
            return FxPulse(
                pair="USD/KRW",
                rate=rate,
                change=parse_float(res.get("fluctuations")),
                change_pct=parse_float(res.get("fluctuationsRatio")),
                traded_at=res.get("localTradedAt"),
            )
        except Exception as exc:
            logger.warning("Naver FX_USDKRW failed (%s); trying FDR USD/KRW fallback", exc)
            try:
                start_d = (dt.datetime.now(tz=KST) - dt.timedelta(days=14)).strftime("%Y-%m-%d")
                df = fdr.DataReader("USD/KRW", start_d)
                if df is not None and not df.empty:
                    last = df.iloc[-1]
                    prev_c = float(df.iloc[-2]["Close"]) if len(df) >= 2 else float(last["Close"])
                    rate = round(float(last["Close"]), 2)
                    diff = round(rate - prev_c, 2)
                    pct = round((diff / prev_c) * 100.0, 2) if prev_c else 0.0
                    self.record_warning(
                        "market_pulse.usd_krw",
                        f"Naver FX degraded ({exc}); used FinanceDataReader USD/KRW.",
                        fallback_used=True,
                    )
                    return FxPulse(pair="USD/KRW", rate=rate, change=diff, change_pct=pct)
            except Exception as fdr_exc:
                logger.warning("FDR USD/KRW fallback failed: %s", fdr_exc)

            self.record_warning(
                "market_pulse.usd_krw",
                f"USD/KRW quote unavailable: {exc}",
                fallback_used=False,
            )
            return None

    def fetch_market_pulse(
        self,
        *,
        is_market_close: bool = False,
    ) -> tuple[MarketPulse, MarketStatus]:
        kospi, kospi_status = self._fetch_single_index_pulse(
            "KOSPI", is_market_close=is_market_close
        )
        kosdaq, kosdaq_status = self._fetch_single_index_pulse(
            "KOSDAQ", is_market_close=is_market_close
        )
        usd_krw = self._fetch_usd_krw()
        effective_status = kospi_status if kospi_status != "UNKNOWN" else kosdaq_status
        return MarketPulse(kospi=kospi, kosdaq=kosdaq, usd_krw=usd_krw), effective_status

    # ------------------------------------------------------------------
    # 2. Money Flow Rankings (Trading Value & Volume Surge)
    # ------------------------------------------------------------------

    def fetch_money_flow_rankings(
        self,
        market: MarketType,
        ranking_kind: RankingKind,
        *,
        limit: int = 50,
    ) -> list[RankedStockItem]:
        listing_type = (
            "tradingValueDesc"
            if ranking_kind == "TRADING_VALUE"
            else "tradingVolumeIncreaseRateDesc"
        )
        try:
            payload = self.http.get_json(
                "https://stock.naver.com/api/domestic/market/stock/ranking",
                params={
                    "exchangeType": "krx",
                    "marketType": market,
                    "listingType": listing_type,
                    "pageSize": min(max(limit, 10), 100),
                },
                referer="https://stock.naver.com/market/stock/kr/stocklist/trading",
            )
            raw_items: list[dict[str, Any]] = payload.get("items") or []
            results: list[RankedStockItem] = []

            for raw in raw_items[:limit]:
                code = str(raw.get("itemCode") or "").strip()
                name = str(raw.get("itemName") or "").strip()
                if not code or not name:
                    continue

                krx_quote = raw.get("krx") or {}
                sec_type, is_excluded = classify_security(
                    code,
                    name,
                    stock_end_type=raw.get("stockEndType"),
                )

                price = parse_float(krx_quote.get("currentPrice"))
                change = parse_float(krx_quote.get("changePrice"))
                change_pct = parse_float(krx_quote.get("changeRate"))
                movement = str(krx_quote.get("priceMovement") or "").lower()
                if "fall" in movement or "lower" in movement:
                    if change > 0:
                        change = -change
                    if change_pct > 0:
                        change_pct = -change_pct

                volume = parse_int(krx_quote.get("tradingVolume"))
                prev_volume = parse_int(raw.get("prevTradingVolume"))
                if prev_volume > 0 and volume > 0:
                    vol_surge_pct = round((volume / prev_volume) * 100.0, 1)
                else:
                    inc_rate = parse_float(raw.get("tradingVolumeIncreaseRate"))
                    vol_surge_pct = round(max(0.0, 100.0 + inc_rate), 1)

                results.append(
                    RankedStockItem(
                        code=code,
                        name=name,
                        market=market,
                        security_type=sec_type,
                        is_etf_etn_spac=is_excluded,
                        price=price,
                        change=change,
                        change_pct=change_pct,
                        open_price=parse_float(krx_quote.get("openingPrice")),
                        high_price=parse_float(krx_quote.get("highPrice")),
                        low_price=parse_float(krx_quote.get("lowPrice")),
                        volume=volume,
                        prev_volume=prev_volume,
                        volume_surge_pct=vol_surge_pct,
                        trading_value_100m=krw_to_100m(parse_float(krx_quote.get("tradingValue"))),
                        market_cap_100m=krw_to_100m(parse_float(krx_quote.get("marketCap"))),
                        foreign_hold_pct=parse_float(raw.get("foreignHoldRatio")),
                    )
                )
            return results

        except Exception as exc:
            logger.warning("Money flow ranking (%s/%s) failed: %s", market, ranking_kind, exc)
            self.record_warning(
                f"money_flow.{ranking_kind.lower()}.{market.lower()}",
                f"Failed to fetch {market} {ranking_kind}: {exc}",
            )
            return []

    # ------------------------------------------------------------------
    # 3. Sectors & Themes (Industry / Theme + Constituents)
    # ------------------------------------------------------------------

    def fetch_sector_groups(
        self,
        group_type: SectorGroupKind,
        *,
        limit: int = 40,
    ) -> list[RawSectorGroup]:
        slug = "industry" if group_type == "INDUSTRY" else "theme"
        out: list[RawSectorGroup] = []
        page = 1
        page_size = min(max(limit, 10), 100)

        try:
            while len(out) < limit:
                resp = self.http.request(
                    f"https://m.stock.naver.com/api/stocks/{slug}",
                    params={"page": page, "pageSize": page_size},
                    referer="https://m.stock.naver.com/",
                )
                text = resp.text.strip()
                if not text:
                    break
                payload = resp.json()
                groups = payload.get("groups") or []
                if not groups:
                    break

                for g in groups:
                    gid = str(g.get("no") or "").strip()
                    name = str(g.get("name") or "").strip()
                    if not gid or not name:
                        continue
                    out.append(
                        RawSectorGroup(
                            group_type=group_type,
                            group_id=gid,
                            name=name,
                            avg_change_pct=parse_float(g.get("changeRate")),
                            rising_count=parse_int(g.get("riseCount")),
                            steady_count=parse_int(g.get("steadyCount")),
                            falling_count=parse_int(g.get("fallCount")),
                            total_count=max(1, parse_int(g.get("totalCount"), 1)),
                        )
                    )
                    if len(out) >= limit:
                        break

                total_c = parse_int(payload.get("totalCount"), 0)
                if (total_c > 0 and page * page_size >= total_c) or len(groups) < page_size:
                    break
                page += 1

            return out
        except Exception as exc:
            logger.warning("Sector groups (%s) failed: %s", group_type, exc)
            self.record_warning(
                f"sectors.{group_type.lower()}",
                f"Failed to fetch {group_type} list: {exc}",
            )
            return out

    def fetch_sector_constituents(
        self,
        group_type: SectorGroupKind,
        group_id: str,
        *,
        limit: int = 30,
    ) -> list[RawSectorConstituent]:
        slug = "industry" if group_type == "INDUSTRY" else "theme"
        try:
            payload = self.http.get_json(
                f"https://m.stock.naver.com/api/stocks/{slug}/{group_id}",
                params={"page": 1, "pageSize": min(max(limit, 5), 100)},
                referer="https://m.stock.naver.com/",
            )
            stocks = payload.get("stocks") or []
            out: list[RawSectorConstituent] = []
            for s in stocks[:limit]:
                code = str(s.get("itemCode") or "").strip()
                name = str(s.get("stockName") or "").strip()
                if not code or not name:
                    continue
                market: MarketType = "KOSPI" if str(s.get("sosok")) == "0" else "KOSDAQ"
                sec_type, is_excluded = classify_security(
                    code,
                    name,
                    stock_end_type=s.get("stockEndType"),
                )
                cmp_info = s.get("compareToPreviousPrice") or {}
                pct = parse_float(s.get("fluctuationsRatio"))
                if cmp_info.get("name") in ("FALLING", "LOWER_LIMIT") and pct > 0:
                    pct = -pct

                out.append(
                    RawSectorConstituent(
                        code=code,
                        name=name,
                        market=market,
                        security_type=sec_type,
                        is_etf_etn_spac=is_excluded,
                        price=parse_float(s.get("closePrice")),
                        change_pct=pct,
                        volume=parse_int(s.get("accumulatedTradingVolume")),
                        trading_value_100m=million_krw_to_100m(
                            parse_float(s.get("accumulatedTradingValue"))
                        ),
                    )
                )
            return out
        except Exception as exc:
            logger.warning("Sector constituents (%s/%s) failed: %s", group_type, group_id, exc)
            return []

    # ------------------------------------------------------------------
    # 4. Smart Money (Foreign & Institution Net Buy + 20d Trend)
    # ------------------------------------------------------------------

    def fetch_investor_top_stocks(
        self,
        market: MarketType,
        investor: InvestorKind,
        *,
        limit: int = 40,
    ) -> list[RankedStockItem]:
        order_type = "foreignPureBuy" if investor == "FOREIGN" else "organizationPureBuy"
        try:
            raw_list = self.http.get_json(
                "https://stock.naver.com/api/domestic/market/stock/default",
                params={
                    "tradeType": "KRX",
                    "marketType": market,
                    "orderType": order_type,
                    "startIdx": 0,
                    "pageSize": min(max(limit * 2, 30), 100),
                },
                referer="https://stock.naver.com/market/stock/kr",
            )
            if not isinstance(raw_list, list):
                return []

            results: list[RankedStockItem] = []
            for raw in raw_list:
                code = str(raw.get("itemcode") or "").strip()
                name = str(raw.get("itemname") or "").strip()
                if not code or not name:
                    continue

                item_market: MarketType = "KOSPI" if str(raw.get("sosok")) == "0" else "KOSDAQ"
                if item_market != market:
                    # Keep market separation strict even if Naver mixes sosok on default list
                    continue

                sec_type, is_excluded = classify_security(
                    code,
                    name,
                    raw_type=raw.get("type"),
                )
                price = parse_float(raw.get("nowPrice"))
                change = parse_float(raw.get("prevChangePrice"))
                change_pct = parse_float(raw.get("prevChangeRate"))
                # upDownGb: '1'=upper, '2'=up, '3'=flat, '4'=lower, '5'=down
                if str(raw.get("upDownGb")) in ("4", "5"):
                    if change > 0:
                        change = -change
                    if change_pct > 0:
                        change_pct = -change_pct

                results.append(
                    RankedStockItem(
                        code=code,
                        name=name,
                        market=item_market,
                        security_type=sec_type,
                        is_etf_etn_spac=is_excluded,
                        price=price,
                        change=change,
                        change_pct=change_pct,
                        open_price=parse_float(raw.get("openPrice")),
                        high_price=parse_float(raw.get("highPrice")),
                        low_price=parse_float(raw.get("lowPrice")),
                        volume=parse_int(raw.get("tradeVolume")),
                        trading_value_100m=krw_to_100m(parse_float(raw.get("tradeAmount"))),
                        market_cap_100m=krw_to_100m(parse_float(raw.get("marketSum"))),
                        foreign_hold_pct=parse_float(raw.get("frgnHoldRate")),
                    )
                )
                if len(results) >= limit:
                    break

            return results
        except Exception as exc:
            logger.warning("Investor top stocks (%s/%s) failed: %s", market, investor, exc)
            self.record_warning(
                f"smart_money.{investor.lower()}.{market.lower()}",
                f"Failed to fetch {market} {investor} top net-buy stocks: {exc}",
            )
            return []

    def fetch_stock_investor_trend(
        self,
        code: str,
        *,
        days: int = 20,
    ) -> list[InvestorFlowPoint]:
        try:
            rows = self.http.get_json(
                f"https://m.stock.naver.com/api/stock/{code}/trend",
                params={"pageSize": max(days + 5, 25)},
                referer=f"https://m.stock.naver.com/domestic/stock/{code}/total",
            )
            if not isinstance(rows, list) or not rows:
                return []

            parsed: list[InvestorFlowPoint] = []
            for row in rows[:days]:
                bizdate = _format_ymd(str(row.get("bizdate") or ""))
                if not bizdate:
                    continue
                parsed.append(
                    InvestorFlowPoint(
                        date=bizdate,
                        close=parse_float(row.get("closePrice")),
                        foreign_net_qty=parse_int(row.get("foreignerPureBuyQuant")),
                        inst_net_qty=parse_int(row.get("organPureBuyQuant")),
                        individual_net_qty=parse_int(row.get("individualPureBuyQuant")),
                    )
                )

            # Sort chronologically (oldest -> newest) and compute running cumulative flows
            parsed.sort(key=lambda p: p.date)
            cum_f = 0
            cum_i = 0
            enriched: list[InvestorFlowPoint] = []
            for pt in parsed:
                cum_f += pt.foreign_net_qty
                cum_i += pt.inst_net_qty
                enriched.append(
                    pt.model_copy(
                        update={
                            "cum_foreign_qty": cum_f,
                            "cum_inst_qty": cum_i,
                        }
                    )
                )
            return enriched
        except Exception as exc:
            logger.debug("Investor trend failed for %s: %s", code, exc)
            return []

    # ------------------------------------------------------------------
    # 5. Daily OHLCV (250 Trading Days — Naver fchart + FDR fallback)
    # ------------------------------------------------------------------

    def fetch_daily_ohlcv(
        self,
        code: str,
        *,
        count: int = 250,
    ) -> pd.DataFrame:
        columns = ["date", "open", "high", "low", "close", "volume"]
        try:
            xml_text = self.http.get_text(
                "https://fchart.stock.naver.com/sise.nhn",
                params={
                    "symbol": code,
                    "timeframe": "day",
                    "count": count + 5,
                    "requestType": 0,
                },
                referer="https://finance.naver.com/",
                encoding_hint="euc-kr",
            )
            raw_data_attrs = FCHART_ROW_RE.findall(xml_text)
            if not raw_data_attrs:
                soup = BeautifulSoup(xml_text, "xml")
                raw_data_attrs = [
                    tag.get("data", "") for tag in soup.find_all("item") if tag.get("data")
                ]

            rows: list[dict[str, Any]] = []
            for attr in raw_data_attrs:
                parts = attr.split("|")
                if len(parts) < 6:
                    continue
                close_v = parse_float(parts[4])
                if close_v <= 0:
                    continue
                open_v = parse_float(parts[1]) or close_v
                high_v = parse_float(parts[2]) or close_v
                low_v = parse_float(parts[3]) or close_v
                rows.append(
                    {
                        "date": _format_ymd(parts[0]),
                        "open": open_v,
                        "high": high_v,
                        "low": low_v,
                        "close": close_v,
                        "volume": parse_int(parts[5]),
                    }
                )

            if rows:
                df = pd.DataFrame(rows, columns=columns)
                df = df.drop_duplicates(subset=["date"]).sort_values("date").tail(count)
                return df.reset_index(drop=True)
        except Exception as exc:
            logger.warning("Naver fchart OHLCV failed for %s (%s); trying FDR fallback", code, exc)

        # Fallback: FinanceDataReader
        try:
            start_date = (
                dt.datetime.now(tz=KST) - dt.timedelta(days=int(count * 1.65))
            ).strftime("%Y-%m-%d")
            fdr_df = fdr.DataReader(code, start_date)
            if fdr_df is not None and not fdr_df.empty:
                fdr_df = fdr_df.reset_index()
                date_col = "Date" if "Date" in fdr_df.columns else fdr_df.columns[0]
                out_df = pd.DataFrame(
                    {
                        "date": pd.to_datetime(fdr_df[date_col]).dt.strftime("%Y-%m-%d"),
                        "open": fdr_df["Open"].astype(float),
                        "high": fdr_df["High"].astype(float),
                        "low": fdr_df["Low"].astype(float),
                        "close": fdr_df["Close"].astype(float),
                        "volume": fdr_df["Volume"].fillna(0).astype(int),
                    }
                )
                out_df = out_df[out_df["close"] > 0].tail(count).reset_index(drop=True)
                return out_df
        except Exception as fdr_exc:
            logger.warning("FDR OHLCV fallback failed for %s: %s", code, fdr_exc)

        return pd.DataFrame(columns=columns)

    # ------------------------------------------------------------------
    # 6. Disclosures, News & Stock Overview
    # ------------------------------------------------------------------

    def fetch_stock_disclosures(
        self,
        code: str,
        *,
        stock_name: str = "",
        market: MarketType = "KOSPI",
        limit: int = 10,
    ) -> list[DisclosureItem]:
        try:
            rows = self.http.get_json(
                f"https://m.stock.naver.com/api/stock/{code}/disclosure",
                params={"pageSize": limit, "page": 1},
                referer=f"https://m.stock.naver.com/domestic/stock/{code}/notice",
            )
            if not isinstance(rows, list):
                return []

            items: list[DisclosureItem] = []
            for row in rows[:limit]:
                did = str(row.get("disclosureId") or "").strip()
                title = str(row.get("title") or "").strip()
                if not did or not title:
                    continue
                items.append(
                    DisclosureItem(
                        disclosure_id=did,
                        code=code,
                        name=stock_name or code,
                        market=market,
                        title=title,
                        published_at=str(row.get("datetime") or ""),
                        source="NAVER",
                        url=f"https://m.stock.naver.com/domestic/stock/{code}/notice/{did}",
                    )
                )
            return items
        except Exception as exc:
            logger.debug("Naver disclosures failed for %s: %s", code, exc)
            return []

    def fetch_stock_news(
        self,
        code: str,
        *,
        stock_name: str | None = None,
        limit: int = 8,
    ) -> list[NewsHeadline]:
        try:
            clusters = self.http.get_json(
                f"https://m.stock.naver.com/api/news/stock/{code}",
                params={"pageSize": limit, "page": 1},
                referer=f"https://m.stock.naver.com/domestic/stock/{code}/news",
            )
            if not isinstance(clusters, list):
                return []

            headlines: list[NewsHeadline] = []
            seen_ids: set[str] = set()
            for cluster in clusters:
                sub_items = cluster.get("items") if isinstance(cluster, dict) else None
                if not isinstance(sub_items, list):
                    continue
                for art in sub_items:
                    aid = str(art.get("id") or "").strip()
                    office_id = str(art.get("officeId") or "").strip()
                    article_id = str(art.get("articleId") or "").strip()
                    title = BeautifulSoup(str(art.get("title") or ""), "html.parser").get_text(
                        strip=True
                    )
                    if not title or aid in seen_ids:
                        continue
                    seen_ids.add(aid)

                    raw_dt = str(art.get("datetime") or "")
                    if len(raw_dt) >= 12 and raw_dt.isdigit():
                        pub_at = (
                            f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]} "
                            f"{raw_dt[8:10]}:{raw_dt[10:12]}"
                        )
                    else:
                        pub_at = raw_dt

                    url = (
                        f"https://n.news.naver.com/mnews/article/{office_id}/{article_id}"
                        if office_id and article_id
                        else f"https://m.stock.naver.com/domestic/stock/{code}/news"
                    )
                    headlines.append(
                        NewsHeadline(
                            article_id=aid or f"{office_id}_{article_id}",
                            title=title,
                            press=str(art.get("officeName") or ""),
                            published_at=pub_at,
                            url=url,
                            code=code,
                            stock_name=stock_name,
                        )
                    )
                    if len(headlines) >= limit:
                        return headlines
            return headlines
        except Exception as exc:
            logger.debug("Naver stock news failed for %s: %s", code, exc)
            return []

    def fetch_stock_overview(self, code: str) -> StockOverviewInfo | None:
        try:
            integ = self.http.get_json(
                f"https://m.stock.naver.com/api/stock/{code}/integration",
                referer=f"https://m.stock.naver.com/domestic/stock/{code}/total",
            )
            name = str(integ.get("stockName") or "").strip()
            if not name:
                return None

            info_map: dict[str, str] = {
                entry.get("code", ""): str(entry.get("value") or "")
                for entry in (integ.get("totalInfos") or [])
                if isinstance(entry, dict)
            }
            industry_cmp = integ.get("industryCompareInfo")
            sector_name = ""
            if isinstance(industry_cmp, dict):
                sector_name = str(industry_cmp.get("industryName") or "").strip()

            market_raw = str(integ.get("sosok") or "")
            market: MarketType = "KOSDAQ" if market_raw == "1" else "KOSPI"

            per_val = parse_float(info_map.get("per").replace("배", "")) if info_map.get("per") else None
            pbr_val = parse_float(info_map.get("pbr").replace("배", "")) if info_map.get("pbr") else None

            return StockOverviewInfo(
                code=code,
                name=name,
                market=market,
                sector_name=sector_name,
                per=per_val if per_val else None,
                pbr=pbr_val if pbr_val else None,
                foreign_hold_pct=parse_float(info_map.get("foreignRate")),
            )
        except Exception as exc:
            logger.debug("Stock overview failed for %s: %s", code, exc)
            return None
