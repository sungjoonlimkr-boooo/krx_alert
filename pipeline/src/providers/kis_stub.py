"""Korea Investment & Securities (KIS) Open API adapter skeleton.

Demonstrates how `DataProvider` decouples data collection from Phase 2 analysis.
To migrate from Naver scraping to official brokerage REST APIs later, provide
`KIS_APP_KEY` and `KIS_APP_SECRET` and implement the mapped TR IDs below:
- Market Index / Pulse: `FHPUP02100000` (국내업종 현재지수)
- Trading Value / Volume Rank: `FHPST01710000` (거래량순위 / 거래대금순위)
- Foreign / Inst Net Buy: `FHPTJ04400000` (외국인기관 매매종목가집계)
- Daily Investor Trend: `FHKST01010900` (주식현재가 투자자)
- Daily OHLCV (250 bars): `FHKST03010100` (국내주식기간별시세 일/주/월/년)
"""

from __future__ import annotations

import os

import pandas as pd

from src.providers.base import (
    DataProvider,
    InvestorKind,
    RankingKind,
    RawSectorConstituent,
    RawSectorGroup,
    SectorGroupKind,
    StockOverviewInfo,
)
from src.schemas import (
    DisclosureItem,
    InvestorFlowPoint,
    MarketPulse,
    MarketStatus,
    MarketType,
    NewsHeadline,
    RankedStockItem,
)


class KisOpenApiDataProvider(DataProvider):
    """Drop-in KIS Open API adapter placeholder conforming to `DataProvider`."""

    provider_name = "kis_openapi"

    def __init__(
        self,
        app_key: str | None = None,
        app_secret: str | None = None,
        base_url: str = "https://openapi.koreainvestment.com:9443",
    ) -> None:
        super().__init__()
        self.app_key = app_key or os.getenv("KIS_APP_KEY")
        self.app_secret = app_secret or os.getenv("KIS_APP_SECRET")
        self.base_url = base_url

    def _not_enabled(self) -> NotImplementedError:
        return NotImplementedError(
            "KisOpenApiDataProvider is an extension adapter stub. "
            "Use NaverDataProvider (default) or configure KIS_APP_KEY / KIS_APP_SECRET TR handlers."
        )

    def fetch_market_pulse(
        self,
        *,
        is_market_close: bool = False,
    ) -> tuple[MarketPulse, MarketStatus]:
        raise self._not_enabled()

    def fetch_money_flow_rankings(
        self,
        market: MarketType,
        ranking_kind: RankingKind,
        *,
        limit: int = 50,
    ) -> list[RankedStockItem]:
        raise self._not_enabled()

    def fetch_sector_groups(
        self,
        group_type: SectorGroupKind,
        *,
        limit: int = 40,
    ) -> list[RawSectorGroup]:
        raise self._not_enabled()

    def fetch_sector_constituents(
        self,
        group_type: SectorGroupKind,
        group_id: str,
        *,
        limit: int = 30,
    ) -> list[RawSectorConstituent]:
        raise self._not_enabled()

    def fetch_investor_top_stocks(
        self,
        market: MarketType,
        investor: InvestorKind,
        *,
        limit: int = 40,
    ) -> list[RankedStockItem]:
        raise self._not_enabled()

    def fetch_stock_investor_trend(
        self,
        code: str,
        *,
        days: int = 20,
    ) -> list[InvestorFlowPoint]:
        raise self._not_enabled()

    def fetch_daily_ohlcv(
        self,
        code: str,
        *,
        count: int = 250,
    ) -> pd.DataFrame:
        raise self._not_enabled()

    def fetch_stock_disclosures(
        self,
        code: str,
        *,
        stock_name: str = "",
        market: MarketType = "KOSPI",
        limit: int = 10,
    ) -> list[DisclosureItem]:
        raise self._not_enabled()

    def fetch_stock_news(
        self,
        code: str,
        *,
        stock_name: str | None = None,
        limit: int = 8,
    ) -> list[NewsHeadline]:
        raise self._not_enabled()

    def fetch_stock_overview(self, code: str) -> StockOverviewInfo | None:
        raise self._not_enabled()
