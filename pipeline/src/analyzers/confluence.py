"""Confluence Radar: Multi-Pillar Integrated Signal Scorer.

Identifies high-conviction stocks satisfying >= 2 of the 5 signal pillars:
1) `MONEY_FLOW`  : Top 30 Trading Value or Top 30 Volume Surge (with positive/resilient action)
2) `SECTOR`      : Active member of a Top 10 Leading Sector / Theme
3) `SMART_MONEY` : Awarded >= 1 Smart Money institutional/foreign badge
4) `PATTERN`     : Matched VCP, Breakout, or Stage-1 Base pattern
5) `CATALYST`    : Fresh Bullish corporate disclosure or featured in Top 5 Market Narratives
"""

from __future__ import annotations

from src.analyzers.narrative import NarrativeScanOutput
from src.analyzers.patterns import PatternScanOutput
from src.analyzers.sectors import SectorAnalysisResult
from src.analyzers.universe import CandidateStockBundle
from src.schemas import ConfluenceItem, ConfluencePillar, SmartMoneyBadge, SmartMoneySection

BADGE_KO_LABELS: dict[SmartMoneyBadge, str] = {
    "DUAL_BUY": "외인·기관 쌍끌이",
    "ACCUM_STREAK": "연속 매집",
    "MCAP_INTENSITY": "시총대비 강도 상위",
    "FLOW_REVERSAL": "수급 매수전환",
}


def build_confluence_radar(
    candidates: dict[str, CandidateStockBundle],
    sector_res: SectorAnalysisResult,
    smart_money: SmartMoneySection,
    pattern_out: PatternScanOutput,
    narrative_out: NarrativeScanOutput,
    *,
    max_items: int = 25,
) -> list[ConfluenceItem]:
    """Combine all 5 pillars and rank stocks fulfilling >= 2 pillars simultaneously."""
    sm_by_code = {item.code: item for item in smart_money.items}

    best_pattern_score: dict[str, float] = {}
    for p_item in (
        *pattern_out.section.vcp_candidates,
        *pattern_out.section.breakout_candidates,
        *pattern_out.section.base_candidates,
    ):
        prev = best_pattern_score.get(p_item.code, 0.0)
        if p_item.score > prev:
            best_pattern_score[p_item.code] = p_item.score

    results: list[ConfluenceItem] = []

    for code, bundle in candidates.items():
        # Penalize or skip stocks with fresh CAUTION disclosures (CB/유상증자/관리종목)
        if code in narrative_out.caution_tags_by_code:
            continue

        q = bundle.base_quote
        pillars: list[ConfluencePillar] = []
        rationale_parts: list[str] = []
        raw_points = 0.0

        # Pillar 1: Money Flow
        if (bundle.in_trading_value_top or bundle.in_volume_surge_top) and q.change_pct > -1.0:
            pillars.append("MONEY_FLOW")
            raw_points += 18.0
            if bundle.in_trading_value_top and bundle.in_volume_surge_top:
                raw_points += 5.0
                rationale_parts.append(f"거래대금({q.trading_value_100m:,.0f}억)·거래량 동시 급증")
            elif bundle.in_trading_value_top:
                rationale_parts.append(f"거래대금 상위({q.trading_value_100m:,.0f}억)")
            else:
                rationale_parts.append(f"거래량 급증(전일대비 {q.volume_surge_pct:,.0f}%)")

        # Pillar 2: Leading Sector
        if (bundle.in_leading_sector or code in sector_res.leading_sector_stock_codes) and q.change_pct > 0:
            pillars.append("SECTOR")
            raw_points += 16.0
            sec_label = q.sector_name or (q.themes[0] if q.themes else "주도 섹터")
            rationale_parts.append(f"주도 섹터({sec_label})")

        # Pillar 3: Smart Money
        sm_item = sm_by_code.get(code)
        sm_tags: list[str] = []
        if sm_item is not None and sm_item.badges:
            pillars.append("SMART_MONEY")
            sm_tags = [BADGE_KO_LABELS[b] for b in sm_item.badges]
            raw_points += min(24.0, 12.0 + sm_item.smart_money_score * 0.14)
            rationale_parts.append(" + ".join(sm_tags[:2]))

        # Pillar 4: Technical Pattern
        pat_tags = pattern_out.tags_by_code.get(code, [])
        if pat_tags:
            pillars.append("PATTERN")
            p_score = best_pattern_score.get(code, 65.0)
            raw_points += min(24.0, 10.0 + p_score * 0.15)
            rationale_parts.append(f"패턴({', '.join(pat_tags)})")

        # Pillar 5: Catalyst (Bullish Disclosure or Core Market Narrative)
        cat_tags: list[str] = list(narrative_out.bullish_tags_by_code.get(code, []))
        if code in narrative_out.narrative_codes and q.change_pct >= 1.5:
            nar_title = narrative_out.narrative_codes[code].split("·")[0].strip()
            cat_tags.append(f"내러티브:{nar_title}")

        if cat_tags:
            pillars.append("CATALYST")
            raw_points += 18.0 if code in narrative_out.bullish_tags_by_code else 13.0
            rationale_parts.append(f"모멘텀({', '.join(cat_tags[:2])})")

        if len(pillars) < 2:
            continue

        # Multi-pillar synergy bonus
        synergy_bonus = (len(pillars) - 2) * 7.5
        confluence_score = round(min(100.0, raw_points + synergy_bonus), 1)

        results.append(
            ConfluenceItem(
                code=code,
                name=bundle.name,
                market=bundle.market,
                price=q.price,
                change_pct=q.change_pct,
                trading_value_100m=q.trading_value_100m,
                market_cap_100m=q.market_cap_100m,
                sector_name=q.sector_name or (q.themes[0] if q.themes else ""),
                matched_pillars=pillars,
                pillar_count=len(pillars),
                confluence_score=confluence_score,
                pattern_tags=pat_tags,
                smart_money_tags=sm_tags,
                catalyst_tags=cat_tags,
                rationale=" · ".join(rationale_parts),
            )
        )

    results.sort(
        key=lambda x: (x.pillar_count, x.confluence_score, x.trading_value_100m),
        reverse=True,
    )
    return results[:max_items]
