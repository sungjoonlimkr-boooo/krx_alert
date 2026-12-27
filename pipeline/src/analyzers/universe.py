"""Two-Stage Candidate Universe Funnel.

Stage 1: Collects market-wide rankings (Trading Value Top, Volume Surge Top,
         Foreign/Institutional Net-Buy Top, Leading Sector Constituents) and
         compresses common stocks (excluding ETF/ETN/SPAC) into a high-signal
         candidate universe of 150~180 tickers.
Stage 2: Fetches 250-day daily OHLCV, 20-day Foreign/Inst investor trends,
         and disclosures/news only for the compressed universe so the full
         batch completes well within the 3-minute budget.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

import pandas as pd

from src.analyzers.sectors import SectorAnalysisResult
from src.config import FunnelConfig
from src.providers.base import DataProvider, StockOverviewInfo
from src.schemas import (
    DisclosureItem,
    InvestorFlowPoint,
    MarketType,
    NewsHeadline,
    RankedStockItem,
)

logger = logging.getLogger(__name__)


@dataclass
class CandidateStockBundle:
    """Aggregated Stage 1 + Stage 2 data for a single candidate ticker."""

    code: str
    name: str
    market: MarketType
    base_quote: RankedStockItem
    in_trading_value_top: bool = False
    in_volume_surge_top: bool = False
    foreign_buy_rank: int | None = None
    inst_buy_rank: int | None = None
    in_leading_sector: bool = False
    priority_score: float = 0.0
    ohlcv_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    investor_trend_20d: list[InvestorFlowPoint] = field(default_factory=list)
    disclosures: list[DisclosureItem] = field(default_factory=list)
    news: list[NewsHeadline] = field(default_factory=list)
    overview: StockOverviewInfo | None = None


@dataclass
class UniverseFunnelOutput:
    """Complete Stage 1 rankings + Stage 2 enriched candidate bundles."""

    trading_value_top_all: list[RankedStockItem]
    volume_surge_top_all: list[RankedStockItem]
    candidates: dict[str, CandidateStockBundle]
    all_quotes_by_code: dict[str, RankedStockItem] = field(default_factory=dict)


def _enrich_sector_tags(
    items: list[RankedStockItem],
    sector_res: SectorAnalysisResult,
) -> list[RankedStockItem]:
    out: list[RankedStockItem] = []
    for item in items:
        sector_name = item.sector_name or sector_res.stock_industry_map.get(item.code, "")
        themes = item.themes or sector_res.stock_themes_map.get(item.code, [])
        if not sector_name and themes:
            sector_name = themes[0]
        out.append(
            item.model_copy(
                update={
                    "sector_name": sector_name,
                    "themes": list(themes),
                }
            )
        )
    return out


def build_two_stage_universe(
    provider: DataProvider,
    sector_res: SectorAnalysisResult,
    funnel_cfg: FunnelConfig,
    *,
    max_workers: int = 6,
) -> UniverseFunnelOutput:
    """Execute Stage 1 funnel compression and Stage 2 deep per-ticker data fetch."""
    # ------------------------------------------------------------------
    # Stage 1: Fetch broad rankings across KOSPI & KOSDAQ
    # ------------------------------------------------------------------
    kospi_tv = provider.fetch_money_flow_rankings(
        "KOSPI", "TRADING_VALUE", limit=funnel_cfg.top_trading_value_per_market
    )
    kosdaq_tv = provider.fetch_money_flow_rankings(
        "KOSDAQ", "TRADING_VALUE", limit=funnel_cfg.top_trading_value_per_market
    )
    kospi_vs = provider.fetch_money_flow_rankings(
        "KOSPI", "VOLUME_SURGE", limit=funnel_cfg.top_volume_surge_per_market
    )
    kosdaq_vs = provider.fetch_money_flow_rankings(
        "KOSDAQ", "VOLUME_SURGE", limit=funnel_cfg.top_volume_surge_per_market
    )

    kospi_for = provider.fetch_investor_top_stocks(
        "KOSPI", "FOREIGN", limit=funnel_cfg.top_foreign_buy_per_market
    )
    kosdaq_for = provider.fetch_investor_top_stocks(
        "KOSDAQ", "FOREIGN", limit=funnel_cfg.top_foreign_buy_per_market
    )
    kospi_inst = provider.fetch_investor_top_stocks(
        "KOSPI", "INSTITUTION", limit=funnel_cfg.top_inst_buy_per_market
    )
    kosdaq_inst = provider.fetch_investor_top_stocks(
        "KOSDAQ", "INSTITUTION", limit=funnel_cfg.top_inst_buy_per_market
    )

    # Combined Tab 1 rankings (keep ETF/ETN/SPAC here so client filter toggle works;
    # keep up to 60 entries so even after toggling ETF/KOSPI/KOSDAQ filters, TOP 30 is rich)
    trading_value_merged = sorted(
        _enrich_sector_tags([*kospi_tv, *kosdaq_tv], sector_res),
        key=lambda x: x.trading_value_100m,
        reverse=True,
    )[:60]

    # Deduplicate volume surge list and sort by volume_surge_pct descending
    vs_by_code: dict[str, RankedStockItem] = {}
    for item in _enrich_sector_tags([*kospi_vs, *kosdaq_vs], sector_res):
        if item.trading_value_100m >= 10.0:  # Filter illiquid micro-volume ticks (< 10억)
            vs_by_code[item.code] = item
    volume_surge_merged = sorted(
        vs_by_code.values(),
        key=lambda x: x.volume_surge_pct,
        reverse=True,
    )[:60]

    # Build candidate pool (strictly excluding ETF/ETN/SPAC as specified)
    pool: dict[str, CandidateStockBundle] = {}

    def _upsert(
        item: RankedStockItem,
        *,
        score_add: float,
        tv_flag: bool = False,
        vs_flag: bool = False,
        for_rank: int | None = None,
        inst_rank: int | None = None,
        sec_flag: bool = False,
    ) -> None:
        if item.is_etf_etn_spac:
            return
        enriched = _enrich_sector_tags([item], sector_res)[0]
        existing = pool.get(enriched.code)
        if existing is None:
            existing = CandidateStockBundle(
                code=enriched.code,
                name=enriched.name,
                market=enriched.market,
                base_quote=enriched,
                in_leading_sector=enriched.code in sector_res.leading_sector_stock_codes,
            )
            pool[enriched.code] = existing
        else:
            # Prefer quote object that carries fuller volume_surge_pct / market_cap_100m
            cur = existing.base_quote
            updates: dict[str, object] = {}
            if cur.market_cap_100m <= 0 and enriched.market_cap_100m > 0:
                updates["market_cap_100m"] = enriched.market_cap_100m
            if cur.volume_surge_pct <= 0 and enriched.volume_surge_pct > 0:
                updates["volume_surge_pct"] = enriched.volume_surge_pct
            if cur.prev_volume <= 0 and enriched.prev_volume > 0:
                updates["prev_volume"] = enriched.prev_volume
            if cur.trading_value_100m <= 0 and enriched.trading_value_100m > 0:
                updates["trading_value_100m"] = enriched.trading_value_100m
            if updates:
                existing.base_quote = cur.model_copy(update=updates)

        existing.priority_score += score_add
        if tv_flag:
            existing.in_trading_value_top = True
        if vs_flag:
            existing.in_volume_surge_top = True
        if for_rank is not None and (
            existing.foreign_buy_rank is None or for_rank < existing.foreign_buy_rank
        ):
            existing.foreign_buy_rank = for_rank
        if inst_rank is not None and (
            existing.inst_buy_rank is None or inst_rank < existing.inst_buy_rank
        ):
            existing.inst_buy_rank = inst_rank
        if sec_flag:
            existing.in_leading_sector = True

    common_tv = [x for x in trading_value_merged if not x.is_etf_etn_spac]
    for rank_idx, item in enumerate(common_tv, start=1):
        _upsert(item, score_add=max(5.0, 45.0 - rank_idx * 0.7), tv_flag=(rank_idx <= 30))

    common_vs = [x for x in volume_surge_merged if not x.is_etf_etn_spac]
    for rank_idx, item in enumerate(common_vs, start=1):
        _upsert(item, score_add=max(4.0, 35.0 - rank_idx * 0.6), vs_flag=(rank_idx <= 30))

    for list_items, is_foreign in (
        (kospi_for, True),
        (kosdaq_for, True),
        (kospi_inst, False),
        (kosdaq_inst, False),
    ):
        common_inv = [x for x in list_items if not x.is_etf_etn_spac]
        for rank_idx, item in enumerate(common_inv, start=1):
            _upsert(
                item,
                score_add=max(4.0, 32.0 - rank_idx * 0.7),
                for_rank=rank_idx if is_foreign else None,
                inst_rank=rank_idx if not is_foreign else None,
            )

    for member in sector_res.constituent_pool:
        if member.is_etf_etn_spac:
            continue
        pseudo_quote = RankedStockItem(
            code=member.code,
            name=member.name,
            market=member.market,
            security_type="STOCK",
            is_etf_etn_spac=False,
            price=member.price,
            change=0.0,
            change_pct=member.change_pct,
            volume=member.volume,
            trading_value_100m=member.trading_value_100m,
            sector_name=sector_res.stock_industry_map.get(member.code, ""),
            themes=sector_res.stock_themes_map.get(member.code, []),
        )
        _upsert(
            pseudo_quote,
            score_add=18.0 if member.code in sector_res.leading_sector_stock_codes else 8.0,
            sec_flag=(member.code in sector_res.leading_sector_stock_codes),
        )

    # Compress to target universe cap (default max 180 stocks)
    sorted_bundles = sorted(
        pool.values(),
        key=lambda b: (b.priority_score, b.base_quote.trading_value_100m),
        reverse=True,
    )[: funnel_cfg.max_universe_size]

    compressed: dict[str, CandidateStockBundle] = {b.code: b for b in sorted_bundles}
    logger.info("Stage 1 Funnel compressed candidate universe to %d common stocks", len(compressed))

    # ------------------------------------------------------------------
    # Stage 2: Parallel OHLCV (250d) + Investor Trend (20d) + News/Disclosures
    # ------------------------------------------------------------------
    # Fetch news/disclosures for top 65 priority candidates PLUS any surging stock (>= +3.8%)
    # so ambiguous-sector driver_tag extraction never misses a mover
    catalyst_target_codes = {b.code for b in sorted_bundles[:65]} | {
        b.code for b in sorted_bundles if b.base_quote.change_pct >= 3.8
    }

    def _enrich_bundle(bundle: CandidateStockBundle) -> None:
        bundle.ohlcv_df = provider.fetch_daily_ohlcv(
            bundle.code, count=funnel_cfg.ohlcv_lookback_bars
        )
        bundle.investor_trend_20d = provider.fetch_stock_investor_trend(
            bundle.code, days=funnel_cfg.investor_trend_days
        )

        # Backfill today's quote fields from OHLCV if constituent pseudo-quote lacked open/high/low
        if not bundle.ohlcv_df.empty:
            last_bar = bundle.ohlcv_df.iloc[-1]
            q = bundle.base_quote
            updates: dict[str, object] = {}
            if q.open_price <= 0:
                updates["open_price"] = float(last_bar["open"])
            if q.high_price <= 0:
                updates["high_price"] = float(last_bar["high"])
            if q.low_price <= 0:
                updates["low_price"] = float(last_bar["low"])
            if q.prev_volume <= 0 and len(bundle.ohlcv_df) >= 2:
                prev_v = int(bundle.ohlcv_df.iloc[-2]["volume"])
                cur_v = q.volume or int(last_bar["volume"])
                updates["prev_volume"] = prev_v
                if prev_v > 0:
                    updates["volume_surge_pct"] = round((cur_v / prev_v) * 100.0, 1)
            if updates:
                bundle.base_quote = q.model_copy(update=updates)

        if bundle.code in catalyst_target_codes:
            bundle.disclosures = provider.fetch_stock_disclosures(
                bundle.code,
                stock_name=bundle.name,
                market=bundle.market,
                limit=5,
            )
            bundle.news = provider.fetch_stock_news(
                bundle.code,
                stock_name=bundle.name,
                limit=5,
            )
            if not bundle.base_quote.sector_name or bundle.base_quote.market_cap_100m <= 0:
                bundle.overview = provider.fetch_stock_overview(bundle.code)
                if bundle.overview and bundle.overview.sector_name and not bundle.base_quote.sector_name:
                    bundle.base_quote = bundle.base_quote.model_copy(
                        update={"sector_name": bundle.overview.sector_name}
                    )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_enrich_bundle, b) for b in compressed.values()]
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as exc:
                logger.warning("Non-fatal Stage 2 ticker enrichment error: %s", exc)

    all_quotes_by_code: dict[str, RankedStockItem] = {}
    for q_item in (
        *kospi_tv,
        *kosdaq_tv,
        *kospi_vs,
        *kosdaq_vs,
        *kospi_for,
        *kosdaq_for,
        *kospi_inst,
        *kosdaq_inst,
    ):
        if q_item.code not in all_quotes_by_code or (
            all_quotes_by_code[q_item.code].trading_value_100m <= 0 < q_item.trading_value_100m
        ):
            all_quotes_by_code[q_item.code] = q_item
    for code, b in compressed.items():
        all_quotes_by_code[code] = b.base_quote

    return UniverseFunnelOutput(
        trading_value_top_all=trading_value_merged,
        volume_surge_top_all=volume_surge_merged,
        candidates=compressed,
        all_quotes_by_code=all_quotes_by_code,
    )
