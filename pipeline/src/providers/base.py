"""Abstract DataProvider interface for KRX market data collection.

Designed with the Adapter pattern so the batch engine can seamlessly swap
between `NaverDataProvider` (zero-cost public scraping/JSON + FDR/pykrx)
and `KisOpenApiDataProvider` (Korea Investment & Securities REST Open API)
without modifying downstream analyzers or JSON builders.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from src.schemas import (
    DisclosureItem,
    InvestorFlowPoint,
    MarketPulse,
    MarketStatus,
    MarketType,
    NewsHeadline,
    RankedStockItem,
    SectionWarning,
)

RankingKind = Literal["TRADING_VALUE", "VOLUME_SURGE"]
InvestorKind = Literal["FOREIGN", "INSTITUTION"]
SectorGroupKind = Literal["INDUSTRY", "THEME"]


@dataclass(frozen=True)
class RawSectorGroup:
    """Normalized raw industry/theme summary prior to Money Flow Score calculation."""

    group_type: SectorGroupKind
    group_id: str
    name: str
    avg_change_pct: float
    rising_count: int
    steady_count: int
    falling_count: int
    total_count: int


@dataclass(frozen=True)
class RawSectorConstituent:
    """Normalized constituent stock inside an industry or theme."""

    code: str
    name: str
    market: MarketType
    security_type: str
    is_etf_etn_spac: bool
    price: float
    change_pct: float
    volume: int
    trading_value_100m: float


@dataclass(frozen=True)
class StockOverviewInfo:
    """Supplementary per-stock metadata (sector, valuation multiples)."""

    code: str
    name: str
    market: MarketType
    sector_name: str = ""
    per: float | None = None
    pbr: float | None = None
    foreign_hold_pct: float = 0.0


class DataProvider(ABC):
    """Contract implemented by all market data backends (Naver, KIS Open API, etc.)."""

    provider_name: str = "abstract"

    def __init__(self) -> None:
        self.warnings: list[SectionWarning] = []

    def record_warning(
        self,
        section: str,
        message: str,
        *,
        fallback_used: bool = False,
    ) -> None:
        """Append a non-fatal warning for Graceful Degradation reporting."""
        self.warnings.append(
            SectionWarning(
                section=section,
                provider=self.provider_name,
                message=message,
                fallback_used=fallback_used,
            )
        )

    def drain_warnings(self) -> list[SectionWarning]:
        """Return and clear accumulated section warnings."""
        items = list(self.warnings)
        self.warnings.clear()
        return items

    @abstractmethod
    def fetch_market_pulse(
        self,
        *,
        is_market_close: bool = False,
    ) -> tuple[MarketPulse, MarketStatus]:
        """Fetch KOSPI, KOSDAQ (index, breadth, investor net buy) and USD/KRW."""

    @abstractmethod
    def fetch_money_flow_rankings(
        self,
        market: MarketType,
        ranking_kind: RankingKind,
        *,
        limit: int = 50,
    ) -> list[RankedStockItem]:
        """Fetch Top Trading Value or Top Volume Surge stocks for KOSPI or KOSDAQ."""

    @abstractmethod
    def fetch_sector_groups(
        self,
        group_type: SectorGroupKind,
        *,
        limit: int = 40,
    ) -> list[RawSectorGroup]:
        """Fetch industry (`INDUSTRY`) or theme (`THEME`) performance rankings."""

    @abstractmethod
    def fetch_sector_constituents(
        self,
        group_type: SectorGroupKind,
        group_id: str,
        *,
        limit: int = 30,
    ) -> list[RawSectorConstituent]:
        """Fetch constituent stocks belonging to a given industry or theme."""

    @abstractmethod
    def fetch_investor_top_stocks(
        self,
        market: MarketType,
        investor: InvestorKind,
        *,
        limit: int = 40,
    ) -> list[RankedStockItem]:
        """Fetch stocks ranked by intraday/closing Foreign or Institutional net buying."""

    @abstractmethod
    def fetch_stock_investor_trend(
        self,
        code: str,
        *,
        days: int = 20,
    ) -> list[InvestorFlowPoint]:
        """Fetch recent N trading days of close price + Foreign/Inst daily & cumulative net buy."""

    @abstractmethod
    def fetch_daily_ohlcv(
        self,
        code: str,
        *,
        count: int = 250,
    ) -> pd.DataFrame:
        """Fetch recent N daily OHLCV bars (`date`, `open`, `high`, `low`, `close`, `volume`)."""

    @abstractmethod
    def fetch_stock_disclosures(
        self,
        code: str,
        *,
        stock_name: str = "",
        market: MarketType = "KOSPI",
        limit: int = 10,
    ) -> list[DisclosureItem]:
        """Fetch recent corporate disclosures for a stock."""

    @abstractmethod
    def fetch_stock_news(
        self,
        code: str,
        *,
        stock_name: str | None = None,
        limit: int = 8,
    ) -> list[NewsHeadline]:
        """Fetch recent news headlines for a stock."""

    @abstractmethod
    def fetch_stock_overview(self, code: str) -> StockOverviewInfo | None:
        """Fetch sector name and basic valuation multiples for a stock."""
