from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from src.analyzers.sectors import SectorAnalysisResult
from src.analyzers.universe import CandidateStockBundle, UniverseFunnelOutput
from src.analyzers.vcp_monitor import (
    POOL_FILENAME,
    analyze_vcp_monitor,
    backfill_quiet_pool_candidates,
    compute_minervini_contractions,
    round_krx_tick,
    update_and_persist_notable_pool,
)
from src.schemas import (
    ConfluenceItem,
    RankedStockItem,
    SectorLeaderStock,
    SectorMomentumItem,
    SmartMoneySection,
    SmartMoneyStockItem,
    VcpPoolEntry,
)


def _make_quote(
    code: str,
    name: str,
    price: float,
    *,
    market: str = "KOSPI",
    tv_100m: float = 250.0,
    vs_pct: float = 180.0,
    is_etf: bool = False,
    sector: str = "반도체",
) -> RankedStockItem:
    return RankedStockItem(
        code=code,
        name=name,
        market="KOSDAQ" if market == "KOSDAQ" else "KOSPI",
        security_type="ETF" if is_etf else "STOCK",
        is_etf_etn_spac=is_etf,
        price=price,
        change=price * 0.02,
        change_pct=2.0,
        open_price=price * 0.99,
        high_price=price * 1.01,
        low_price=price * 0.985,
        volume=100_000,
        prev_volume=50_000,
        volume_surge_pct=vs_pct,
        trading_value_100m=tv_100m,
        sector_name=sector,
        themes=[sector],
    )


def _make_dates(count: int, end_date: str = "2026-12-24") -> list[str]:
    end = dt.date.fromisoformat(end_date)
    dates: list[str] = []
    cur = end
    while len(dates) < count:
        if cur.weekday() < 5:
            dates.append(cur.isoformat())
        cur -= dt.timedelta(days=1)
    dates.reverse()
    return dates


def _make_stage2_vcp_df(end_date: str = "2026-12-24") -> pd.DataFrame:
    """210-bar Stage 2 uptrend with 20D->10D->5D contractions, higher lows, and VDU."""
    n = 210
    dates = _make_dates(n, end_date)
    closes = np.linspace(40_000, 74_000, n)
    highs = closes * 1.015
    lows = closes * 0.985
    vols = np.full(n, 500_000.0)

    # Last 20 bars: base forming with contracting swings and higher lows
    # Bars -20..-11 (first 10 days of base): range ~11% around 74,000
    base_hi = 76_000.0
    for i in range(n - 20, n - 10):
        closes[i] = 72_000.0 + (i - (n - 20)) * 200.0
        highs[i] = base_hi if i == n - 19 else closes[i] + 1_200.0
        lows[i] = 68_000.0 if i == n - 16 else closes[i] - 1_500.0
        vols[i] = 620_000.0

    # Bars -10..-6: tighter range ~5.5%, higher low 71,500
    for i in range(n - 10, n - 5):
        closes[i] = 73_800.0 + (i - (n - 10)) * 180.0
        highs[i] = 75_600.0
        lows[i] = 71_500.0 if i == n - 9 else 72_500.0
        vols[i] = 420_000.0

    # Bars -5..-1: very tight range ~2.2%, higher low 74,000, VDU dry-up
    for i in range(n - 5, n):
        closes[i] = 74_800.0 + (i - (n - 5)) * 220.0
        highs[i] = 75_800.0
        lows[i] = 74_100.0
        vols[i] = 220_000.0  # well below 30D mean (~450k -> VDU ~0.48)

    opens = closes * 0.997
    return pd.DataFrame(
        {
            "date": dates,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols.astype(int),
        }
    )


def _make_tight_flag_df(end_date: str = "2026-12-24") -> pd.DataFrame:
    """80-bar series with sharp 10D impulse (+18%) followed by 3-day tight dry-up pause."""
    n = 80
    dates = _make_dates(n, end_date)
    closes = np.full(n, 20_000.0)
    highs = np.full(n, 20_300.0)
    lows = np.full(n, 19_700.0)
    vols = np.full(n, 300_000.0)

    # Impulse over bars -13..-4 (10 days before 3-day pause): 20,000 -> 24,200 (+21%)
    imp_prices = np.linspace(20_000.0, 24_200.0, 10)
    for idx, i in enumerate(range(n - 13, n - 3)):
        closes[i] = imp_prices[idx]
        highs[i] = imp_prices[idx] * 1.015
        lows[i] = imp_prices[idx] * 0.985
        vols[i] = 900_000.0

    # 3-day tight pause: bars -3..-1
    for i in range(n - 3, n):
        closes[i] = 24_000.0 + (i - (n - 3)) * 100.0
        highs[i] = 24_450.0
        lows[i] = 23_750.0  # ~2.9% pause range
        vols[i] = 240_000.0  # sharp volume dry-up vs impulse 900k

    return pd.DataFrame(
        {
            "date": dates,
            "open": closes * 0.998,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols.astype(int),
        }
    )


def _make_ma_convergence_df(end_date: str = "2026-12-24") -> pd.DataFrame:
    """120-bar bottom escape with 5/10/20 MA convergence, higher lows, and VDU."""
    n = 120
    dates = _make_dates(n, end_date)
    # Decline from 50,000 to 30,000 over first 90 bars, then flat/rising bottom base around 30,500
    closes = np.concatenate(
        [
            np.linspace(50_000.0, 30_000.0, 90),
            np.linspace(29_600.0, 31_400.0, 30),
        ]
    )
    highs = closes * 1.012
    lows = closes * 0.988
    vols = np.full(n, 400_000.0)

    # Slight deeper low in -20..-6, higher low in -5..-1, VDU
    lows[n - 15] = 28_600.0
    highs[n - 12 : n] = 31_600.0
    for i in range(n - 5, n):
        closes[i] = 31_100.0 + (i - (n - 5)) * 100.0
        lows[i] = 30_700.0
        vols[i] = 180_000.0

    return pd.DataFrame(
        {
            "date": dates,
            "open": closes * 0.998,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols.astype(int),
        }
    )


def _make_broken_trend_df(end_date: str = "2026-12-24") -> pd.DataFrame:
    """Downtrend broken well below 50DMA and 20DMA -> INVALIDATED."""
    n = 80
    dates = _make_dates(n, end_date)
    closes = np.concatenate([np.full(65, 50_000.0), np.linspace(49_000.0, 39_000.0, 15)])
    return pd.DataFrame(
        {
            "date": dates,
            "open": closes * 1.005,
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.full(n, 400_000, dtype=int),
        }
    )


class _DummyProvider:
    def __init__(self, frames: dict[str, pd.DataFrame]) -> None:
        self._frames = frames

    def fetch_daily_ohlcv(self, code: str, count: int = 250) -> pd.DataFrame:
        return self._frames.get(code, pd.DataFrame())


def test_round_krx_tick_all_price_bands() -> None:
    assert round_krx_tick(1_543.4) == 1_543.0
    assert round_krx_tick(3_453.0) == 3_455.0
    assert round_krx_tick(12_346.0) == 12_350.0
    assert round_krx_tick(34_530.0) == 34_550.0
    assert round_krx_tick(75_460.0) == 75_500.0
    assert round_krx_tick(245_300.0) == 245_500.0
    assert round_krx_tick(612_600.0) == 613_000.0
    assert round_krx_tick(0.0) == 0.0


def test_rolling_pool_persistence_and_quiet_vdu_backfill(tmp_path: Path) -> None:
    # Day T0: 000660 surges in trading value & leading sector; ETF is ignored
    q_hynix = _make_quote("000660", "SK하이닉스", 75_680.0, tv_100m=9500.0, vs_pct=310.0)
    q_etf = _make_quote("069500", "KODEX 200", 35_000.0, tv_100m=12000.0, is_etf=True)
    q_tiny = _make_quote("999999", "초소형주", 2_000.0, tv_100m=10.0, vs_pct=500.0)

    funnel_t0 = UniverseFunnelOutput(
        trading_value_top_all=[q_hynix, q_etf],
        volume_surge_top_all=[q_hynix, q_tiny],
        candidates={},
    )
    sector_t0 = SectorAnalysisResult(
        leading_sectors=[
            SectorMomentumItem(
                group_type="INDUSTRY",
                group_id="278",
                name="반도체",
                avg_change_pct=3.5,
                rising_count=18,
                steady_count=2,
                falling_count=4,
                total_count=24,
                breadth_ratio=0.75,
                total_trading_value_100m=15000.0,
                money_flow_score=88.5,
                leaders=[
                    SectorLeaderStock(
                        code="000660",
                        name="SK하이닉스",
                        market="KOSPI",
                        price=75_680.0,
                        change_pct=3.8,
                        trading_value_100m=9500.0,
                    )
                ],
            )
        ],
    )
    smart_t0 = SmartMoneySection(
        items=[
            SmartMoneyStockItem(
                code="005930",
                name="삼성전자",
                market="KOSPI",
                sector_name="반도체",
                price=54_000.0,
                change_pct=1.2,
                market_cap_100m=3200000.0,
                trading_value_100m=8000.0,
                badges=["DUAL_BUY"],
            )
        ]
    )
    confluence_t0 = [
        ConfluenceItem(
            code="042700",
            name="한미반도체",
            market="KOSDAQ",
            sector_name="반도체",
            price=24_200.0,
            change_pct=4.5,
            trading_value_100m=3200.0,
            pillar_count=3,
            matched_pillars=["MONEY_FLOW", "SMART_MONEY", "PATTERN"],
            confluence_score=84.0,
        )
    ]

    pool_t0 = update_and_persist_notable_pool(
        tmp_path,
        "2026-12-22",
        funnel_t0,
        sector_t0,
        smart_t0,
        confluence_t0,
    )
    assert (tmp_path / POOL_FILENAME).is_file()
    assert set(pool_t0.keys()) == {"000660", "005930", "042700"}
    assert "069500" not in pool_t0  # ETF excluded
    assert "999999" not in pool_t0  # < 25억 excluded
    assert set(pool_t0["000660"].source_kinds) == {
        "LEADING_SECTOR",
        "TRADING_VALUE",
        "VOLUME_SURGE",
    }

    # Day T1 (2 days later): 000660 goes quiet and drops out of all daily rankings
    funnel_t1 = UniverseFunnelOutput(
        trading_value_top_all=[],
        volume_surge_top_all=[],
        candidates={},
    )
    pool_t1 = update_and_persist_notable_pool(
        tmp_path,
        "2026-12-24",
        funnel_t1,
        SectorAnalysisResult(leading_sectors=[]),
        SmartMoneySection(items=[]),
        [],
    )
    assert "000660" in pool_t1  # Persisted across quiet days!

    # Backfill daily OHLCV for quiet pooled stocks
    dummy_provider = _DummyProvider(
        {
            "000660": _make_stage2_vcp_df("2026-12-24"),
            "042700": _make_tight_flag_df("2026-12-24"),
        }
    )
    backfill_quiet_pool_candidates(pool_t1, funnel_t1, dummy_provider)
    assert "000660" in funnel_t1.candidates
    assert "042700" in funnel_t1.candidates


def test_analyze_vcp_monitor_three_tracks_and_invalidation() -> None:
    trading_date = "2026-12-24"
    df_t1 = _make_stage2_vcp_df(trading_date)
    df_t2 = _make_ma_convergence_df(trading_date)
    df_t3 = _make_tight_flag_df(trading_date)
    df_bad = _make_broken_trend_df(trading_date)

    pool_entries = {
        "000660": VcpPoolEntry(
            code="000660",
            name="스테이지2주도주",
            market="KOSPI",
            sector_name="반도체",
            first_detected_date="2026-12-10",
            last_signal_date="2026-12-20",
            signal_days_count=3,
            source_kinds=["LEADING_SECTOR", "TRADING_VALUE"],
            source_badges=["주도섹터:반도체", "거래대금TOP"],
            peak_trading_value_100m=5000.0,
        ),
        "005930": VcpPoolEntry(
            code="005930",
            name="바닥수렴턴어라운드",
            market="KOSPI",
            sector_name="전자",
            first_detected_date="2026-12-15",
            last_signal_date="2026-12-22",
            signal_days_count=2,
            source_kinds=["SMART_MONEY"],
            source_badges=["외인·기관양매수"],
            peak_trading_value_100m=3000.0,
        ),
        "042700": VcpPoolEntry(
            code="042700",
            name="거래량급증플래그",
            market="KOSDAQ",
            sector_name="로봇",
            first_detected_date="2026-12-21",
            last_signal_date="2026-12-24",
            signal_days_count=2,
            source_kinds=["VOLUME_SURGE"],
            source_badges=["거래량급증(420%)"],
            peak_trading_value_100m=2100.0,
            peak_volume_surge_pct=420.0,
        ),
        "123456": VcpPoolEntry(
            code="123456",
            name="추세이탈종목",
            market="KOSDAQ",
            sector_name="바이오",
            first_detected_date="2026-12-18",
            last_signal_date="2026-12-18",
            signal_days_count=1,
            source_kinds=["VOLUME_SURGE"],
            source_badges=["거래량급증(260%)"],
            peak_trading_value_100m=800.0,
        ),
    }

    candidates = {
        "000660": CandidateStockBundle(
            code="000660",
            name="스테이지2주도주",
            market="KOSPI",
            base_quote=_make_quote("000660", "스테이지2주도주", float(df_t1["close"].iloc[-1])),
            ohlcv_df=df_t1,
        ),
        "005930": CandidateStockBundle(
            code="005930",
            name="바닥수렴턴어라운드",
            market="KOSPI",
            base_quote=_make_quote("005930", "바닥수렴턴어라운드", float(df_t2["close"].iloc[-1])),
            ohlcv_df=df_t2,
        ),
        "042700": CandidateStockBundle(
            code="042700",
            name="거래량급증플래그",
            market="KOSDAQ",
            base_quote=_make_quote("042700", "거래량급증플래그", float(df_t3["close"].iloc[-1]), market="KOSDAQ"),
            ohlcv_df=df_t3,
        ),
        "123456": CandidateStockBundle(
            code="123456",
            name="추세이탈종목",
            market="KOSDAQ",
            base_quote=_make_quote("123456", "추세이탈종목", float(df_bad["close"].iloc[-1]), market="KOSDAQ"),
            ohlcv_df=df_bad,
        ),
    }

    section = analyze_vcp_monitor(
        pool_entries,
        candidates,
        trading_date=trading_date,
        slot="1600",
    )
    by_code = {item.code: item for item in section.items}
    assert set(by_code.keys()) == {"000660", "005930", "042700", "123456"}

    # Track 1 Stage 2 Actionable
    t1 = by_code["000660"]
    assert t1.track == "TRACK_1_STAGE2"
    assert t1.stage == "ACTIONABLE"
    assert t1.fit_grade == "강함"
    assert t1.risk_pct_worst <= 8.0
    assert t1.pivot_price % 100 == 0  # 50k~200k band tick=100
    assert t1.target_3r > t1.target_2r > t1.worst_entry > t1.signal_entry >= t1.pivot_price > t1.stop_price

    # Track 2 Bottom Escape / MA Convergence
    t2 = by_code["005930"]
    assert t2.track == "TRACK_2_MA_CONVERGENCE"
    assert t2.stage in {"ACTIONABLE", "REVALIDATION"}
    assert t2.ma_spread_pct is not None and t2.ma_spread_pct <= 5.0

    # Track 3 Tight Flag after Impulse
    t3 = by_code["042700"]
    assert t3.track == "TRACK_3_TIGHT_FLAG"
    assert t3.stage == "ACTIONABLE"
    assert t3.impulse_gain_10d_pct is not None and t3.impulse_gain_10d_pct >= 10.0
    assert t3.pause_range_3d_pct is not None and t3.pause_range_3d_pct <= 4.5

    # Broken trend -> INVALIDATED
    bad = by_code["123456"]
    assert bad.stage == "INVALIDATED"
    assert "TREND_BROKEN" in bad.reason_codes

    # Summary counters
    assert section.pool_size == 4
    assert section.today_inflow_count == 1
    assert section.actionable_count >= 2


def test_compute_minervini_contractions_4t() -> None:
    """Synthetic 4-wave progressive VCP (-24% -> -14% -> -7% -> -3%) yields 4T."""
    # Construct 4 alternating high/low waves with progressively tighter pullbacks
    # Wave 1: 100 -> 76 (-24%), Wave 2: 98 -> 84.3 (-14%), Wave 3: 99 -> 92.1 (-7%), Wave 4: 100 -> 97 (-3%)
    pts = [
        # Uptrend into peak 100
        80, 84, 88, 92, 96, 100,
        # Wave 1 trough 76 -> rebound to 98
        94, 88, 82, 76, 80, 86, 92, 98,
        # Wave 2 trough 84.3 -> rebound to 99
        95, 90, 86, 84.3, 88, 93, 96, 99,
        # Wave 3 trough 92.1 -> rebound to 100
        97, 94.5, 92.1, 94.5, 97, 99, 100,
        # Wave 4 tight trough 97 -> pivot edge 99.5
        99, 97, 98.2, 99.5,
    ]
    highs = np.array(pts, dtype=float)
    lows = np.array(pts, dtype=float)
    cnt, depths = compute_minervini_contractions(highs, lows)
    assert cnt == 4
    assert len(depths) == 4
    assert depths[0] > depths[1] > depths[2] > depths[3]

