"""Phase 2 unit tests covering VCP/Breakout/Base, Smart Money badges, Disclosures, Delta, and Holiday skip."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from src.analyzers.confluence import build_confluence_radar
from src.analyzers.delta import compute_ranked_deltas
from src.analyzers.narrative import classify_disclosure_title, NarrativeScanOutput
from src.analyzers.patterns import analyze_patterns
from src.analyzers.sectors import SectorAnalysisResult
from src.analyzers.smart_money import analyze_smart_money
from src.analyzers.universe import CandidateStockBundle
from src.builder import build_snapshot
from src.config import PipelineConfig
from src.schemas import (
    InvestorFlowPoint,
    NarrativeSection,
    RankedStockItem,
)


def _make_dates(n: int, end_date: str = "2026-12-24") -> list[str]:
    base = dt.date.fromisoformat(end_date)
    return [(base - dt.timedelta(days=n - 1 - i)).isoformat() for i in range(n)]


def _make_bundle(
    code: str,
    name: str,
    df: pd.DataFrame,
    *,
    trading_val_100m: float = 450.0,
    mcap_100m: float = 8000.0,
    investor_20d: list[InvestorFlowPoint] | None = None,
    in_tv_top: bool = True,
    in_sector: bool = True,
) -> CandidateStockBundle:
    last = df.iloc[-1]
    prev = df.iloc[-2]
    change = float(last["close"]) - float(prev["close"])
    change_pct = round((change / float(prev["close"])) * 100.0, 2)
    quote = RankedStockItem(
        code=code,
        name=name,
        market="KOSPI",
        price=float(last["close"]),
        change=round(change, 2),
        change_pct=change_pct,
        open_price=float(last["open"]),
        high_price=float(last["high"]),
        low_price=float(last["low"]),
        volume=int(last["volume"]),
        prev_volume=int(prev["volume"]),
        volume_surge_pct=round((float(last["volume"]) / max(1.0, float(prev["volume"]))) * 100.0, 1),
        trading_value_100m=trading_val_100m,
        market_cap_100m=mcap_100m,
        sector_name="반도체",
    )
    return CandidateStockBundle(
        code=code,
        name=name,
        market="KOSPI",
        base_quote=quote,
        in_trading_value_top=in_tv_top,
        in_leading_sector=in_sector,
        ohlcv_df=df,
        investor_trend_20d=investor_20d or [],
    )


def test_vcp_breakout_and_base_pattern_detection() -> None:
    dates = _make_dates(240)

    # 1. Synthetic VCP stock: steady uptrend (50 > 150 > 200) + R1 > R2 > R3 contraction + volume dry-up
    vcp_closes = np.linspace(50_000, 96_000, 240)
    vcp_highs = vcp_closes.copy()
    vcp_lows = vcp_closes.copy()
    vcp_vols = np.full(240, 1_000_000, dtype=int)

    # R1 (-45:-30): +-7%, R2 (-30:-15): +-4%, R3 (-15:): +-1.6% with volume drying to 450k
    vcp_closes[-45:] = 96_000
    vcp_highs[-45:-30] = 96_000 * 1.07
    vcp_lows[-45:-30] = 96_000 * 0.93
    vcp_highs[-30:-15] = 96_000 * 1.04
    vcp_lows[-30:-15] = 96_000 * 0.96
    vcp_highs[-15:] = 96_000 * 1.016
    vcp_lows[-15:] = 96_000 * 0.984
    vcp_closes[-1] = 97_200
    vcp_highs[-1] = 97_500
    vcp_lows[-1] = 96_200
    vcp_vols[-10:] = 450_000

    vcp_df = pd.DataFrame(
        {
            "date": dates,
            "open": vcp_closes * 0.998,
            "high": vcp_highs,
            "low": vcp_lows,
            "close": vcp_closes,
            "volume": vcp_vols,
        }
    )

    # 2. Synthetic Breakout stock: flat box 40,000 -> breaks 60d/250d high to 44,500 on 320% volume & close_pos 0.92
    bo_closes = np.full(240, 40_000.0)
    bo_highs = np.full(240, 41_000.0)
    bo_lows = np.full(240, 39_000.0)
    bo_vols = np.full(240, 500_000, dtype=int)
    bo_closes[-1] = 44_600.0
    bo_highs[-1] = 45_000.0
    bo_lows[-1] = 40_500.0
    bo_vols[-1] = 1_800_000

    bo_df = pd.DataFrame(
        {
            "date": dates,
            "open": bo_closes * 0.99,
            "high": bo_highs,
            "low": bo_lows,
            "close": bo_closes,
            "volume": bo_vols,
        }
    )

    # 3. Synthetic Stage-1 Base stock: 100k -> drops -45% to 55k -> rising higher lows 55k -> 58k + 250% accum spike
    base_closes = np.concatenate(
        [
            np.linspace(100_000, 60_000, 180),
            np.linspace(57_000, 60_500, 60),
        ]
    )
    base_opens = base_closes * 0.995
    base_highs = base_closes * 1.02
    base_lows = base_closes * 0.98
    base_lows[-60:-25] = 55_000.0
    base_lows[-25:] = 57_500.0
    base_vols = np.full(240, 300_000, dtype=int)
    # Bullish accumulation candle 5 days ago
    base_opens[-5] = 58_000.0
    base_closes[-5] = 61_200.0
    base_highs[-5] = 61_500.0
    base_vols[-5] = 950_000

    base_df = pd.DataFrame(
        {
            "date": dates,
            "open": base_opens,
            "high": base_highs,
            "low": base_lows,
            "close": base_closes,
            "volume": base_vols,
        }
    )

    candidates = {
        "100001": _make_bundle("100001", "VCP테스트", vcp_df),
        "100002": _make_bundle("100002", "돌파테스트", bo_df),
        "100003": _make_bundle("100003", "바닥테스트", base_df),
    }

    # Intraday mode: only Breakout runs
    intraday_res = analyze_patterns(
        candidates, trading_date="2026-12-24", slot="1200", is_market_close=False
    )
    assert intraday_res.section.scan_mode == "INTRADAY_BREAKOUT"
    assert any(x.code == "100002" for x in intraday_res.section.breakout_candidates)
    assert intraday_res.section.vcp_candidates == []
    assert intraday_res.section.base_candidates == []

    # EOD mode: VCP, Breakout, and Base all run
    eod_res = analyze_patterns(
        candidates, trading_date="2026-12-24", slot="1600", is_market_close=True
    )
    assert eod_res.section.scan_mode == "FULL_EOD"
    assert any(x.code == "100001" for x in eod_res.section.vcp_candidates)
    assert any(x.code == "100002" for x in eod_res.section.breakout_candidates)
    assert any(x.code == "100003" for x in eod_res.section.base_candidates)


def test_smart_money_four_badges_and_confluence() -> None:
    dates_20 = _make_dates(20)
    # Prior 5 days negative foreign flow -> today strong positive (FLOW_REVERSAL + DUAL_BUY),
    # while institution bought 4 consecutive days (ACCUM_STREAK) + high mcap intensity (MCAP_INTENSITY)
    history: list[InvestorFlowPoint] = []
    for idx, d in enumerate(dates_20):
        if idx == 19:
            f_q, i_q = 220_000, 180_000
        elif idx >= 15:
            f_q, i_q = -80_000, 70_000
        else:
            f_q, i_q = -10_000, 5_000
        history.append(
            InvestorFlowPoint(
                date=d,
                close=50_000.0,
                foreign_net_qty=f_q,
                inst_net_qty=i_q,
            )
        )

    dates_60 = _make_dates(65)
    df = pd.DataFrame(
        {
            "date": dates_60,
            "open": np.full(65, 48_000.0),
            "high": np.r_[np.full(64, 49_500.0), [52_500.0]],
            "low": np.full(65, 47_500.0),
            "close": np.r_[np.full(64, 49_000.0), [52_200.0]],
            "volume": np.r_[np.full(64, 200_000, dtype=int), [750_000]],
        }
    )
    bundle = _make_bundle(
        "200001",
        "스마트머니반도체",
        df,
        trading_val_100m=500.0,
        mcap_100m=3000.0,  # (220k+180k)*52.2k = ~208.8억 / 3000억 = ~6.96% intensity!
        investor_20d=history,
    )
    candidates = {"200001": bundle}

    sm_sec = analyze_smart_money(candidates, trading_date="2026-12-24", is_market_close=True)
    assert len(sm_sec.items) == 1
    badges = set(sm_sec.items[0].badges)
    assert {"DUAL_BUY", "ACCUM_STREAK", "MCAP_INTENSITY", "FLOW_REVERSAL"}.issubset(badges)

    pat_out = analyze_patterns(candidates, trading_date="2026-12-24", slot="1600", is_market_close=True)
    nar_out = NarrativeScanOutput(
        section=NarrativeSection(),
        bullish_tags_by_code={"200001": ["단일판매·공급계약"]},
    )
    radar = build_confluence_radar(
        candidates,
        SectorAnalysisResult(leading_sector_stock_codes={"200001"}),
        sm_sec,
        pat_out,
        nar_out,
    )
    assert len(radar) == 1
    assert radar[0].pillar_count == 5
    assert radar[0].confluence_score >= 85.0


def test_disclosure_keyword_classifier() -> None:
    s1, t1 = classify_disclosure_title("단일판매ㆍ공급계약체결 (반도체 장비)")
    assert s1 == "BULLISH"
    assert "단일판매·공급계약" in t1

    s2, t2 = classify_disclosure_title("자기주식소각결정")
    assert s2 == "BULLISH"
    assert "자사주 매입/소각" in t2

    s3, t3 = classify_disclosure_title("무기명식 이권부 무보증 사모 전환사채발행결정")
    assert s3 == "CAUTION"
    assert "전환사채(CB)/BW" in t3

    s4, t4 = classify_disclosure_title("감사보고서제출")
    assert s4 == "NEUTRAL"
    assert t4 == []


def test_intraday_slot_delta_and_streak() -> None:
    def _mk(code: str) -> RankedStockItem:
        return RankedStockItem(
            code=code,
            name=f"종목{code}",
            market="KOSPI",
            price=10_000,
            change=100,
            change_pct=1.0,
            trading_value_100m=100.0,
        )

    slot_1000 = [_mk("A"), _mk("B"), _mk("C")]
    slot_1200 = [_mk("B"), _mk("A"), _mk("D")]
    slot_1400 = [_mk("D"), _mk("A"), _mk("E")]

    annotated = compute_ranked_deltas(
        slot_1400,
        [slot_1000, slot_1200],
        key_fn=lambda x: x.code,
        attach_fn=lambda x, d: x.model_copy(update={"delta": d}),
    )

    # 'D': rank 3 in 1200 -> rank 1 in 1400 => rank_delta = +2 (▲2), streak = 2, is_new = False
    assert annotated[0].delta is not None
    assert annotated[0].delta.rank_delta == 2
    assert annotated[0].delta.streak_slots == 2
    assert annotated[0].delta.is_new is False

    # 'A': present in 1000, 1200, 1400 => streak = 3 ('지속 유입')
    assert annotated[1].delta is not None
    assert annotated[1].delta.streak_slots == 3

    # 'E': absent in 1200 => is_new = True ('NEW')
    assert annotated[2].delta is not None
    assert annotated[2].delta.is_new is True
    assert annotated[2].delta.streak_slots == 1


def test_holiday_guard_skips_overwrite(tmp_path: Path) -> None:
    cfg = PipelineConfig(output_dir=tmp_path)
    # 2026-12-25 is Christmas (KRX holiday)
    res = build_snapshot(
        slot="1000",
        target_date=dt.date(2026, 12, 25),
        config=cfg,
        force_holiday=False,
    )
    assert res is None
    assert not (tmp_path / "latest.json").exists()
