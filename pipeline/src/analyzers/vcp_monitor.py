"""Notable Money-Flow VCP 3-Track Monitor & KRX Risk/Reward Trade Planner.

Collects & persists notable stocks that triggered KRX money-flow signals:
- Leading Sector Leaders (`LEADING_SECTOR`)
- Top Trading Value Common Stocks (`TRADING_VALUE`)
- Volume / Trading-Value Surge Common Stocks (`VOLUME_SURGE`)
- Smart Money & Confluence Radar Leaders (`SMART_MONEY`)

Maintains a rolling pool (`web/public/data/vcp_watchlist_pool.json`) so stocks
that explode in trading value on Day T0 continue to be tracked on Days T+1..T+30
even when their daily volume dries up (VDU) while forming a VCP base!
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

from src.analyzers.patterns import _prepare_working_df, compute_ticker_metrics
from src.analyzers.sectors import SectorAnalysisResult
from src.analyzers.universe import CandidateStockBundle, UniverseFunnelOutput
from src.config import KST, SlotCode
from src.providers.base import DataProvider
from src.schemas import (
    ConfluenceItem,
    RankedStockItem,
    SmartMoneySection,
    VcpFitGrade,
    VcpMonitorItem,
    VcpMonitorSection,
    VcpPoolEntry,
    VcpPoolStore,
    VcpSourceKind,
    VcpStageCategory,
    VcpTrackType,
)

logger = logging.getLogger(__name__)

POOL_FILENAME = "vcp_watchlist_pool.json"
TRACK_LABELS: dict[VcpTrackType, str] = {
    "TRACK_1_STAGE2": "트랙1 · Stage 2 정배열",
    "TRACK_2_MA_CONVERGENCE": "트랙2 · 바닥·3선 수렴",
    "TRACK_3_TIGHT_FLAG": "트랙3 · 2~3일 플래그",
}
FIT_ORDER: dict[VcpFitGrade, int] = {"강함": 3, "관찰 필요": 2, "형성 대기": 1}
STAGE_ORDER: dict[VcpStageCategory, int] = {
    "ACTIONABLE": 4,
    "REVALIDATION": 3,
    "FORMING": 2,
    "INVALIDATED": 1,
}


def round_krx_tick(price: float) -> float:
    """Round KRW price to unified 2023+ KRX tick size."""
    if price <= 0:
        return 0.0
    if price < 2_000:
        tick = 1
    elif price < 5_000:
        tick = 5
    elif price < 20_000:
        tick = 10
    elif price < 50_000:
        tick = 50
    elif price < 200_000:
        tick = 100
    elif price < 500_000:
        tick = 500
    else:
        tick = 1_000
    return float(int(round(price / tick) * tick))


def _compute_wilder_rsi14(closes: np.ndarray, period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    diffs = np.diff(closes)
    gains = np.maximum(diffs[:period], 0.0)
    losses = np.maximum(-diffs[:period], 0.0)
    avg_gain = float(np.mean(gains))
    avg_loss = float(np.mean(losses))
    for d in diffs[period:]:
        g = max(0.0, float(d))
        l = max(0.0, -float(d))
        avg_gain = ((avg_gain * (period - 1)) + g) / period
        avg_loss = ((avg_loss * (period - 1)) + l) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _depth_pct(highs: np.ndarray, lows: np.ndarray) -> float:
    if len(highs) == 0:
        return 0.0
    max_h = float(np.max(highs))
    min_l = float(np.min(lows))
    if max_h <= 0:
        return 0.0
    return round(((max_h - min_l) / max_h) * 100.0, 2)


def compute_minervini_contractions(
    highs: np.ndarray, lows: np.ndarray, lookback: int = 90
) -> tuple[int, list[float]]:
    """Estimate Mark Minervini swing contraction count (1T~6T) and progressive depths (%)."""
    n = min(len(highs), len(lows))
    if n < 12:
        return 0, []

    win = min(lookback, n)
    h = highs[-win:]
    l = lows[-win:]
    m = len(h)

    # Locate base starting peak excluding the final 3 bars in case breakout just occurred
    search_end = max(6, m - 3)
    peak_idx = int(np.argmax(h[:search_end]))

    extrema: list[tuple[str, int, float]] = [("H", peak_idx, float(h[peak_idx]))]
    for i in range(peak_idx + 1, m):
        r = 1 if i >= m - 4 else 2
        lo_bound = max(peak_idx, i - r)
        hi_bound = min(m, i + r + 1)
        is_peak = float(h[i]) >= float(np.max(h[lo_bound:hi_bound]))
        is_trough = float(l[i]) <= float(np.min(l[lo_bound:hi_bound]))

        if is_peak and not is_trough:
            if extrema[-1][0] == "H":
                if float(h[i]) >= extrema[-1][2]:
                    extrema[-1] = ("H", i, float(h[i]))
            else:
                extrema.append(("H", i, float(h[i])))
        elif is_trough and not is_peak:
            if extrema[-1][0] == "L":
                if float(l[i]) <= extrema[-1][2]:
                    extrema[-1] = ("L", i, float(l[i]))
            else:
                extrema.append(("L", i, float(l[i])))

    # Capture active right-edge contraction if series ended on a high pivot
    if extrema[-1][0] == "H" and extrema[-1][1] < m - 1:
        tail_idx = extrema[-1][1] + 1
        rel_min = int(np.argmin(l[tail_idx:]))
        extrema.append(("L", tail_idx + rel_min, float(l[tail_idx + rel_min])))

    waves: list[float] = []
    for idx in range(len(extrema) - 1):
        k1, _, v1 = extrema[idx]
        k2, _, v2 = extrema[idx + 1]
        if k1 == "H" and k2 == "L" and v1 > 0 and v1 >= v2:
            d = round(((v1 - v2) / v1) * 100.0, 1)
            is_last_pair = idx >= len(extrema) - 2
            if d >= 1.0 or (is_last_pair and d >= 0.5):
                waves.append(d)

    if not waves:
        fallback_d = round(_depth_pct(h[peak_idx:], l[peak_idx:]), 1)
        return (1, [fallback_d]) if fallback_d >= 0.5 else (0, [])

    # Extract longest progressive left-to-right tightening chain ending at latest wave
    chain = [waves[-1]]
    for prev_d in reversed(waves[:-1]):
        if len(chain) >= 6:
            break
        if prev_d >= chain[0] * 0.92:
            chain.insert(0, prev_d)
        else:
            break

    # Require overall narrowing when counting >= 2 contractions
    while len(chain) >= 2 and chain[0] <= chain[-1] * 1.05:
        chain.pop(0)

    return len(chain), chain


def _load_or_seed_pool(output_dir: Path, trading_date: str) -> dict[str, VcpPoolEntry]:
    """Load rolling `vcp_watchlist_pool.json` or seed from prior snapshot directories."""
    pool_path = output_dir / POOL_FILENAME
    entries: dict[str, VcpPoolEntry] = {}

    if pool_path.is_file():
        try:
            store = VcpPoolStore.model_validate_json(pool_path.read_text(encoding="utf-8"))
            entries.update(store.entries)
            return entries
        except Exception as exc:
            logger.warning("Failed to parse %s, rebuilding pool: %s", pool_path, exc)

    # Auto-seed from existing historical YYYY-MM-DD/1600.json snapshots if present
    if output_dir.is_dir():
        hist_dirs = sorted(
            [p for p in output_dir.iterdir() if p.is_dir() and len(p.name) == 10 and p.name <= trading_date],
            key=lambda p: p.name,
        )
        for d_dir in hist_dirs[-20:]:
            snap_file = d_dir / "1600.json"
            if not snap_file.is_file():
                slots = sorted(d_dir.glob("*.json"))
                if not slots:
                    continue
                snap_file = slots[-1]
            try:
                raw = json.loads(snap_file.read_text(encoding="utf-8"))
                snap_date = str((raw.get("meta") or {}).get("date") or d_dir.name)
                mf = raw.get("money_flow") or {}
                for sec in (mf.get("leading_sectors") or [])[:10]:
                    s_name = str(sec.get("name") or "")
                    for ldr in sec.get("leaders") or []:
                        code = str(ldr.get("code") or "")
                        if not code:
                            continue
                        _merge_pool_signal(
                            entries,
                            code=code,
                            name=str(ldr.get("name") or code),
                            market="KOSDAQ" if ldr.get("market") == "KOSDAQ" else "KOSPI",
                            sector_name=s_name,
                            themes=[s_name] if s_name else [],
                            trading_date=snap_date,
                            source_kind="LEADING_SECTOR",
                            badge=f"주도섹터:{s_name}" if s_name else "주도섹터",
                            tv_100m=float(ldr.get("trading_value_100m") or 0.0),
                            vs_pct=0.0,
                            price=float(ldr.get("price") or 0.0),
                        )
                for row in (mf.get("trading_value_top") or [])[:25]:
                    if row.get("is_etf_etn_spac"):
                        continue
                    code = str(row.get("code") or "")
                    if code:
                        _merge_pool_signal(
                            entries,
                            code=code,
                            name=str(row.get("name") or code),
                            market="KOSDAQ" if row.get("market") == "KOSDAQ" else "KOSPI",
                            sector_name=str(row.get("sector_name") or ""),
                            themes=list(row.get("themes") or []),
                            trading_date=snap_date,
                            source_kind="TRADING_VALUE",
                            badge="거래대금TOP",
                            tv_100m=float(row.get("trading_value_100m") or 0.0),
                            vs_pct=float(row.get("volume_surge_pct") or 0.0),
                            price=float(row.get("price") or 0.0),
                        )
                for row in (mf.get("volume_surge_top") or [])[:25]:
                    if row.get("is_etf_etn_spac") or float(row.get("trading_value_100m") or 0.0) < 25.0:
                        continue
                    code = str(row.get("code") or "")
                    vs_val = float(row.get("volume_surge_pct") or 0.0)
                    if code:
                        _merge_pool_signal(
                            entries,
                            code=code,
                            name=str(row.get("name") or code),
                            market="KOSDAQ" if row.get("market") == "KOSDAQ" else "KOSPI",
                            sector_name=str(row.get("sector_name") or ""),
                            themes=list(row.get("themes") or []),
                            trading_date=snap_date,
                            source_kind="VOLUME_SURGE",
                            badge=f"거래량급증({int(round(vs_val))}%)" if vs_val > 0 else "거래량급증",
                            tv_100m=float(row.get("trading_value_100m") or 0.0),
                            vs_pct=vs_val,
                            price=float(row.get("price") or 0.0),
                        )
            except Exception:
                continue

    return entries


def _merge_pool_signal(
    entries: dict[str, VcpPoolEntry],
    *,
    code: str,
    name: str,
    market: str,
    sector_name: str,
    themes: list[str],
    trading_date: str,
    source_kind: VcpSourceKind,
    badge: str,
    tv_100m: float,
    vs_pct: float,
    price: float,
) -> None:
    mkt = "KOSDAQ" if market == "KOSDAQ" else "KOSPI"
    existing = entries.get(code)
    if existing is None:
        entries[code] = VcpPoolEntry(
            code=code,
            name=name,
            market=mkt,
            sector_name=sector_name,
            themes=themes[:4],
            first_detected_date=trading_date,
            last_signal_date=trading_date,
            signal_days_count=1,
            source_kinds=[source_kind],
            source_badges=[badge],
            peak_trading_value_100m=round(tv_100m, 1),
            peak_volume_surge_pct=round(vs_pct, 1),
            trigger_price=price,
        )
        return

    new_days = existing.signal_days_count + (
        1 if trading_date > existing.last_signal_date else 0
    )
    kinds = list(dict.fromkeys([*existing.source_kinds, source_kind]))
    # Keep concise unique badges (replace older volume surge % badge if new one arrives)
    filtered_badges = [
        b
        for b in existing.source_badges
        if not (badge.startswith("거래량급증") and b.startswith("거래량급증"))
    ]
    badges = list(dict.fromkeys([*filtered_badges, badge]))[:5]

    entries[code] = existing.model_copy(
        update={
            "name": name or existing.name,
            "sector_name": sector_name or existing.sector_name,
            "themes": list(dict.fromkeys([*existing.themes, *themes]))[:4],
            "last_signal_date": max(existing.last_signal_date, trading_date),
            "signal_days_count": new_days,
            "source_kinds": kinds,
            "source_badges": badges,
            "peak_trading_value_100m": round(
                max(existing.peak_trading_value_100m, tv_100m), 1
            ),
            "peak_volume_surge_pct": round(
                max(existing.peak_volume_surge_pct, vs_pct), 1
            ),
            "trigger_price": price if price > 0 else existing.trigger_price,
        }
    )


def update_and_persist_notable_pool(
    output_dir: Path,
    trading_date: str,
    funnel_out: UniverseFunnelOutput,
    sector_res: SectorAnalysisResult,
    smart_money: SmartMoneySection,
    confluence_items: list[ConfluenceItem],
    *,
    max_retention_days: int = 40,
    max_pool_size: int = 110,
) -> dict[str, VcpPoolEntry]:
    """Ingest today's notable money-flow stocks into the rolling pool and persist JSON."""
    entries = _load_or_seed_pool(output_dir, trading_date)

    # 1. Leading Sectors' representative stocks
    for sec in sector_res.leading_sectors[:10]:
        for ldr in sec.leaders:
            cand = funnel_out.candidates.get(ldr.code)
            if cand and cand.base_quote.is_etf_etn_spac:
                continue
            _merge_pool_signal(
                entries,
                code=ldr.code,
                name=ldr.name,
                market=ldr.market,
                sector_name=sec.name,
                themes=[sec.name],
                trading_date=trading_date,
                source_kind="LEADING_SECTOR",
                badge=f"주도섹터:{sec.name}",
                tv_100m=ldr.trading_value_100m,
                vs_pct=cand.base_quote.volume_surge_pct if cand else 0.0,
                price=ldr.price,
            )

    # 2. Top Trading Value Common Stocks (Top 25)
    common_tv = [x for x in funnel_out.trading_value_top_all if not x.is_etf_etn_spac][:25]
    for item in common_tv:
        _merge_pool_signal(
            entries,
            code=item.code,
            name=item.name,
            market=item.market,
            sector_name=item.sector_name,
            themes=item.themes,
            trading_date=trading_date,
            source_kind="TRADING_VALUE",
            badge="거래대금TOP",
            tv_100m=item.trading_value_100m,
            vs_pct=item.volume_surge_pct,
            price=item.price,
        )

    # 3. Top Volume / Trading-Value Surge Common Stocks (Top 25 with >= 25억 value)
    common_vs = [
        x
        for x in funnel_out.volume_surge_top_all
        if not x.is_etf_etn_spac and x.trading_value_100m >= 25.0
    ][:25]
    for item in common_vs:
        _merge_pool_signal(
            entries,
            code=item.code,
            name=item.name,
            market=item.market,
            sector_name=item.sector_name,
            themes=item.themes,
            trading_date=trading_date,
            source_kind="VOLUME_SURGE",
            badge=f"거래량급증({int(round(item.volume_surge_pct))}%)",
            tv_100m=item.trading_value_100m,
            vs_pct=item.volume_surge_pct,
            price=item.price,
        )

    # 4. Smart Money Dual-Buy / Streak & Confluence Leaders
    for sm in smart_money.items[:18]:
        if "DUAL_BUY" in sm.badges or "ACCUM_STREAK" in sm.badges:
            _merge_pool_signal(
                entries,
                code=sm.code,
                name=sm.name,
                market=sm.market,
                sector_name=sm.sector_name,
                themes=[],
                trading_date=trading_date,
                source_kind="SMART_MONEY",
                badge="외인·기관양매수" if "DUAL_BUY" in sm.badges else "기관·외인연속매집",
                tv_100m=sm.trading_value_100m,
                vs_pct=0.0,
                price=sm.price,
            )

    for cf in confluence_items[:15]:
        if cf.pillar_count >= 3:
            _merge_pool_signal(
                entries,
                code=cf.code,
                name=cf.name,
                market=cf.market,
                sector_name=cf.sector_name,
                themes=[],
                trading_date=trading_date,
                source_kind="SMART_MONEY",
                badge=f"컨플루언스({cf.pillar_count}축)",
                tv_100m=cf.trading_value_100m,
                vs_pct=0.0,
                price=cf.price,
            )

    # Prune expired entries (> max_retention_days) and cap size
    try:
        cur_dt = dt.date.fromisoformat(trading_date)
    except ValueError:
        cur_dt = dt.datetime.now(tz=KST).date()

    valid_entries: list[VcpPoolEntry] = []
    for ent in entries.values():
        try:
            last_dt = dt.date.fromisoformat(ent.last_signal_date)
            if (cur_dt - last_dt).days > max_retention_days:
                continue
        except ValueError:
            pass
        valid_entries.append(ent)

    valid_entries.sort(
        key=lambda e: (
            e.last_signal_date,
            len(e.source_kinds),
            e.peak_trading_value_100m,
        ),
        reverse=True,
    )
    trimmed = {e.code: e for e in valid_entries[:max_pool_size]}

    store = VcpPoolStore(
        updated_at=dt.datetime.now(tz=KST).isoformat(timespec="seconds"),
        entries=trimmed,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    pool_path = output_dir / POOL_FILENAME
    tmp_path = pool_path.with_suffix(".json.tmp")
    tmp_path.write_text(store.model_dump_json(indent=2), encoding="utf-8")
    tmp_path.replace(pool_path)

    return trimmed


def backfill_quiet_pool_candidates(
    pool_entries: dict[str, VcpPoolEntry],
    funnel_out: UniverseFunnelOutput,
    provider: DataProvider,
    *,
    ohlcv_bars: int = 250,
    max_workers: int = 6,
) -> None:
    """Fetch daily OHLCV for pooled stocks that went quiet today so VDU VCPs stay tracked."""
    missing_codes = [c for c in pool_entries if c not in funnel_out.candidates]
    if not missing_codes:
        return

    def _fetch_one(code: str) -> tuple[str, pd.DataFrame]:
        return code, provider.fetch_daily_ohlcv(code, count=ohlcv_bars)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_fetch_one, c) for c in missing_codes]
        for fut in as_completed(futures):
            try:
                code, df = fut.result()
            except Exception as exc:
                logger.debug("Quiet pool OHLCV backfill skipped: %s", exc)
                continue
            if df is None or df.empty or len(df) < 25:
                continue

            ent = pool_entries[code]
            last = df.iloc[-1]
            prev = df.iloc[-2] if len(df) >= 2 else last
            close_p = float(last["close"])
            prev_c = float(prev["close"])
            chg = close_p - prev_c
            chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c > 0 else 0.0
            vol = int(last["volume"])
            prev_vol = int(prev["volume"])
            tv_100m = round((close_p * vol) / 100_000_000.0, 1)

            quote = RankedStockItem(
                code=code,
                name=ent.name,
                market=ent.market,
                security_type="STOCK",
                is_etf_etn_spac=False,
                price=close_p,
                change=round(chg, 2),
                change_pct=chg_pct,
                open_price=float(last["open"]),
                high_price=float(last["high"]),
                low_price=float(last["low"]),
                volume=vol,
                prev_volume=prev_vol,
                volume_surge_pct=round((vol / max(1, prev_vol)) * 100.0, 1),
                trading_value_100m=tv_100m,
                sector_name=ent.sector_name,
                themes=ent.themes,
            )
            funnel_out.candidates[code] = CandidateStockBundle(
                code=code,
                name=ent.name,
                market=ent.market,
                base_quote=quote,
                ohlcv_df=df,
            )


def _evaluate_single_vcp_candidate(
    ent: VcpPoolEntry,
    bundle: CandidateStockBundle,
    trading_date: str,
    slot: SlotCode,
) -> VcpMonitorItem | None:
    df = _prepare_working_df(bundle, trading_date)
    n = len(df)
    if n < 30:
        return None

    closes = df["close"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float)

    price = float(closes[-1])
    if price <= 0:
        return None

    c20 = _depth_pct(highs[-20:], lows[-20:])
    c10 = _depth_pct(highs[-10:], lows[-10:])
    c5 = _depth_pct(highs[-5:], lows[-5:])
    minervini_cnt, minervini_depths = compute_minervini_contractions(highs, lows)

    is_contracting = (c20 + 0.4 >= c10) and (c10 + 0.4 >= c5) and (c5 <= c20 * 0.84)
    higher_lows = float(np.min(lows[-5:])) > float(np.min(lows[-20:-5]))

    vol_30 = float(np.mean(vols[-min(30, n) :]))
    vdu_ratio: float | None = None
    latest_vol_ratio: float | None = None
    vdu_pass = False
    bo_vol_surge = False
    if vol_30 > 0 and n >= 7:
        v5_cur = float(np.mean(vols[-5:]))
        v5_pre = float(np.mean(vols[-6:-1]))
        vdu_ratio = round(min(v5_cur, v5_pre) / vol_30, 2)
        vdu_pass = vdu_ratio <= 0.78
        latest_vol_ratio = round(float(vols[-1]) / vol_30, 2)
        bo_vol_surge = latest_vol_ratio >= 1.40 and price >= float(closes[-2])

    rsi_14 = _compute_wilder_rsi14(closes, period=14)
    rsi_ok = rsi_14 is not None and rsi_14 >= 53.0

    ma5 = float(np.mean(closes[-5:]))
    ma10 = float(np.mean(closes[-10:]))
    ma20 = float(np.mean(closes[-20:]))
    ma50 = float(np.mean(closes[-50:])) if n >= 50 else None
    ma150 = float(np.mean(closes[-150:])) if n >= 150 else None
    ma200 = float(np.mean(closes[-200:])) if n >= 200 else None

    high_52w = float(np.max(highs[-min(250, n) :]))
    dd_52w_pct = ((high_52w - price) / high_52w) * 100.0 if high_52w > 0 else 100.0

    # --- Track 1: Stage 2 Trend Continuation ---
    stage2_aligned = False
    if ma50 is not None and ma150 is not None:
        stage2_aligned = (
            price >= ma50 * 0.985
            and ma50 >= ma150 * 0.985
            and (ma200 is None or ma150 >= ma200 * 0.98)
            and dd_52w_pct <= 25.0
        )
    elif ma50 is not None:
        stage2_aligned = price >= ma50 and ma20 >= ma50 * 0.99 and dd_52w_pct <= 25.0

    t1_traits = sum(
        [
            1 if is_contracting else 0,
            1 if higher_lows else 0,
            1 if (vdu_pass or bo_vol_surge) else 0,
            1 if rsi_ok else 0,
        ]
    )
    t1_fit: VcpFitGrade = (
        "강함"
        if (stage2_aligned and t1_traits == 4)
        else ("관찰 필요" if (stage2_aligned and t1_traits >= 2) else "형성 대기")
    )
    t1_piv_win = highs[-15:-1] if (bo_vol_surge and n > 15) else highs[-15:]
    t1_pivot = float(np.max(t1_piv_win))
    t1_low = float(np.min(lows[-6:]))

    # --- Track 2: Bottom Escape & 3-MA (5/10/20) Convergence ---
    ma_min = min(ma5, ma10, ma20)
    ma_max = max(ma5, ma10, ma20)
    ma_spread_pct = round(((ma_max - ma_min) / ma_min) * 100.0, 2) if ma_min > 0 else 99.0
    t2_converged = ma_spread_pct <= 5.0
    t2_above = price >= ma_max * 0.99
    t2_holding = price >= ma_min * 0.985
    t2_fit: VcpFitGrade = (
        "강함"
        if (t2_converged and t2_above and higher_lows and (vdu_pass or bo_vol_surge) and rsi_ok)
        else (
            "관찰 필요"
            if (ma_spread_pct <= 6.8 and t2_holding and (higher_lows or vdu_pass or is_contracting))
            else "형성 대기"
        )
    )
    t2_piv_win = highs[-12:-1] if (bo_vol_surge and n > 12) else highs[-12:]
    t2_pivot = float(np.max(t2_piv_win))
    t2_low = float(np.min(lows[-6:]))

    # --- Track 3: Surge Impulse + 2~3 Day Tight Pause Flag ---
    best_imp_gain: float | None = None
    best_pause_range: float | None = None
    t3_fit: VcpFitGrade = "형성 대기"
    t3_pivot = t1_pivot
    t3_low = float(np.min(lows[-3:]))

    for p_days in (2, 3):
        if n < p_days + 11:
            continue
        p_highs = highs[-p_days:]
        p_lows = lows[-p_days:]
        p_vols = vols[-p_days:]
        imp_highs = highs[-(p_days + 10) : -p_days]
        imp_lows = lows[-(p_days + 10) : -p_days]
        imp_vols = vols[-(p_days + 10) : -p_days]

        min_idx = int(np.argmin(imp_lows))
        imp_low = float(imp_lows[min_idx])
        imp_high = float(np.max(imp_highs[min_idx:]))
        if imp_low <= 0:
            continue
        imp_gain = round(((imp_high - imp_low) / imp_low) * 100.0, 2)
        p_range = _depth_pct(p_highs, p_lows)
        pb_from_high = ((imp_high - price) / imp_high) * 100.0 if imp_high > 0 else 100.0
        p_vol_dry = float(np.mean(p_vols)) <= float(np.mean(imp_vols)) * 0.82 or vdu_pass

        if best_imp_gain is None or (imp_gain >= 6.5 and (best_pause_range is None or p_range < best_pause_range)):
            best_imp_gain = imp_gain
            best_pause_range = p_range
            t3_pivot = max(imp_high, float(np.max(p_highs)))
            t3_low = float(np.min(p_lows))

            if imp_gain >= 6.5 and p_range <= 4.5 and pb_from_high <= 4.0 and p_vol_dry and price >= ma20 and rsi_ok:
                t3_fit = "강함"
            elif imp_gain >= 6.0 and p_range <= 6.0 and pb_from_high <= 5.5 and price >= ma20:
                if FIT_ORDER["관찰 필요"] > FIT_ORDER[t3_fit]:
                    t3_fit = "관찰 필요"

    # Select best-fitting track (prefer Track 3 when surge stock pauses tightly, then Track 1, then Track 2)
    track_candidates: list[tuple[VcpTrackType, VcpFitGrade, float, float]] = [
        ("TRACK_3_TIGHT_FLAG", t3_fit, t3_pivot, t3_low),
        ("TRACK_1_STAGE2", t1_fit, t1_pivot, t1_low),
        ("TRACK_2_MA_CONVERGENCE", t2_fit, t2_pivot, t2_low),
    ]
    selected_track, fit_grade, raw_pivot, raw_low = max(
        track_candidates,
        key=lambda item: (
            FIT_ORDER[item[1]],
            2 if (item[0] == "TRACK_3_TIGHT_FLAG" and "VOLUME_SURGE" in ent.source_kinds) else 1,
        ),
    )

    # KRX Tick-Rounded Order & R/R Levels
    pivot_price = max(round_krx_tick(raw_pivot), round_krx_tick(price * 0.96))
    last_low = min(round_krx_tick(raw_low), pivot_price)
    signal_entry = round_krx_tick(pivot_price * 1.001)
    if signal_entry < pivot_price:
        signal_entry = pivot_price
    worst_entry = round_krx_tick(pivot_price * 1.02)
    stop_price = round_krx_tick(last_low * 0.99)
    if stop_price >= signal_entry:
        stop_price = round_krx_tick(signal_entry * 0.96)

    r_sig = max(1.0, signal_entry - stop_price)
    r_wst = max(1.0, worst_entry - stop_price)
    target_2r = round_krx_tick(signal_entry + 2.0 * r_sig)
    target_3r = round_krx_tick(signal_entry + 3.0 * r_sig)
    risk_pct_worst = round((r_wst / worst_entry) * 100.0, 2) if worst_entry > 0 else 99.0
    dist_to_pivot_pct = round(((price - pivot_price) / pivot_price) * 100.0, 2) if pivot_price > 0 else 0.0

    # Ensure StockDetailDrawer also gets pattern_metrics if it wasn't computed yet
    if bundle.code and slot:
        _ = compute_ticker_metrics

    reasons: list[str] = []
    trend_broken = ma50 is not None and price < ma50 * 0.93 and price < ma20 * 0.95
    chase_exceeded = price > worst_entry + 1e-6
    stop_too_wide = risk_pct_worst > 8.0
    below_pivot = dist_to_pivot_pct < -3.8
    overext_50dma = ma50 is not None and ((price / ma50) - 1.0) * 100.0 >= 24.0

    if chase_exceeded:
        reasons.append("CHASE_EXCEEDED")
    if trend_broken:
        reasons.append("TREND_BROKEN")
    if stop_too_wide:
        reasons.append("STOP_TOO_WIDE")
    if below_pivot:
        reasons.append("BELOW_PIVOT_FORMING")
    if not vdu_pass and not bo_vol_surge:
        reasons.append("VDU_DEVELOPING")
    if overext_50dma:
        reasons.append("OVEREXTENDED_50DMA")

    # Classify into 4 VCP Monitoring Stages
    if chase_exceeded or trend_broken:
        stage: VcpStageCategory = "INVALIDATED"
    elif fit_grade == "강함" and not stop_too_wide and not below_pivot and not overext_50dma:
        stage = "ACTIONABLE"
    elif fit_grade in {"강함", "관찰 필요"} and not stop_too_wide and dist_to_pivot_pct >= -4.8:
        stage = "REVALIDATION"
    else:
        stage = "FORMING"

    # Quantitative VCP Score (0~100) for ranking within stage
    base_score = 48.0 + FIT_ORDER[fit_grade] * 12.0
    if is_contracting:
        base_score += 8.0
    if higher_lows:
        base_score += 6.0
    if vdu_pass:
        base_score += 7.0
    elif bo_vol_surge:
        base_score += 6.0
    if not stop_too_wide:
        base_score += 8.0
    else:
        base_score -= min(14.0, (risk_pct_worst - 8.0) * 1.1)
    if abs(dist_to_pivot_pct) <= 3.0:
        base_score += 5.0
    vcp_score = round(min(99.0, max(20.0, base_score)), 1)

    try:
        tracked_days = max(
            1,
            (
                dt.date.fromisoformat(trading_date)
                - dt.date.fromisoformat(ent.first_detected_date)
            ).days
            + 1,
        )
    except ValueError:
        tracked_days = ent.signal_days_count

    if selected_track == "TRACK_3_TIGHT_FLAG" and best_imp_gain is not None:
        summary_note = (
            f"직전 10일 급등 +{best_imp_gain:.1f}% 후 단기 변동폭 {best_pause_range:.1f}% 숨고르기 · "
            f"VDU {vdu_ratio if vdu_ratio is not None else '-'}x · 손절폭 {risk_pct_worst:.1f}%"
        )
    elif selected_track == "TRACK_2_MA_CONVERGENCE":
        summary_note = (
            f"5/10/20일선 이격 {ma_spread_pct:.1f}% 수렴 · 변동폭 {c20:.1f}%→{c10:.1f}%→{c5:.1f}% · "
            f"VDU {vdu_ratio if vdu_ratio is not None else '-'}x"
        )
    else:
        summary_note = (
            f"Stage 2 수축 {c20:.1f}%→{c10:.1f}%→{c5:.1f}% · "
            f"VDU {vdu_ratio if vdu_ratio is not None else '-'}x · RSI {rsi_14 if rsi_14 is not None else '-'}"
        )

    q = bundle.base_quote
    return VcpMonitorItem(
        code=ent.code,
        name=q.name or ent.name,
        market=q.market,
        sector_name=q.sector_name or ent.sector_name,
        price=price,
        change_pct=q.change_pct,
        trading_value_100m=q.trading_value_100m,
        market_cap_100m=q.market_cap_100m,
        first_detected_date=ent.first_detected_date,
        last_signal_date=ent.last_signal_date,
        tracked_days=tracked_days,
        is_today_signal=(ent.last_signal_date == trading_date),
        source_kinds=ent.source_kinds,
        source_badges=ent.source_badges,
        peak_trading_value_100m=max(ent.peak_trading_value_100m, q.trading_value_100m),
        peak_volume_surge_pct=max(ent.peak_volume_surge_pct, q.volume_surge_pct),
        track=selected_track,
        track_label=TRACK_LABELS[selected_track],
        fit_grade=fit_grade,
        stage=stage,
        vcp_score=vcp_score,
        pivot_price=pivot_price,
        signal_entry=signal_entry,
        worst_entry=worst_entry,
        stop_price=stop_price,
        target_2r=target_2r,
        target_3r=target_3r,
        risk_pct_worst=risk_pct_worst,
        distance_to_pivot_pct=dist_to_pivot_pct,
        contraction_20d_pct=c20,
        contraction_10d_pct=c10,
        contraction_5d_pct=c5,
        minervini_contractions=minervini_cnt,
        minervini_depths_pct=minervini_depths,
        higher_lows=higher_lows,
        vdu_ratio=vdu_ratio,
        latest_vol_ratio=latest_vol_ratio,
        rsi_14=rsi_14,
        ma_spread_pct=ma_spread_pct,
        impulse_gain_10d_pct=best_imp_gain,
        pause_range_3d_pct=best_pause_range,
        reason_codes=reasons,
        summary_note=summary_note,
    )


def analyze_vcp_monitor(
    pool_entries: dict[str, VcpPoolEntry],
    candidates: dict[str, CandidateStockBundle],
    *,
    trading_date: str,
    slot: SlotCode,
) -> VcpMonitorSection:
    """Evaluate 3-Track VCP formation & KRX R/R entry plans across all pooled notable stocks."""
    items: list[VcpMonitorItem] = []
    for code, ent in pool_entries.items():
        bundle = candidates.get(code)
        if bundle is None or bundle.base_quote.is_etf_etn_spac:
            continue
        evaluated = _evaluate_single_vcp_candidate(ent, bundle, trading_date, slot)
        if evaluated is not None:
            items.append(evaluated)

    items.sort(
        key=lambda x: (
            STAGE_ORDER[x.stage],
            FIT_ORDER[x.fit_grade],
            x.vcp_score,
            x.peak_trading_value_100m,
        ),
        reverse=True,
    )

    act_cnt = sum(1 for x in items if x.stage == "ACTIONABLE")
    rev_cnt = sum(1 for x in items if x.stage == "REVALIDATION")
    frm_cnt = sum(1 for x in items if x.stage == "FORMING")
    today_cnt = sum(1 for x in items if x.is_today_signal)

    return VcpMonitorSection(
        pool_size=len(pool_entries),
        today_inflow_count=today_cnt,
        actionable_count=act_cnt,
        revalidation_count=rev_cnt,
        forming_count=frm_cnt,
        items=items,
    )
