"""Smart Money (Foreign & Institutional Flow) analyzer.

Assigns up to 4 badges per stock:
1. `DUAL_BUY` (쌍끌이): Simultaneous Foreign + Institutional net buying
2. `ACCUM_STREAK` (연속 매집): >= 3 consecutive sessions of Foreign or Inst net buying
3. `MCAP_INTENSITY` (시총 대비 강도): Top `(Foreign + Inst net buy / Market Cap)` ratio
4. `FLOW_REVERSAL` (수급 전환): Recent 4~5 day net selling flipping strongly to net buying
"""

from __future__ import annotations

from src.analyzers.universe import CandidateStockBundle
from src.schemas import InvestorFlowPoint, SmartMoneyBadge, SmartMoneySection, SmartMoneyStockItem
from src.utils.filters import krw_to_100m


def _count_positive_streak(values: list[int]) -> int:
    """Count consecutive positive net-buy sessions from the most recent bar backwards."""
    streak = 0
    for val in reversed(values):
        if val > 0:
            streak += 1
        else:
            break
    return streak


def _detect_flow_reversal(values: list[int]) -> bool:
    """Return True if prior 4~5 sessions had net selling and the latest session flipped strongly positive."""
    if len(values) < 5:
        return False
    latest = values[-1]
    if latest <= 0:
        return False
    prior_window = values[-6:-1] if len(values) >= 6 else values[:-1]
    prior_sum = sum(prior_window)
    neg_days = sum(1 for v in prior_window if v < 0)
    if prior_sum >= 0 or neg_days < 3:
        return False
    avg_sell_mag = abs(prior_sum) / len(prior_window)
    return latest >= max(1, int(avg_sell_mag * 0.75))


def analyze_smart_money(
    candidates: dict[str, CandidateStockBundle],
    *,
    trading_date: str,
    is_market_close: bool,
    max_items: int = 40,
) -> SmartMoneySection:
    """Analyze institutional & foreign accumulation across candidate stocks."""
    provisional_flag = not is_market_close
    raw_items: list[SmartMoneyStockItem] = []

    for bundle in candidates.values():
        history: list[InvestorFlowPoint] = list(bundle.investor_trend_20d)
        q = bundle.base_quote
        price = q.price

        has_today_settled = bool(history and history[-1].date == trading_date)
        if not has_today_settled and is_market_close:
            # Right around 16:00 KST, KRX daily investor settlement may still be provisional
            provisional_flag = True

        if history:
            latest_pt = history[-1]
            f_qty = latest_pt.foreign_net_qty if has_today_settled else latest_pt.foreign_net_qty
            i_qty = latest_pt.inst_net_qty if has_today_settled else latest_pt.inst_net_qty
            f_series = [pt.foreign_net_qty for pt in history]
            i_series = [pt.inst_net_qty for pt in history]
        else:
            f_qty = 0
            i_qty = 0
            f_series = []
            i_series = []

        # During intraday (when today's settled row isn't in `history` yet),
        # incorporate live Naver Foreign/Inst Pure-Buy Top ranking presence
        live_foreign_top = bundle.foreign_buy_rank is not None
        live_inst_top = bundle.inst_buy_rank is not None

        if not has_today_settled:
            # Estimate conservative intraday net-buy amount from trading value if ranked in live pure-buy top
            if live_foreign_top and f_qty <= 0 and price > 0:
                est_krw = max(3.0, q.trading_value_100m * 0.06) * 100_000_000
                f_qty = int(est_krw / price)
                f_series = [*f_series, f_qty]
            if live_inst_top and i_qty <= 0 and price > 0:
                est_krw = max(3.0, q.trading_value_100m * 0.06) * 100_000_000
                i_qty = int(est_krw / price)
                i_series = [*i_series, i_qty]

        f_100m = krw_to_100m(f_qty * price) if price > 0 else 0.0
        i_100m = krw_to_100m(i_qty * price) if price > 0 else 0.0
        combined_100m = round(f_100m + i_100m, 1)

        mcap_100m = q.market_cap_100m
        if mcap_100m <= 0 and q.trading_value_100m > 0:
            # Conservative fallback prevent div-by-zero when pseudo-quote had no marketCap
            mcap_100m = max(500.0, q.trading_value_100m * 12.0)

        intensity_pct = (
            round((combined_100m / mcap_100m) * 100.0, 3) if mcap_100m > 0 else 0.0
        )

        f_streak = _count_positive_streak(f_series)
        i_streak = _count_positive_streak(i_series)

        badges: list[SmartMoneyBadge] = []

        # 1. 쌍끌이 (DUAL_BUY)
        is_dual = (
            (f_100m >= 3.0 and i_100m >= 3.0)
            or (live_foreign_top and live_inst_top)
            or (f_qty > 0 and i_qty > 0 and combined_100m >= 10.0)
        )
        if is_dual:
            badges.append("DUAL_BUY")

        # 2. 연속 매집 (ACCUM_STREAK: 3+ trading days consecutive buy)
        if f_streak >= 3 or i_streak >= 3:
            badges.append("ACCUM_STREAK")

        # 4. 수급 전환 (FLOW_REVERSAL)
        if (_detect_flow_reversal(f_series) or _detect_flow_reversal(i_series)) and combined_100m > 0:
            badges.append("FLOW_REVERSAL")

        raw_items.append(
            SmartMoneyStockItem(
                code=bundle.code,
                name=bundle.name,
                market=bundle.market,
                price=price,
                change_pct=q.change_pct,
                market_cap_100m=round(mcap_100m, 1),
                trading_value_100m=q.trading_value_100m,
                sector_name=q.sector_name,
                foreign_net_buy_qty=f_qty,
                foreign_net_buy_100m=f_100m,
                inst_net_buy_qty=i_qty,
                inst_net_buy_100m=i_100m,
                combined_net_buy_100m=combined_100m,
                intensity_pct_of_mcap=intensity_pct,
                foreign_streak_days=f_streak,
                inst_streak_days=i_streak,
                foreign_hold_pct=q.foreign_hold_pct,
                badges=badges,
                history_20d=history[-20:],
            )
        )

    # 3. 시총 대비 강도 (MCAP_INTENSITY): Top 15% positive intensity (>= 0.15% of market cap & >= 5억)
    positive_intensities = sorted(
        [it.intensity_pct_of_mcap for it in raw_items if it.combined_net_buy_100m >= 5.0],
        reverse=True,
    )
    cutoff_idx = max(0, min(len(positive_intensities) - 1, max(8, len(positive_intensities) // 6)))
    dynamic_cutoff = (
        max(0.15, positive_intensities[cutoff_idx]) if positive_intensities else 0.25
    )

    qualified: list[SmartMoneyStockItem] = []
    for item in raw_items:
        badges = list(item.badges)
        if item.combined_net_buy_100m >= 5.0 and item.intensity_pct_of_mcap >= dynamic_cutoff:
            if "MCAP_INTENSITY" not in badges:
                badges.append("MCAP_INTENSITY")

        # Score calculation (0 ~ 100)
        score = 0.0
        if "DUAL_BUY" in badges:
            score += 32.0
        if "ACCUM_STREAK" in badges:
            score += 22.0 + min(12.0, max(item.foreign_streak_days, item.inst_streak_days) * 2.0)
        if "MCAP_INTENSITY" in badges:
            score += 24.0 + min(10.0, item.intensity_pct_of_mcap * 8.0)
        if "FLOW_REVERSAL" in badges:
            score += 18.0

        # Boost by absolute net-buy scale & live top rank
        if item.combined_net_buy_100m > 0:
            score += min(18.0, (item.combined_net_buy_100m / 150.0) * 10.0)
        b_ref = candidates[item.code]
        if b_ref.foreign_buy_rank is not None and b_ref.foreign_buy_rank <= 15:
            score += 8.0
        if b_ref.inst_buy_rank is not None and b_ref.inst_buy_rank <= 15:
            score += 8.0

        final_score = round(min(100.0, score), 1)
        if badges or (
            item.combined_net_buy_100m >= 15.0
            and (b_ref.foreign_buy_rank is not None or b_ref.inst_buy_rank is not None)
        ):
            qualified.append(
                item.model_copy(
                    update={
                        "badges": badges,
                        "smart_money_score": final_score,
                    }
                )
            )

    qualified.sort(
        key=lambda x: (len(x.badges), x.smart_money_score, x.combined_net_buy_100m),
        reverse=True,
    )
    return SmartMoneySection(
        is_provisional=provisional_flag,
        items=qualified[:max_items],
    )
