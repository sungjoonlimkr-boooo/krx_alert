"""Sector & Theme Money Flow Score analyzer.

Computes normalized Money Flow Score (0~100) from:
1) Average return (`avg_change_pct`)
2) Advancing stock breadth (`rising_count / total_count`)
3) Aggregate constituent trading value (`total_trading_value_100m`, log-normalized)

Also extracts top 3 leader stocks per sector and builds stock -> sector/theme mappings.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from src.providers.base import DataProvider, RawSectorConstituent, RawSectorGroup
from src.schemas import SectorLeaderStock, SectorMomentumItem


@dataclass
class SectorAnalysisResult:
    """Output of sector & theme money-flow analysis."""

    leading_sectors: list[SectorMomentumItem] = field(default_factory=list)
    stock_industry_map: dict[str, str] = field(default_factory=dict)
    stock_themes_map: dict[str, list[str]] = field(default_factory=dict)
    leading_sector_stock_codes: set[str] = field(default_factory=set)
    constituent_pool: list[RawSectorConstituent] = field(default_factory=list)


def _min_max_norm(values: list[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if math.isclose(hi, lo):
        return [0.5 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def analyze_sectors(
    provider: DataProvider,
    *,
    industry_scan_limit: int = 18,
    theme_scan_limit: int = 18,
    top_k: int = 12,
    leaders_per_sector: int = 3,
    max_workers: int = 6,
) -> SectorAnalysisResult:
    """Collect active industries & themes, fetch constituents, and rank by Money Flow Score."""
    industries = provider.fetch_sector_groups("INDUSTRY", limit=industry_scan_limit)
    themes = provider.fetch_sector_groups("THEME", limit=theme_scan_limit)

    # Filter out tiny groups (< 3 stocks) to avoid single-stock noise
    candidate_groups: list[RawSectorGroup] = [
        g for g in (*industries, *themes) if g.total_count >= 3
    ]
    if not candidate_groups:
        return SectorAnalysisResult()

    constituents_by_key: dict[tuple[str, str], list[RawSectorConstituent]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(
                provider.fetch_sector_constituents,
                g.group_type,
                g.group_id,
                limit=25,
            ): g
            for g in candidate_groups
        }
        for fut in as_completed(future_map):
            grp = future_map[fut]
            try:
                constituents_by_key[(grp.group_type, grp.group_id)] = fut.result()
            except Exception:
                constituents_by_key[(grp.group_type, grp.group_id)] = []

    stock_industry_map: dict[str, str] = {}
    stock_themes_map: dict[str, list[str]] = {}
    raw_records: list[tuple[RawSectorGroup, float, float, list[RawSectorConstituent]]] = []

    for grp in candidate_groups:
        members = constituents_by_key.get((grp.group_type, grp.group_id), [])
        common_members = [m for m in members if not m.is_etf_etn_spac]

        for m in common_members:
            if grp.group_type == "INDUSTRY" and m.code not in stock_industry_map:
                stock_industry_map[m.code] = grp.name
            elif grp.group_type == "THEME":
                bucket = stock_themes_map.setdefault(m.code, [])
                if grp.name not in bucket and len(bucket) < 4:
                    bucket.append(grp.name)

        total_tv_100m = round(sum(m.trading_value_100m for m in common_members), 1)
        breadth = min(1.0, max(0.0, grp.rising_count / max(1, grp.total_count)))
        raw_records.append((grp, breadth, total_tv_100m, common_members))

    norm_changes = _min_max_norm([r[0].avg_change_pct for r in raw_records])
    norm_breadths = [r[1] for r in raw_records]
    norm_log_tv = _min_max_norm([math.log1p(max(0.0, r[2])) for r in raw_records])

    scored_items: list[tuple[SectorMomentumItem, list[RawSectorConstituent]]] = []
    for idx, (grp, breadth, total_tv_100m, common_members) in enumerate(raw_records):
        # Weighted composite: 40% avg return + 25% breadth + 35% aggregate money flow
        raw_score = (
            0.40 * norm_changes[idx]
            + 0.25 * norm_breadths[idx]
            + 0.35 * norm_log_tv[idx]
        ) * 100.0
        mf_score = round(min(100.0, max(0.0, raw_score)), 1)

        # Pick top 3 leaders prioritizing positive momentum & trading value
        ranked_leaders = sorted(
            common_members,
            key=lambda m: (
                1 if m.change_pct > 0 else 0,
                m.trading_value_100m * (1.0 + max(-0.5, m.change_pct / 20.0)),
            ),
            reverse=True,
        )[:leaders_per_sector]

        leaders = [
            SectorLeaderStock(
                code=m.code,
                name=m.name,
                market=m.market,
                price=m.price,
                change_pct=m.change_pct,
                trading_value_100m=m.trading_value_100m,
            )
            for m in ranked_leaders
        ]

        scored_items.append(
            (
                SectorMomentumItem(
                    group_type=grp.group_type,
                    group_id=grp.group_id,
                    name=grp.name,
                    avg_change_pct=round(grp.avg_change_pct, 2),
                    rising_count=grp.rising_count,
                    steady_count=grp.steady_count,
                    falling_count=grp.falling_count,
                    total_count=grp.total_count,
                    breadth_ratio=round(breadth, 4),
                    total_trading_value_100m=total_tv_100m,
                    money_flow_score=mf_score,
                    leaders=leaders,
                ),
                common_members,
            )
        )

    scored_items.sort(key=lambda pair: pair[0].money_flow_score, reverse=True)
    top_pairs = scored_items[:top_k]

    leading_sectors = [pair[0] for pair in top_pairs]
    leading_codes: set[str] = set()
    constituent_pool: list[RawSectorConstituent] = []
    seen_pool_codes: set[str] = set()

    for sector_item, common_members in top_pairs:
        for leader in sector_item.leaders:
            leading_codes.add(leader.code)
        for m in common_members[:8]:
            if m.change_pct > 0:
                leading_codes.add(m.code)
            if m.code not in seen_pool_codes:
                seen_pool_codes.add(m.code)
                constituent_pool.append(m)

    return SectorAnalysisResult(
        leading_sectors=leading_sectors,
        stock_industry_map=stock_industry_map,
        stock_themes_map=stock_themes_map,
        leading_sector_stock_codes=leading_codes,
        constituent_pool=constituent_pool,
    )
