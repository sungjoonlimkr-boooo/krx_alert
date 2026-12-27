"""Layer 2: Market Themes (All 264 Naver Themes + Domestic Theme ETF PDF Reverse-Mapping).

Combines two high-signal market theme sources:
1. Complete Naver Stock Themes (all 264 themes and every constituent stock).
2. Reverse-mapping of major domestic theme ETF Portfolio Deposit Files (PDF)
   via `pykrx.stock.get_etf_portfolio_deposit_file`, capturing institutional
   thematic classifications (e.g., AI반도체, AI전력, K방산, 휴머노이드로봇, 조선TOP3).
"""

from __future__ import annotations

import datetime as dt
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")


@dataclass
class Layer2ThemeSignals:
    """Raw theme signals per ticker collected in Layer 2."""

    naver_themes_by_code: dict[str, list[str]] = field(default_factory=dict)
    etf_tags_by_code: dict[str, list[str]] = field(default_factory=dict)
    etf_sources_by_code: dict[str, list[str]] = field(default_factory=dict)
    naver_theme_catalog: dict[str, dict[str, Any]] = field(default_factory=dict)


def _fetch_all_naver_themes(
    max_workers: int = 6,
) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
    """Fetch all ~264 Naver themes and all constituent tickers."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": "https://finance.naver.com/sise/theme.naver",
        }
    )

    groups: list[dict[str, Any]] = []
    page = 1
    while True:
        time.sleep(0.06)
        resp = session.get(
            "https://m.stock.naver.com/api/stocks/theme",
            params={"page": page, "pageSize": 100},
            timeout=10,
        )
        if resp.status_code != 200 or not resp.text.strip():
            break
        payload = resp.json()
        batch = payload.get("groups") or []
        if not batch:
            break
        groups.extend(batch)
        total_c = int(payload.get("totalCount") or 0)
        if (total_c > 0 and len(groups) >= total_c) or len(batch) < 100:
            break
        page += 1

    naver_themes_by_code: dict[str, list[str]] = {}
    catalog: dict[str, dict[str, Any]] = {}

    def _fetch_theme_members(grp: dict[str, Any]) -> tuple[str, str, list[str]]:
        g_no = str(grp.get("no") or "").strip()
        g_name = str(grp.get("name") or "").strip()
        expected = int(grp.get("totalCount") or 30)
        tickers: list[str] = []
        p = 1
        while True:
            time.sleep(0.04 + random.uniform(0.0, 0.03))
            try:
                r = session.get(
                    f"https://m.stock.naver.com/api/stocks/theme/{g_no}",
                    params={"page": p, "pageSize": 100},
                    timeout=8,
                )
                if r.status_code != 200 or not r.text.strip():
                    break
                stocks = r.json().get("stocks") or []
                if not stocks:
                    break
                for st in stocks:
                    code = str(st.get("itemCode") or "").strip()
                    if code:
                        tickers.append(code)
                if len(tickers) >= max(1, expected) or len(stocks) < 100:
                    break
                p += 1
            except Exception:
                break
        return g_no, g_name, tickers

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [
            pool.submit(_fetch_theme_members, g)
            for g in groups
            if g.get("no") and g.get("name")
        ]
        for fut in as_completed(futures):
            g_no, g_name, tickers = fut.result()
            catalog[g_name] = {"code": g_no, "tickers": tickers}
            for code in tickers:
                bucket = naver_themes_by_code.setdefault(code, [])
                if g_name not in bucket:
                    bucket.append(g_name)

    logger.info(
        "Layer 2 (Naver Themes): %d themes covering %d distinct tickers",
        len(catalog),
        len(naver_themes_by_code),
    )
    return naver_themes_by_code, catalog


def _resolve_recent_krx_business_ymd() -> str:
    """Resolve the latest trading date YYYYMMDD for pykrx ETF PDF lookup."""
    from pykrx import stock as krx_stock

    today = dt.datetime.now(tz=KST).date()
    for offset in range(0, 12):
        cand = today - dt.timedelta(days=offset)
        if cand.weekday() >= 5:
            continue
        ymd = cand.strftime("%Y%m%d")
        try:
            probe = krx_stock.get_etf_portfolio_deposit_file("396500", ymd)
            if (
                probe is not None
                and len(probe) >= 3
                and "비중" in probe.columns
                and int((probe["비중"].fillna(0) > 0.5).sum()) >= 3
            ):
                return ymd
        except Exception:
            continue
    return today.strftime("%Y%m%d")


def _fetch_etf_pdf_reverse_map(
    theme_etf_map: dict[str, str],
    *,
    min_weight_pct: float = 0.8,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Reverse-map domestic theme ETF constituent holdings (PDF) to canonical hashtags."""
    if not theme_etf_map:
        return {}, {}

    try:
        from pykrx import stock as krx_stock
    except Exception as exc:
        logger.warning("pykrx unavailable for ETF PDF reverse-mapping: %s", exc)
        return {}, {}

    # Optional: lookup human-readable ETF names from Naver
    etf_names: dict[str, str] = {}
    try:
        r = requests.get(
            "https://finance.naver.com/api/sise/etfItemList.nhn",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=8,
        )
        if r.status_code == 200:
            for item in (r.json().get("result") or {}).get("etfItemList") or []:
                etf_names[str(item.get("itemcode"))] = str(item.get("itemname") or "")
    except Exception:
        pass

    biz_ymd = _resolve_recent_krx_business_ymd()
    etf_tags_by_code: dict[str, list[str]] = {}
    etf_sources_by_code: dict[str, list[str]] = {}
    mapped_etf_count = 0

    for etf_code, canonical_tag in theme_etf_map.items():
        time.sleep(0.08)
        try:
            pdf_df = krx_stock.get_etf_portfolio_deposit_file(etf_code, biz_ymd)
            if pdf_df is None or pdf_df.empty:
                continue
            mapped_etf_count += 1
            etf_label = etf_names.get(etf_code, etf_code)
            weight_col = "비중" if "비중" in pdf_df.columns else None
            amt_col = "금액" if "금액" in pdf_df.columns else None
            total_w = float(pdf_df[weight_col].fillna(0).sum()) if weight_col else 0.0
            total_amt = float(pdf_df[amt_col].fillna(0).sum()) if amt_col else 0.0

            for ticker_idx, row in pdf_df.iterrows():
                ticker = str(ticker_idx).strip()
                if len(ticker) != 6 or not ticker.isalnum() or ticker == "010010":
                    continue
                w_val = 0.0
                if weight_col is not None and total_w > 0:
                    try:
                        w_val = float(row[weight_col] or 0.0)
                    except (TypeError, ValueError):
                        w_val = 0.0
                elif amt_col is not None and total_amt > 0:
                    try:
                        w_val = (float(row[amt_col] or 0.0) / total_amt) * 100.0
                    except (TypeError, ValueError):
                        w_val = 0.0
                if w_val < min_weight_pct:
                    continue

                tags_bucket = etf_tags_by_code.setdefault(ticker, [])
                if canonical_tag not in tags_bucket:
                    tags_bucket.append(canonical_tag)

                src_bucket = etf_sources_by_code.setdefault(ticker, [])
                src_entry = f"{etf_label}({etf_code})"
                if src_entry not in src_bucket and len(src_bucket) < 5:
                    src_bucket.append(src_entry)
        except Exception as exc:
            logger.debug("ETF PDF lookup skipped for %s: %s", etf_code, exc)

    logger.info(
        "Layer 2 (Theme ETF PDF): reverse-mapped %d/%d ETFs -> %d constituent stocks",
        mapped_etf_count,
        len(theme_etf_map),
        len(etf_tags_by_code),
    )
    return etf_tags_by_code, etf_sources_by_code


def collect_market_themes(
    theme_etf_map: dict[str, str],
    *,
    skip_etf: bool = False,
) -> Layer2ThemeSignals:
    """Run Layer 2 collection across Naver themes and domestic theme ETF PDFs."""
    naver_by_code, catalog = _fetch_all_naver_themes()
    etf_tags: dict[str, list[str]] = {}
    etf_sources: dict[str, list[str]] = {}

    if not skip_etf:
        etf_tags, etf_sources = _fetch_etf_pdf_reverse_map(theme_etf_map)

    return Layer2ThemeSignals(
        naver_themes_by_code=naver_by_code,
        etf_tags_by_code=etf_tags,
        etf_sources_by_code=etf_sources,
        naver_theme_catalog=catalog,
    )
