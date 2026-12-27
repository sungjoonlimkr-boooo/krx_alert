"""Intraday 4-Slot Value/Volume Delta, Acceleration Ratio, and 20-Day RVOL Engine."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from src.analyzers.patterns import SLOT_ELAPSED_VOLUME_FACTOR
from src.config import ORDERED_SLOTS, SlotCode
from src.schemas import DailyVolHistoryPoint, MarketSnapshot


@dataclass
class TickerFlowMetrics:
    """Computed intraday slot time-series and 20-day RVOL metrics for one stock."""

    value_slots: list[float | None] = field(default_factory=lambda: [None, None, None, None])
    value_deltas: list[float | None] = field(default_factory=lambda: [None, None, None, None])
    volume_deltas: list[int | None] = field(default_factory=lambda: [None, None, None, None])
    slot_change_pcts: list[float | None] = field(default_factory=lambda: [None, None, None, None])
    value_accel_ratio: float | None = None
    rvol_20d: float | None = None
    rvol_projected: float | None = None
    daily_vol_history: list[DailyVolHistoryPoint] = field(default_factory=list)


def _extract_snapshot_quote_maps(
    snap: MarketSnapshot,
) -> tuple[dict[str, float], dict[str, int], dict[str, float]]:
    """Extract `{code: trading_value_100m}`, `{code: volume}`, `{code: change_pct}` from a snapshot."""
    val_map: dict[str, float] = {}
    vol_map: dict[str, int] = {}
    chg_map: dict[str, float] = {}

    for item in (*snap.money_flow.trading_value_top, *snap.money_flow.volume_surge_top):
        val_map.setdefault(item.code, item.trading_value_100m)
        if item.volume > 0:
            vol_map.setdefault(item.code, item.volume)
        chg_map.setdefault(item.code, item.change_pct)

    for code, detail in snap.stock_details.items():
        val_map.setdefault(code, detail.trading_value_100m)
        chg_map.setdefault(code, detail.change_pct)
        if detail.volume > 0:
            vol_map.setdefault(code, detail.volume)
        elif detail.ohlcv:
            vol_map.setdefault(code, detail.ohlcv[-1].volume)

    return val_map, vol_map, chg_map


def compute_ticker_flow_metrics(
    code: str,
    *,
    current_slot: SlotCode,
    current_value_100m: float,
    current_volume: int,
    current_change_pct: float,
    prev_day_volume: int = 0,
    ohlcv_df: pd.DataFrame | None = None,
    trading_date: str = "",
    prior_slot_maps: dict[
        SlotCode,
        tuple[dict[str, float], dict[str, int], dict[str, float]],
    ]
    | None = None,
) -> TickerFlowMetrics:
    """Compute 4-slot `value_slots`, `value_deltas`, `volume_deltas`, `value_accel_ratio`, and `rvol_20d`."""
    slot_maps = prior_slot_maps or {}
    cur_slot_idx = ORDERED_SLOTS.index(current_slot)

    value_slots: list[float | None] = [None, None, None, None]
    vol_slots: list[int | None] = [None, None, None, None]
    slot_change_pcts: list[float | None] = [None, None, None, None]

    for idx, sc in enumerate(ORDERED_SLOTS):
        if idx < cur_slot_idx:
            maps = slot_maps.get(sc)
            if maps is not None:
                val_m, vol_m, chg_m = maps
                if code in val_m:
                    value_slots[idx] = round(float(val_m[code]), 1)
                if code in vol_m:
                    vol_slots[idx] = int(vol_m[code])
                if code in chg_m:
                    slot_change_pcts[idx] = round(float(chg_m[code]), 2)
        elif idx == cur_slot_idx:
            value_slots[idx] = round(float(current_value_100m), 1)
            vol_slots[idx] = int(current_volume) if current_volume > 0 else None
            slot_change_pcts[idx] = round(float(current_change_pct), 2)

    # Compute slot-by-slot net increments (`value_deltas`, `volume_deltas`)
    value_deltas: list[float | None] = [None, None, None, None]
    volume_deltas: list[int | None] = [None, None, None, None]

    last_seen_val: float | None = None
    last_seen_vol: int | None = None
    observed_val_deltas: list[tuple[int, float]] = []

    for idx in range(cur_slot_idx + 1):
        v_cur = value_slots[idx]
        if v_cur is not None:
            if last_seen_val is None:
                # If idx == 0 (10:00), entire cumulative value since 09:00 is the 09~10 delta.
                # If earlier slots were not recorded today, still expose initial observed bar cleanly.
                delta_v = round(max(0.0, v_cur), 1)
            else:
                delta_v = round(max(0.0, v_cur - last_seen_val), 1)
            value_deltas[idx] = delta_v
            observed_val_deltas.append((idx, delta_v))
            last_seen_val = v_cur

        vol_cur = vol_slots[idx]
        if vol_cur is not None:
            if last_seen_vol is None:
                delta_vol = max(0, vol_cur)
            else:
                delta_vol = max(0, vol_cur - last_seen_vol)
            volume_deltas[idx] = delta_vol
            last_seen_vol = vol_cur

    # Acceleration ratio: current slot delta / immediately preceding observed slot delta
    value_accel_ratio: float | None = None
    if len(observed_val_deltas) >= 2:
        _prev_i, prev_d = observed_val_deltas[-2]
        _cur_i, cur_d = observed_val_deltas[-1]
        if prev_d >= 3.0:
            value_accel_ratio = round(cur_d / prev_d, 2)

    # 20-day RVOL & 20-day lightweight daily volume/value history
    rvol_20d: float | None = None
    rvol_projected: float | None = None
    daily_vol_history: list[DailyVolHistoryPoint] = []
    elapsed_factor = SLOT_ELAPSED_VOLUME_FACTOR.get(current_slot, 1.0)

    if ohlcv_df is not None and not ohlcv_df.empty and len(ohlcv_df) >= 5:
        closes = ohlcv_df["close"].to_numpy(dtype=float)
        vols = ohlcv_df["volume"].to_numpy(dtype=float)
        dates = ohlcv_df["date"].astype(str).tolist()

        last_bar_is_today = bool(trading_date and dates[-1] == trading_date)
        prior_vols = vols[-21:-1] if (last_bar_is_today and len(vols) >= 6) else vols[-20:]
        avg_vol_20 = float(np.mean(prior_vols)) if len(prior_vols) > 0 else 0.0

        eff_cur_vol = float(current_volume) if current_volume > 0 else float(vols[-1])
        if avg_vol_20 > 0 and eff_cur_vol > 0:
            rvol_20d = round(eff_cur_vol / avg_vol_20, 2)
            rvol_projected = round((eff_cur_vol / max(0.25, elapsed_factor)) / avg_vol_20, 2)

        # Build last 20 trading days lightweight array
        start_idx = max(0, len(ohlcv_df) - 20)
        for i in range(start_idx, len(ohlcv_df)):
            prev_c = closes[i - 1] if i > 0 else closes[i]
            chg_pct = round(((closes[i] - prev_c) / prev_c) * 100.0, 2) if prev_c > 0 else 0.0
            is_today_bar = last_bar_is_today and i == len(ohlcv_df) - 1
            bar_vol = int(eff_cur_vol) if is_today_bar else int(vols[i])
            bar_tv = (
                round(current_value_100m, 1)
                if (is_today_bar and current_value_100m > 0)
                else round((closes[i] * bar_vol) / 100_000_000.0, 1)
            )
            daily_vol_history.append(
                DailyVolHistoryPoint(
                    date=dates[i],
                    close_chg_pct=current_change_pct if is_today_bar else chg_pct,
                    volume=bar_vol,
                    trading_value=bar_tv,
                )
            )
    elif prev_day_volume > 0 and current_volume > 0:
        rvol_20d = round(current_volume / prev_day_volume, 2)
        rvol_projected = round((current_volume / max(0.25, elapsed_factor)) / prev_day_volume, 2)

    return TickerFlowMetrics(
        value_slots=value_slots,
        value_deltas=value_deltas,
        volume_deltas=volume_deltas,
        slot_change_pcts=slot_change_pcts,
        value_accel_ratio=value_accel_ratio,
        rvol_20d=rvol_20d,
        rvol_projected=rvol_projected,
        daily_vol_history=daily_vol_history,
    )


def build_prior_slot_lookup(
    prior_snapshots: list[MarketSnapshot],
) -> dict[SlotCode, tuple[dict[str, float], dict[str, int], dict[str, float]]]:
    """Pre-index prior intraday snapshots by slot code for O(1) per-ticker lookup."""
    return {
        snap.meta.slot: _extract_snapshot_quote_maps(snap)
        for snap in prior_snapshots
    }
