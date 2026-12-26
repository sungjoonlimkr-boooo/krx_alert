"""Phase 1 unit & live integration tests for KRX Pulse schemas and collectors."""

from __future__ import annotations

import datetime as dt

import pytest

from src.providers import DataProvider, KisOpenApiDataProvider, NaverDataProvider, OpenDartProvider
from src.schemas import (
    MarketBreadth,
    MarketInvestorFlow,
    MarketPulse,
    MarketSnapshot,
    MoneyFlowSection,
    NarrativeSection,
    PatternSection,
    SmartMoneySection,
    SnapshotManifest,
    SnapshotMeta,
    IndexPulse,
)
from src.utils.calendar_krx import check_static_krx_holiday, is_krx_trading_day
from src.utils.filters import classify_security, krw_to_100m, parse_float, parse_int


@pytest.fixture(scope="module")
def naver_provider() -> NaverDataProvider:
    return NaverDataProvider()


def test_security_classification_and_parsers() -> None:
    assert classify_security("252670", "KODEX 200선물인버스2X", stock_end_type="etf") == ("ETF", True)
    assert classify_security("530036", "삼성 레버리지 천연가스 선물 ETN") == ("ETN", True)
    assert classify_security("478390", "하나33호스팩") == ("SPAC", True)
    assert classify_security("005935", "삼성전자우") == ("PREF", False)
    assert classify_security("005930", "삼성전자", stock_end_type="stock") == ("STOCK", False)

    assert parse_float("+1,234.56%") == pytest.approx(1234.56)
    assert parse_int("-2,427,443") == -2427443
    assert krw_to_100m(1_093_342_000_000) == pytest.approx(10933.4)


def test_krx_holiday_calendar(naver_provider: NaverDataProvider) -> None:
    # Weekend check
    is_hol, reason = check_static_krx_holiday(dt.date(2026, 12, 26))  # Saturday
    assert is_hol is True
    assert reason is not None and "Saturday" in reason

    # Christmas & KRX Year-End closing day (Dec 31)
    assert check_static_krx_holiday(dt.date(2026, 12, 25))[0] is True
    assert check_static_krx_holiday(dt.date(2026, 12, 31))[0] is True

    # Regular weekday offline check
    assert check_static_krx_holiday(dt.date(2026, 12, 24))[0] is False

    # Live trading-day verification via Naver KOSPI daily bar
    is_open, live_reason = is_krx_trading_day(
        dt.date(2026, 12, 24),
        http_client=naver_provider.http,
        live_probe=True,
    )
    assert is_open is True
    assert "20261224" in live_reason or "Weekday" in live_reason


def test_pydantic_schema_roundtrip() -> None:
    dummy_index = IndexPulse(
        code="KOSPI",
        name="코스피",
        price=5250.7,
        change=27.3,
        change_pct=0.52,
        breadth=MarketBreadth(rising=401, steady=56, falling=449, advance_ratio=0.4426),
        investor_flow=MarketInvestorFlow(
            bizdate="2026-12-24",
            foreign_100m=-4208.0,
            institution_100m=9690.0,
            individual_100m=-5815.0,
            is_provisional=True,
        ),
    )
    snap = MarketSnapshot(
        meta=SnapshotMeta(
            date="2026-12-24",
            slot="1200",
            slot_label="12:00",
            is_market_close=False,
            market_status="OPEN",
            generated_at="2026-12-24T12:00:05+09:00",
        ),
        market_pulse=MarketPulse(
            kospi=dummy_index,
            kosdaq=dummy_index.model_copy(update={"code": "KOSDAQ", "name": "코스닥"}),
        ),
        money_flow=MoneyFlowSection(),
        smart_money=SmartMoneySection(),
        patterns=PatternSection(scan_mode="INTRADAY_BREAKOUT"),
        narrative=NarrativeSection(),
    )
    json_payload = snap.model_dump_json()
    restored = MarketSnapshot.model_validate_json(json_payload)
    assert restored.meta.slot == "1200"
    assert restored.market_pulse.kospi.investor_flow.institution_100m == 9690.0

    manifest = SnapshotManifest(
        updated_at="2026-12-24T12:00:05+09:00",
        latest_date="2026-12-24",
        latest_slot="1200",
        latest_path="2026-12-24/1200.json",
        dates=[],
    )
    assert SnapshotManifest.model_validate_json(manifest.model_dump_json()).latest_slot == "1200"


def test_live_market_pulse(naver_provider: NaverDataProvider) -> None:
    assert isinstance(naver_provider, DataProvider)
    pulse, status = naver_provider.fetch_market_pulse(is_market_close=False)

    assert pulse.kospi.price > 1000.0
    assert pulse.kosdaq.price > 200.0
    kospi_issues = (
        pulse.kospi.breadth.upper_limit
        + pulse.kospi.breadth.rising
        + pulse.kospi.breadth.steady
        + pulse.kospi.breadth.falling
        + pulse.kospi.breadth.lower_limit
    )
    assert kospi_issues > 500
    assert pulse.usd_krw is not None
    assert pulse.usd_krw.rate > 900.0
    assert status in ("OPEN", "CLOSE", "PRE_MARKET", "POST_MARKET", "UNKNOWN")


def test_live_money_flow_rankings(naver_provider: NaverDataProvider) -> None:
    kospi_val = naver_provider.fetch_money_flow_rankings("KOSPI", "TRADING_VALUE", limit=20)
    kosdaq_surge = naver_provider.fetch_money_flow_rankings("KOSDAQ", "VOLUME_SURGE", limit=20)

    assert len(kospi_val) >= 15
    assert kospi_val[0].trading_value_100m >= kospi_val[-1].trading_value_100m
    assert any(not item.is_etf_etn_spac for item in kospi_val)

    assert len(kosdaq_surge) >= 15
    assert kosdaq_surge[0].volume_surge_pct > 100.0


def test_live_sectors_and_constituents(naver_provider: NaverDataProvider) -> None:
    industries = naver_provider.fetch_sector_groups("INDUSTRY", limit=10)
    themes = naver_provider.fetch_sector_groups("THEME", limit=10)

    assert len(industries) >= 5
    assert len(themes) >= 5

    constituents = naver_provider.fetch_sector_constituents(
        "INDUSTRY", industries[0].group_id, limit=10
    )
    assert len(constituents) >= 1
    assert constituents[0].price > 0


def test_live_smart_money_and_investor_trend(naver_provider: NaverDataProvider) -> None:
    foreign_top = naver_provider.fetch_investor_top_stocks("KOSPI", "FOREIGN", limit=15)
    inst_top = naver_provider.fetch_investor_top_stocks("KOSPI", "INSTITUTION", limit=15)

    assert len(foreign_top) >= 5
    assert len(inst_top) >= 5
    assert all(item.market == "KOSPI" for item in foreign_top)

    trend_20d = naver_provider.fetch_stock_investor_trend("005930", days=20)
    assert len(trend_20d) == 20
    assert trend_20d[0].date < trend_20d[-1].date
    assert trend_20d[-1].close > 0


def test_live_daily_ohlcv_250_bars(naver_provider: NaverDataProvider) -> None:
    df = naver_provider.fetch_daily_ohlcv("005930", count=250)
    assert len(df) == 250
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume"]
    assert df["date"].is_monotonic_increasing
    assert float(df.iloc[-1]["close"]) > 0


def test_live_disclosures_news_and_overview(naver_provider: NaverDataProvider) -> None:
    disclosures = naver_provider.fetch_stock_disclosures(
        "005930", stock_name="삼성전자", market="KOSPI", limit=5
    )
    news = naver_provider.fetch_stock_news("005930", stock_name="삼성전자", limit=5)
    overview = naver_provider.fetch_stock_overview("005930")

    assert len(disclosures) >= 1
    assert disclosures[0].url.startswith("https://")
    assert len(news) >= 1
    assert news[0].url.startswith("https://")
    assert overview is not None
    assert overview.name == "삼성전자"


def test_adapter_extensibility_and_graceful_degradation() -> None:
    kis_stub = KisOpenApiDataProvider()
    assert isinstance(kis_stub, DataProvider)
    with pytest.raises(NotImplementedError):
        kis_stub.fetch_market_pulse()

    # OpenDART graceful degradation: never raises even if key is missing or endpoint errors
    dart_no_key = OpenDartProvider(api_key="")
    assert dart_no_key.is_configured is False
    assert dart_no_key.fetch_today_disclosures() == []
