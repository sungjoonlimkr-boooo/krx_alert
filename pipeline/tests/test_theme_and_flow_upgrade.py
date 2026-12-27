"""Unit tests for Phase 1~4 theme classification, driver_tag extraction, custom overrides, and intraday flow/RVOL."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analyzers.flow_metrics import compute_ticker_flow_metrics
from src.analyzers.theme_classifier import (
    classify_ticker_theme,
    compute_theme_flows,
    load_custom_theme_config,
)
from src.providers.base import RawSectorGroup
from src.schemas import (
    MarketBreadth,
    MarketInvestorFlow,
    MarketPulse,
    MarketSnapshot,
    MoneyFlowSection,
    NarrativeSection,
    NewsHeadline,
    PatternSection,
    RankedStockItem,
    SmartMoneySection,
    SnapshotMeta,
    IndexPulse,
)


def _sample_theme_dict() -> dict:
    return {
        "tickers": {
            "111111": {
                "name": "반도체에이스",
                "official_sector": "반도체와반도체장비",
                "themes": ["고배당", "아이폰", "휴대폰부품", "HBM(고대역폭메모리)"],
            },
            "222222": {
                "name": "미래창투",
                "official_sector": "창업투자",
                "themes": ["창투사"],
            },
            "333333": {
                "name": "한국홀딩스",
                "official_sector": "지주사",
                "themes": ["지주사", "배당"],
            },
        },
        "themes": {
            "고배당": {"code": "10", "tickers": ["111111", "333333"]},
            "아이폰": {"code": "11", "tickers": [f"{i:06d}" for i in range(95)] + ["111111"]},
            "휴대폰부품": {"code": "12", "tickers": ["111111"]},
            "HBM(고대역폭메모리)": {"code": "13", "tickers": ["111111"]},
            "창투사": {"code": "14", "tickers": ["222222"]},
            "지주사": {"code": "15", "tickers": ["333333"]},
        },
    }


def test_multi_theme_stock_picks_hottest_non_noise_theme() -> None:
    cfg = load_custom_theme_config()
    t_dict = _sample_theme_dict()

    live_groups = [
        RawSectorGroup("THEME", "10", "동전주", 3.2, 18, 2, 5, 25),
        RawSectorGroup("THEME", "11", "아이폰", 4.5, 70, 5, 20, 96),  # >80 stocks + noise list => penalized 0.2x
        RawSectorGroup("THEME", "12", "휴대폰부품", -1.4, 4, 2, 18, 24),
        RawSectorGroup("THEME", "13", "HBM(고대역폭메모리)", 6.8, 19, 1, 2, 22),
        RawSectorGroup("THEME", "14", "지주사", 2.9, 95, 10, 22, 127),  # >80 stocks but exempt governance theme
    ]
    quotes = {
        "111111": RankedStockItem(
            code="111111",
            name="반도체에이스",
            market="KOSPI",
            price=85000,
            change=5200,
            change_pct=6.5,
            trading_value_100m=2400.0,
        )
    }

    top_flows, score_map = compute_theme_flows(
        live_groups, t_dict, quotes, custom_cfg=cfg
    )
    # Noise themes ('동전주', '아이폰') must be penalized below HBM and excluded from top_flows
    # While '지주사' is exempt from the >80 stock broad penalty (commercial-act / value-up theme)
    assert top_flows[0].theme_name == "HBM(고대역폭메모리)"
    assert score_map["아이폰"].is_noise is True
    assert score_map["동전주"].is_noise is True
    assert score_map["지주사"].is_noise is False
    assert score_map["HBM(고대역폭메모리)"].theme_heat_score > score_map["아이폰"].theme_heat_score * 2

    res = classify_ticker_theme(
        "111111",
        change_pct=6.5,
        rvol_20d=2.4,
        theme_dict=t_dict,
        theme_score_map=score_map,
        custom_cfg=cfg,
    )
    assert res.primary_theme == "HBM(고대역폭메모리)"
    assert res.theme_source == "active_theme"
    assert res.official_sector == "반도체와반도체장비"
    assert any(b.theme_name == "HBM(고대역폭메모리)" and b.is_selected for b in res.belonging_themes)


def test_ambiguous_sector_extracts_driver_tag_from_headlines() -> None:
    cfg = load_custom_theme_config()
    t_dict = _sample_theme_dict()

    headlines = [
        NewsHeadline(
            article_id="n1",
            title="[특징주] 미래창투, 스페이스X 기업가치 급등·위성 발사 호재에 초기 지분 부각",
            press="연합뉴스",
            published_at="2026-12-24 11:20",
            url="https://n.news.naver.com/mnews/article/001/0001",
            code="222222",
            stock_name="미래창투",
        )
    ]

    res = classify_ticker_theme(
        "222222",
        change_pct=14.8,
        rvol_20d=3.5,
        news=headlines,
        theme_dict=t_dict,
        theme_score_map={},
        custom_cfg=cfg,
    )
    assert res.official_sector == "창업투자"
    assert res.driver_tag == "우주항공 · 스페이스X 지분"
    assert res.primary_theme == "우주항공 · 스페이스X 지분"
    assert res.theme_source == "narrative_override"
    assert res.driver_evidence is not None and "스페이스X" in res.driver_evidence

    # Holding company ('지주사') surging on share cancellation news
    holding_news = [
        NewsHeadline(
            article_id="n2",
            title="한국홀딩스, 2000억 규모 자사주 소각 및 상법 개정 수혜 기대감에 강세",
            press="한국경제",
            published_at="2026-12-24 13:10",
            url="https://n.news.naver.com/mnews/article/015/0002",
            code="333333",
            stock_name="한국홀딩스",
        )
    ]
    res_holding = classify_ticker_theme(
        "333333",
        change_pct=7.2,
        rvol_20d=2.2,
        news=holding_news,
        theme_dict=t_dict,
        theme_score_map={},
        custom_cfg=cfg,
    )
    assert res_holding.driver_tag == "상법개정 · 주주환원(밸류업)"
    assert res_holding.theme_source == "narrative_override"


def test_custom_ticker_override_takes_highest_priority(tmp_path: Path) -> None:
    custom_file = tmp_path / "custom_themes.json"
    custom_file.write_text(
        json.dumps(
            {
                "ticker_overrides": {"222222": "수동지정 AI벤처 핵심주"},
                "ambiguous_sectors": ["창업투자"],
                "driver_keywords": {"스페이스X": "우주항공 · 스페이스X 지분"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cfg = load_custom_theme_config(custom_file)
    t_dict = _sample_theme_dict()

    headlines = [
        NewsHeadline(
            article_id="n1",
            title="[특징주] 미래창투, 스페이스X 지분 가치 부각",
            press="머니투데이",
            published_at="2026-12-24 10:15",
            url="https://example.com",
        )
    ]

    res = classify_ticker_theme(
        "222222",
        change_pct=18.0,
        rvol_20d=4.0,
        news=headlines,
        theme_dict=t_dict,
        theme_score_map={},
        custom_cfg=cfg,
    )
    assert res.primary_theme == "수동지정 AI벤처 핵심주"
    assert res.theme_source == "custom_override"
    assert res.driver_tag is None


def test_intraday_4slot_acceleration_rvol_and_backward_compat() -> None:
    prior_lookup = {
        "1000": ({"111111": 100.0}, {"111111": 100_000}, {"111111": 2.1}),
        "1200": ({"111111": 220.0}, {"111111": 210_000}, {"111111": 3.4}),
    }
    ohlcv_df = pd.DataFrame(
        {
            "date": [f"2026-12-{d:02d}" for d in range(1, 25)],
            "open": np.full(24, 50_000.0),
            "high": np.full(24, 52_000.0),
            "low": np.full(24, 49_000.0),
            "close": np.r_[np.full(23, 50_000.0), [54_000.0]],
            "volume": np.r_[np.full(23, 200_000, dtype=int), [480_000]],
        }
    )

    fm = compute_ticker_flow_metrics(
        "111111",
        current_slot="1400",
        current_value_100m=490.0,
        current_volume=480_000,
        current_change_pct=8.0,
        ohlcv_df=ohlcv_df,
        trading_date="2026-12-24",
        prior_slot_maps=prior_lookup,
    )

    assert fm.value_slots == [100.0, 220.0, 490.0, None]
    assert fm.value_deltas == [100.0, 120.0, 270.0, None]
    assert fm.volume_deltas == [100_000, 110_000, 270_000, None]
    assert fm.slot_change_pcts == [2.1, 3.4, 8.0, None]
    assert fm.value_accel_ratio == pytest.approx(2.25)  # 270 / 120 = 2.25x (>= 1.5 acceleration)
    assert fm.rvol_20d == pytest.approx(2.4)  # 480k / 200k = 2.4x
    assert fm.rvol_projected is not None and fm.rvol_projected > fm.rvol_20d
    assert len(fm.daily_vol_history) == 20

    # Legacy v1.0 snapshot JSON without theme_flows / value_deltas / primary_theme must parse cleanly
    dummy_idx = IndexPulse(
        code="KOSPI",
        name="코스피",
        price=5200.0,
        change=10.0,
        change_pct=0.2,
        breadth=MarketBreadth(),
        investor_flow=MarketInvestorFlow(bizdate="2026-12-24"),
    )
    legacy_dict = {
        "meta": {
            "schema_version": "1.0.0",
            "date": "2026-12-24",
            "slot": "1000",
            "slot_label": "10:00",
            "is_market_close": False,
            "market_status": "OPEN",
            "generated_at": "2026-12-24T10:00:00+09:00",
            "warnings": [],
        },
        "market_pulse": {
            "kospi": dummy_idx.model_dump(),
            "kosdaq": dummy_idx.model_copy(update={"code": "KOSDAQ"}).model_dump(),
            "usd_krw": None,
        },
        "confluence_radar": [],
        "money_flow": {"trading_value_top": [], "volume_surge_top": [], "leading_sectors": []},
        "smart_money": {"is_provisional": True, "items": []},
        "patterns": {
            "scan_mode": "INTRADAY_BREAKOUT",
            "vcp_candidates": [],
            "breakout_candidates": [],
            "base_candidates": [],
        },
        "narrative": {"disclosures": [], "narratives": []},
        "stock_details": {},
    }
    parsed = MarketSnapshot.model_validate_json(json.dumps(legacy_dict))
    assert parsed.theme_flows == []
    assert parsed.meta.slot == "1000"
