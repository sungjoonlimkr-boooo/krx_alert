"""Technical Pattern Scanner: VCP, Breakout, and Stage-1 Base Accumulation.

Computes raw quantitative `PatternMetrics` for interactive frontend filter sliders
and executes slot-aware scans:
- Intraday (`1000`, `1200`, `1400`): `INTRADAY_BREAKOUT` (1st-pass Breakout scan
  with elapsed-session volume normalization)
- Market Close (`1600`): `FULL_EOD` (precision VCP + Breakout + Base scans on
  completed daily candles)
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from src.analyzers.universe import CandidateStockBundle
from src.config import SlotCode
from src.schemas import (
    PatternMetrics,
    PatternSection,
    PatternStockItem,
    PriceLineSpec,
)

# Elapsed regular-session trading fraction for intraday volume projection (09:00 ~ 15:30 = 390m)
SLOT_ELAPSED_VOLUME_FACTOR: dict[SlotCode, float] = {
    "1000": 0.30,  # First hour accounts for ~30% of full-day volume
    "1200": 0.55,
    "1400": 0.78,
    "1600": 1.00,
}


@dataclass
class PatternScanOutput:
    """Section payload plus per-ticker metrics & chart price lines for the Detail Drawer."""

    section: PatternSection
    metrics_by_code: dict[str, PatternMetrics] = field(default_factory=dict)
    price_lines_by_code: dict[str, list[PriceLineSpec]] = field(default_factory=dict)
    tags_by_code: dict[str, list[str]] = field(default_factory=dict)


def _prepare_working_df(
    bundle: CandidateStockBundle,
    trading_date: str,
) -> pd.DataFrame:
    """Ensure the latest bar reflects current live/closing quote from Stage 1."""
    df = bundle.ohlcv_df
    if df is None or df.empty:
        return pd.DataFrame()

    work = df.copy()
    q = bundle.base_quote
    if q.price <= 0:
        return work

    last_date = str(work.iloc[-1]["date"])
    if last_date == trading_date:
        idx = work.index[-1]
        work.at[idx, "close"] = float(q.price)
        if q.open_price > 0:
            work.at[idx, "open"] = float(q.open_price)
        if q.high_price > 0:
            work.at[idx, "high"] = max(float(work.at[idx, "high"]), float(q.high_price), float(q.price))
        if q.low_price > 0:
            work.at[idx, "low"] = min(float(work.at[idx, "low"]), float(q.low_price), float(q.price))
        if q.volume > 0:
            work.at[idx, "volume"] = max(int(work.at[idx, "volume"]), int(q.volume))
    elif last_date < trading_date and q.volume > 0:
        new_row = pd.DataFrame(
            [
                {
                    "date": trading_date,
                    "open": float(q.open_price or q.price),
                    "high": float(max(q.high_price or q.price, q.price)),
                    "low": float(min(q.low_price or q.price, q.price)),
                    "close": float(q.price),
                    "volume": int(q.volume),
                }
            ]
        )
        work = pd.concat([work, new_row], ignore_index=True)

    return work


def _range_pct(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray) -> float:
    if len(closes) == 0:
        return 0.0
    mean_c = float(np.mean(closes))
    if mean_c <= 0:
        return 0.0
    return round(((float(np.max(highs)) - float(np.min(lows))) / mean_c) * 100.0, 2)


def compute_ticker_metrics(
    df: pd.DataFrame,
    *,
    slot: SlotCode,
) -> PatternMetrics | None:
    """Compute raw VCP / Breakout / Base metrics on up to 250 daily bars."""
    n = len(df)
    if n < 45:
        return None

    closes = df["close"].to_numpy(dtype=float)
    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float)

    cur_close = float(closes[-1])
    cur_high = float(highs[-1])
    cur_low = float(lows[-1])
    cur_vol = float(vols[-1])

    high_52w = float(np.max(highs[-min(n, 250) :]))
    dist_52w_pct = round(((cur_close - high_52w) / high_52w) * 100.0, 2) if high_52w > 0 else 0.0

    ma20 = round(float(np.mean(closes[-20:])), 2) if n >= 20 else None
    ma50 = round(float(np.mean(closes[-50:])), 2) if n >= 50 else None
    ma60 = float(np.mean(closes[-60:])) if n >= 60 else None
    ma120 = float(np.mean(closes[-120:])) if n >= 120 else None
    ma150 = round(float(np.mean(closes[-150:])), 2) if n >= 150 else None
    ma200 = round(float(np.mean(closes[-200:])), 2) if n >= 200 else None

    ma200_slope_pct: float | None = None
    if n >= 220:
        ma200_prev = float(np.mean(closes[-220:-20]))
        if ma200_prev > 0 and ma200 is not None:
            ma200_slope_pct = round(((ma200 - ma200_prev) / ma200_prev) * 100.0, 2)

    # 3-segment volatility contraction over recent 45 bars (15d -> 15d -> 15d) + tight 10d
    r1 = _range_pct(highs[-45:-30], lows[-45:-30], closes[-45:-30])
    r2 = _range_pct(highs[-30:-15], lows[-30:-15], closes[-30:-15])
    r3 = _range_pct(highs[-15:], lows[-15:], closes[-15:])
    tight_10d = _range_pct(highs[-10:], lows[-10:], closes[-10:])

    # Volume dry-up: recent 7d average (excluding today if today is breaking out) vs 50d average
    vol_50_window = vols[-min(n, 50) :]
    avg_vol_50 = float(np.mean(vol_50_window)) if len(vol_50_window) > 0 else 0.0
    recent_dry_window = vols[-8:-1] if n >= 10 else vols[-7:]
    avg_vol_recent = float(np.mean(recent_dry_window)) if len(recent_dry_window) > 0 else 0.0
    vol_dryup_pct = (
        round((avg_vol_recent / avg_vol_50) * 100.0, 1) if avg_vol_50 > 0 else None
    )

    # Volume surge vs prior 20-day average (normalized for intraday elapsed fraction)
    prior_20_vols = vols[-21:-1] if n >= 21 else vols[:-1]
    avg_vol_20 = float(np.mean(prior_20_vols)) if len(prior_20_vols) > 0 else 0.0
    elapsed_factor = SLOT_ELAPSED_VOLUME_FACTOR.get(slot, 1.0)
    projected_vol = cur_vol / max(0.25, elapsed_factor)
    vol_surge_20d = round((projected_vol / avg_vol_20) * 100.0, 1) if avg_vol_20 > 0 else 100.0

    # Upper-wick filter: Close Position Ratio in [0, 1]
    candle_span = cur_high - cur_low
    if candle_span > 0:
        close_pos = round(min(1.0, max(0.0, (cur_close - cur_low) / candle_span)), 3)
    else:
        close_pos = 1.0 if cur_close >= float(closes[-2]) else 0.5

    # Pivot resistance & support
    prior_20_high = float(np.max(highs[-21:-1])) if n >= 21 else float(np.max(highs[:-1]))
    prior_60_high = float(np.max(highs[-61:-1])) if n >= 61 else prior_20_high
    prior_250_high = float(np.max(highs[-min(n, 250) : -1])) if n >= 65 else prior_60_high

    breakout_win: int | None = None
    pivot_price = prior_20_high
    if cur_close >= prior_250_high * 0.998:
        breakout_win = 250
        pivot_price = prior_250_high
    elif cur_close >= prior_60_high * 0.998:
        breakout_win = 60
        pivot_price = prior_60_high
    elif cur_close >= prior_20_high * 0.998:
        breakout_win = 20
        pivot_price = prior_20_high

    support_price = round(float(np.min(lows[-20:])), 2)
    dist_to_pivot_pct = (
        round(((cur_close - pivot_price) / pivot_price) * 100.0, 2) if pivot_price > 0 else 0.0
    )

    # MA convergence (20 / 60 / 120) & 20-day accumulation bullish volume spikes (>= 200% vol)
    ma_conv_pct: float | None = None
    if ma20 is not None and ma60 is not None and ma120 is not None and cur_close > 0:
        hi_ma = max(ma20, ma60, ma120)
        lo_ma = min(ma20, ma60, ma120)
        ma_conv_pct = round(((hi_ma - lo_ma) / cur_close) * 100.0, 2)

    accum_spikes = 0
    if avg_vol_20 > 0 and n >= 20:
        for i in range(n - 20, n):
            is_bullish = closes[i] > opens[i] and (i == 0 or closes[i] >= closes[i - 1])
            if is_bullish and vols[i] >= avg_vol_20 * 2.0:
                accum_spikes += 1

    return PatternMetrics(
        dist_from_52w_high_pct=dist_52w_pct,
        contraction_r1_pct=r1,
        contraction_r2_pct=r2,
        contraction_r3_pct=r3,
        tight_10d_range_pct=tight_10d,
        vol_dryup_ratio_10d_50d=vol_dryup_pct,
        vol_surge_ratio_20d=vol_surge_20d,
        close_position_ratio=close_pos,
        pivot_price=round(pivot_price, 2),
        support_price=support_price,
        distance_to_pivot_pct=dist_to_pivot_pct,
        breakout_window_days=breakout_win,
        base_duration_days=60 if n >= 60 else n,
        ma_convergence_pct=ma_conv_pct,
        accum_spike_days_20d=accum_spikes,
        ma20=ma20,
        ma50=ma50,
        ma150=ma150,
        ma200=ma200,
        ma200_slope_pct=ma200_slope_pct,
    )


def _score_vcp(price: float, m: PatternMetrics) -> tuple[float, str] | None:
    """Evaluate Mark Minervini-style Volatility Contraction Pattern (0~100)."""
    if m.ma50 is None or m.ma150 is None:
        return None
    # Trend template: Price > MA50 > MA150 (and > MA200 with non-falling MA200 when 200 bars exist)
    if not (price > m.ma50 and m.ma50 > m.ma150):
        return None
    if m.ma200 is not None and m.ma150 < m.ma200 * 0.98:
        return None
    if m.ma200_slope_pct is not None and m.ma200_slope_pct < -1.0:
        return None
    if m.dist_from_52w_high_pct < -25.0:
        return None

    r1 = m.contraction_r1_pct or 99.0
    r2 = m.contraction_r2_pct or 99.0
    r3 = m.contraction_r3_pct or 99.0
    tight = m.tight_10d_range_pct or 99.0
    dry = m.vol_dryup_ratio_10d_50d if m.vol_dryup_ratio_10d_50d is not None else 100.0

    # Progressive contraction check (strict R1 > R2 > R3 or clear R1 > R3 tightening with tight 10d)
    strict_contract = r1 > r2 > r3
    progressive_contract = (r1 > r3 * 1.15) and (r2 <= r1 * 1.08) and (tight <= 13.5)
    if not (strict_contract or progressive_contract):
        return None
    if tight > 16.0 or dry > 85.0:
        return None

    score = 48.0
    if strict_contract:
        score += 14.0
    if m.ma200 is not None and m.ma150 > m.ma200 and (m.ma200_slope_pct or 0.0) >= 0:
        score += 10.0
    if tight <= 8.0:
        score += 12.0
    elif tight <= 11.5:
        score += 7.0
    if dry <= 60.0:
        score += 12.0
    elif dry <= 70.0:
        score += 8.0
    if m.dist_from_52w_high_pct >= -12.0:
        score += 6.0

    final_score = round(min(100.0, score), 1)
    summary = (
        f"변동폭 {r1:.1f}%→{r2:.1f}%→{r3:.1f}% 수축 · "
        f"10일 변동 {tight:.1f}% · 거래량 건조 {dry:.0f}% · 피벗 {m.pivot_price:,.0f}원"
    )
    return final_score, summary


def _score_breakout(
    price: float,
    change_pct: float,
    trading_val_100m: float,
    m: PatternMetrics,
) -> tuple[float, str] | None:
    """Evaluate resistance / N-day high Breakout with volume surge & upper-wick filter."""
    if m.breakout_window_days is None or change_pct <= 0.5:
        return None
    if trading_val_100m < 30.0:
        return None
    # Keep slightly wider candidate floor (135% vol, 0.65 close pos) so UI sliders (150~200%, 0.70) can filter live
    if m.vol_surge_ratio_20d < 135.0 or m.close_position_ratio < 0.65:
        return None

    score = 45.0
    if m.breakout_window_days >= 250:
        score += 22.0
        win_label = "52주 신고가 돌파"
    elif m.breakout_window_days >= 60:
        score += 16.0
        win_label = "60일 박스권 돌파"
    else:
        score += 10.0
        win_label = "20일 저항 돌파"

    if m.vol_surge_ratio_20d >= 300.0:
        score += 16.0
    elif m.vol_surge_ratio_20d >= 200.0:
        score += 12.0
    elif m.vol_surge_ratio_20d >= 150.0:
        score += 7.0

    if m.close_position_ratio >= 0.85:
        score += 10.0
    elif m.close_position_ratio >= 0.70:
        score += 6.0

    if trading_val_100m >= 300.0:
        score += 7.0

    final_score = round(min(100.0, score), 1)
    summary = (
        f"{win_label} (피벗 {m.pivot_price:,.0f}원) · "
        f"20일 평균 대비 거래량 {m.vol_surge_ratio_20d:.0f}% · 종가위치 {m.close_position_ratio * 100:.0f}%"
    )
    return final_score, summary


def _score_base(
    df: pd.DataFrame,
    price: float,
    m: PatternMetrics,
) -> tuple[float, str] | None:
    """Evaluate Stage-1 Base / Bottom Accumulation after >= 30% drawdown from 52W high."""
    n = len(df)
    if n < 60:
        return None
    # Must have corrected >= 30% from 52W high (or currently <= -26% after deep drawdown)
    high_52w = float(df["high"].tail(min(n, 250)).max())
    recent_60_low = float(df["low"].tail(60).min())
    max_drawdown_pct = ((recent_60_low - high_52w) / high_52w) * 100.0 if high_52w > 0 else 0.0
    if m.dist_from_52w_high_pct > -22.0 or max_drawdown_pct > -30.0:
        return None

    lows = df["low"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)

    # Rising higher lows over recent 60 bars (second 30d low >= first 30d low * 0.99)
    first_half_low = float(np.min(lows[-60:-25]))
    second_half_low = float(np.min(lows[-25:]))
    if second_half_low < first_half_low * 0.985:
        return None

    # Bounded 50-day consolidation box (not still crashing wildly)
    box_range_pct = _range_pct(highs[-50:], lows[-50:], closes[-50:])
    if box_range_pct > 36.0:
        return None

    # Accumulation volume candle (>= 200% volume bullish bar in recent 20d)
    if m.accum_spike_days_20d < 1:
        return None

    # MA convergence or reclaim of MA20/MA50
    conv = m.ma_convergence_pct if m.ma_convergence_pct is not None else 15.0
    above_short_ma = (m.ma20 is not None and price >= m.ma20 * 0.99)
    if conv > 16.0 and not above_short_ma:
        return None

    score = 46.0
    if second_half_low > first_half_low * 1.02:
        score += 12.0
    if conv <= 7.0:
        score += 14.0
    elif conv <= 11.0:
        score += 9.0
    score += min(16.0, m.accum_spike_days_20d * 6.0)
    if m.ma50 is not None and price >= m.ma50:
        score += 10.0

    final_score = round(min(100.0, score), 1)
    summary = (
        f"52주고점 대비 {m.dist_from_52w_high_pct:.1f}% 조정 후 저점 상승 횡보 · "
        f"이평 수렴 {conv:.1f}% · 20일내 매집봉 {m.accum_spike_days_20d}회"
    )
    return final_score, summary


def analyze_patterns(
    candidates: dict[str, CandidateStockBundle],
    *,
    trading_date: str,
    slot: SlotCode,
    is_market_close: bool,
) -> PatternScanOutput:
    """Run technical pattern scans across the Stage 2 candidate universe."""
    scan_mode = "FULL_EOD" if is_market_close else "INTRADAY_BREAKOUT"

    vcp_list: list[PatternStockItem] = []
    breakout_list: list[PatternStockItem] = []
    base_list: list[PatternStockItem] = []

    metrics_by_code: dict[str, PatternMetrics] = {}
    price_lines_by_code: dict[str, list[PriceLineSpec]] = {}
    tags_by_code: dict[str, list[str]] = {}

    for bundle in candidates.values():
        work_df = _prepare_working_df(bundle, trading_date)
        metrics = compute_ticker_metrics(work_df, slot=slot)
        if metrics is None:
            continue

        metrics_by_code[bundle.code] = metrics
        q = bundle.base_quote
        lines: list[PriceLineSpec] = []
        if metrics.pivot_price:
            lines.append(
                PriceLineSpec(
                    price=metrics.pivot_price,
                    label="피벗/저항선",
                    kind="PIVOT",
                )
            )
        if metrics.support_price:
            lines.append(
                PriceLineSpec(
                    price=metrics.support_price,
                    label="20일 지지선",
                    kind="SUPPORT",
                )
            )
        price_lines_by_code[bundle.code] = lines
        ticker_tags: list[str] = []

        # Breakout scan runs on ALL slots (Intraday 1st-pass + 16:00 EOD)
        bo_res = _score_breakout(q.price, q.change_pct, q.trading_value_100m, metrics)
        if bo_res is not None:
            bo_score, bo_summary = bo_res
            win_tag = (
                "52주돌파"
                if (metrics.breakout_window_days or 20) >= 250
                else f"{metrics.breakout_window_days}일돌파"
            )
            ticker_tags.append(win_tag)
            breakout_list.append(
                PatternStockItem(
                    code=bundle.code,
                    name=bundle.name,
                    market=bundle.market,
                    pattern_type="BREAKOUT",
                    score=bo_score,
                    price=q.price,
                    change_pct=q.change_pct,
                    trading_value_100m=q.trading_value_100m,
                    market_cap_100m=q.market_cap_100m,
                    sector_name=q.sector_name,
                    summary=bo_summary,
                    metrics=metrics,
                )
            )

        # Precision VCP & Stage-1 Base scans run on 16:00 EOD completed daily candles
        if is_market_close:
            vcp_res = _score_vcp(q.price, metrics)
            if vcp_res is not None:
                vcp_score, vcp_summary = vcp_res
                ticker_tags.append("VCP수축")
                vcp_list.append(
                    PatternStockItem(
                        code=bundle.code,
                        name=bundle.name,
                        market=bundle.market,
                        pattern_type="VCP",
                        score=vcp_score,
                        price=q.price,
                        change_pct=q.change_pct,
                        trading_value_100m=q.trading_value_100m,
                        market_cap_100m=q.market_cap_100m,
                        sector_name=q.sector_name,
                        summary=vcp_summary,
                        metrics=metrics,
                    )
                )

            base_res = _score_base(work_df, q.price, metrics)
            if base_res is not None:
                base_score, base_summary = base_res
                ticker_tags.append("바닥매집")
                base_list.append(
                    PatternStockItem(
                        code=bundle.code,
                        name=bundle.name,
                        market=bundle.market,
                        pattern_type="BASE",
                        score=base_score,
                        price=q.price,
                        change_pct=q.change_pct,
                        trading_value_100m=q.trading_value_100m,
                        market_cap_100m=q.market_cap_100m,
                        sector_name=q.sector_name,
                        summary=base_summary,
                        metrics=metrics,
                    )
                )

        if ticker_tags:
            tags_by_code[bundle.code] = ticker_tags

    vcp_list.sort(key=lambda x: x.score, reverse=True)
    breakout_list.sort(key=lambda x: (x.score, x.trading_value_100m), reverse=True)
    base_list.sort(key=lambda x: x.score, reverse=True)

    return PatternScanOutput(
        section=PatternSection(
            scan_mode=scan_mode,
            vcp_candidates=vcp_list[:35],
            breakout_candidates=breakout_list[:35],
            base_candidates=base_list[:35],
        ),
        metrics_by_code=metrics_by_code,
        price_lines_by_code=price_lines_by_code,
        tags_by_code=tags_by_code,
    )
