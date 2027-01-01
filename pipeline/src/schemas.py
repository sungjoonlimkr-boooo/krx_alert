"""Pydantic v2 common JSON schema for KRX Pulse snapshots and manifest.

Matches `web/src/types/snapshot.ts` 1:1 so the static JSON emitted by Python
is consumed directly by the React + TypeScript frontend without transformation.
All v1.1 extension fields define non-breaking defaults so older `{slot}.json`
files and early 10:00 snapshots deserialize cleanly.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MarketType = Literal["KOSPI", "KOSDAQ"]
SlotCode = Literal["1000", "1200", "1400", "1600"]
MarketStatus = Literal["OPEN", "CLOSE", "PRE_MARKET", "POST_MARKET", "HOLIDAY", "UNKNOWN"]
SecurityType = Literal["STOCK", "ETF", "ETN", "SPAC", "REIT", "PREF"]
ConfluencePillar = Literal["MONEY_FLOW", "SECTOR", "SMART_MONEY", "PATTERN", "CATALYST"]
SmartMoneyBadge = Literal["DUAL_BUY", "ACCUM_STREAK", "MCAP_INTENSITY", "FLOW_REVERSAL"]
PatternKind = Literal["VCP", "BREAKOUT", "BASE"]
DisclosureSentiment = Literal["BULLISH", "CAUTION", "NEUTRAL"]
ThemeSource = Literal[
    "custom_override",
    "narrative_override",
    "active_theme",
    "official_sector",
]


class StrictSchema(BaseModel):
    """Base model allowing safe schema evolution while enforcing clean JSON serialization."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


# ---------------------------------------------------------------------------
# Shared Mixin: Theme Attribution + Intraday Flow Acceleration & RVOL
# ---------------------------------------------------------------------------


class StockEnrichmentMixin(StrictSchema):
    """Non-breaking v1.1 fields attached to stock rows and detail payloads."""

    official_sector: str = ""
    primary_theme: str = ""
    theme_source: ThemeSource = "official_sector"
    driver_tag: str | None = None
    driver_evidence: str | None = None

    # Intraday 4-slot time-series ([10:00, 12:00, 14:00, 16:00], unreached slots = None)
    value_slots: list[float | None] = Field(default_factory=list)
    value_deltas: list[float | None] = Field(default_factory=list)
    volume_deltas: list[int | None] = Field(default_factory=list)
    slot_change_pcts: list[float | None] = Field(default_factory=list)
    value_accel_ratio: float | None = Field(
        default=None,
        description="Current slot value delta / previous slot value delta (>= 1.5 indicates acceleration)",
    )
    rvol_20d: float | None = Field(
        default=None,
        description="Current volume / 20-day average daily volume multiple (e.g. 2.4 = 2.4x)",
    )
    rvol_projected: float | None = Field(
        default=None,
        description="Time-of-day normalized projected full-day RVOL multiple",
    )


# ---------------------------------------------------------------------------
# Metadata, Graceful Degradation & Slot-to-Slot Delta
# ---------------------------------------------------------------------------


class SectionWarning(StrictSchema):
    """Records partial collector/analyzer failures for UI degradation badges."""

    section: str
    provider: str
    message: str
    fallback_used: bool = False


class SnapshotMeta(StrictSchema):
    """Header metadata for a single snapshot file."""

    schema_version: str = "1.1.0"
    date: str = Field(..., description="Trading date in YYYY-MM-DD (KST)")
    slot: SlotCode
    slot_label: str
    is_market_close: bool
    market_status: MarketStatus
    generated_at: str = Field(..., description="ISO-8601 timestamp in KST")
    previous_slot: SlotCode | None = None
    universe_size: int = 0
    elapsed_sec: float = 0.0
    warnings: list[SectionWarning] = Field(default_factory=list)


class DeltaInfo(StrictSchema):
    """Slot-over-slot ranking change & persistence metrics."""

    rank: int
    prev_rank: int | None = None
    rank_delta: int | None = Field(
        default=None,
        description="Positive means moved up (e.g. +3 => ▲3), negative means moved down (▼2)",
    )
    is_new: bool = False
    streak_slots: int = Field(
        default=1,
        ge=1,
        description="Consecutive intraday slots appearing in the top ranking today",
    )


# ---------------------------------------------------------------------------
# 1. Market Pulse (Top Status Bar)
# ---------------------------------------------------------------------------


class MarketBreadth(StrictSchema):
    """Advancing / declining / unchanged issue counts."""

    upper_limit: int = 0
    rising: int = 0
    steady: int = 0
    falling: int = 0
    lower_limit: int = 0
    advance_ratio: float = Field(
        default=0.5,
        description="(upper_limit + rising) / total issues (0.0 ~ 1.0)",
    )


class MarketInvestorFlow(StrictSchema):
    """Aggregate investor net buying in 억원 (100M KRW)."""

    bizdate: str
    foreign_100m: float = 0.0
    institution_100m: float = 0.0
    individual_100m: float = 0.0
    is_provisional: bool = True


class IndexPulse(StrictSchema):
    """KOSPI or KOSDAQ index snapshot."""

    code: MarketType
    name: str
    price: float
    change: float
    change_pct: float
    open_price: float | None = None
    high_price: float | None = None
    low_price: float | None = None
    traded_at: str | None = None
    breadth: MarketBreadth
    investor_flow: MarketInvestorFlow


class FxPulse(StrictSchema):
    """USD/KRW exchange rate snapshot."""

    pair: str = "USD/KRW"
    rate: float
    change: float
    change_pct: float
    traded_at: str | None = None


class MarketPulse(StrictSchema):
    """Top-bar market overview."""

    kospi: IndexPulse
    kosdaq: IndexPulse
    usd_krw: FxPulse | None = None


# ---------------------------------------------------------------------------
# 2. Confluence Radar & Theme Money Flow Map
# ---------------------------------------------------------------------------


class ConfluenceItem(StockEnrichmentMixin):
    """Stock satisfying >= 2 independent signal pillars simultaneously."""

    code: str
    name: str
    market: MarketType
    price: float
    change_pct: float
    trading_value_100m: float
    market_cap_100m: float = 0.0
    sector_name: str = ""
    matched_pillars: list[ConfluencePillar]
    pillar_count: int
    confluence_score: float = Field(..., ge=0.0, le=100.0)
    pattern_tags: list[str] = Field(default_factory=list)
    smart_money_tags: list[str] = Field(default_factory=list)
    catalyst_tags: list[str] = Field(default_factory=list)
    rationale: str = ""
    summary_3line: list[str] | None = None
    delta: DeltaInfo | None = None


class SectorLeaderStock(StrictSchema):
    """Representative leader stock inside an industry or theme."""

    code: str
    name: str
    market: MarketType = "KOSPI"
    price: float
    change_pct: float
    trading_value_100m: float


class ThemeFlowItem(StrictSchema):
    """Snapshot-level theme heat & slot money-flow acceleration item (`theme_flows[]`)."""

    theme_name: str
    theme_code: str = ""
    theme_heat_score: float = Field(..., ge=0.0, le=100.0)
    stock_count: int
    advancing_count: int
    total_trading_value: float = Field(
        ...,
        description="Theme aggregate trading value today in 억원 (100M KRW)",
    )
    slot_value_delta: float = Field(
        default=0.0,
        description="Net increase in theme trading value vs prior intraday slot in 억원",
    )
    slot_value_delta_pct: float | None = Field(
        default=None,
        description="Percentage increase in theme trading value vs prior intraday slot",
    )
    avg_change_pct: float
    is_noise: bool = False
    top_leaders: list[SectorLeaderStock] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 3. Tab 1 — Money Flow & Sector Rotation
# ---------------------------------------------------------------------------


class RankedStockItem(StockEnrichmentMixin):
    """Row item for Top Trading Value & Volume Surge tables."""

    code: str
    name: str
    market: MarketType
    security_type: SecurityType = "STOCK"
    is_etf_etn_spac: bool = False
    price: float
    change: float
    change_pct: float
    open_price: float = 0.0
    high_price: float = 0.0
    low_price: float = 0.0
    volume: int = 0
    prev_volume: int = 0
    volume_surge_pct: float = Field(
        default=0.0,
        description="Current volume relative to previous day's volume in % (e.g. 250.0 = 2.5x)",
    )
    trading_value_100m: float = Field(..., description="Accumulated trading value in 억원")
    market_cap_100m: float = Field(default=0.0, description="Market capitalization in 억원")
    foreign_hold_pct: float = 0.0
    sector_name: str = ""
    themes: list[str] = Field(default_factory=list)
    delta: DeltaInfo | None = None


class SectorMomentumItem(StrictSchema):
    """Ranked sector/theme with normalized Money Flow Score."""

    group_type: Literal["INDUSTRY", "THEME"]
    group_id: str
    name: str
    avg_change_pct: float
    rising_count: int
    steady_count: int
    falling_count: int
    total_count: int
    breadth_ratio: float = Field(..., ge=0.0, le=1.0)
    total_trading_value_100m: float
    slot_value_delta_100m: float = 0.0
    money_flow_score: float = Field(..., ge=0.0, le=100.0)
    leaders: list[SectorLeaderStock] = Field(default_factory=list)
    delta: DeltaInfo | None = None


class MoneyFlowSection(StrictSchema):
    """Tab 1 payload."""

    trading_value_top: list[RankedStockItem] = Field(default_factory=list)
    volume_surge_top: list[RankedStockItem] = Field(default_factory=list)
    leading_sectors: list[SectorMomentumItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. Tab 2 — Smart Money (Institutional & Foreign Flows)
# ---------------------------------------------------------------------------


class InvestorFlowPoint(StrictSchema):
    """Daily close & net buying time-series point (most recent 20 trading days)."""

    date: str  # YYYY-MM-DD
    close: float
    foreign_net_qty: int
    inst_net_qty: int
    individual_net_qty: int = 0
    cum_foreign_qty: int = 0
    cum_inst_qty: int = 0


class SmartMoneyStockItem(StockEnrichmentMixin):
    """Stock flagged by foreign / institutional accumulation signals."""

    code: str
    name: str
    market: MarketType
    price: float
    change_pct: float
    market_cap_100m: float
    trading_value_100m: float
    sector_name: str = ""
    foreign_net_buy_qty: int = 0
    foreign_net_buy_100m: float = 0.0
    inst_net_buy_qty: int = 0
    inst_net_buy_100m: float = 0.0
    combined_net_buy_100m: float = 0.0
    intensity_pct_of_mcap: float = Field(
        default=0.0,
        description="(Foreign + Inst net buy amount / Market Cap) * 100",
    )
    foreign_streak_days: int = 0
    inst_streak_days: int = 0
    foreign_hold_pct: float = 0.0
    badges: list[SmartMoneyBadge] = Field(default_factory=list)
    smart_money_score: float = Field(default=0.0, ge=0.0, le=100.0)
    history_20d: list[InvestorFlowPoint] = Field(default_factory=list)
    delta: DeltaInfo | None = None


class SmartMoneySection(StrictSchema):
    """Tab 2 payload."""

    is_provisional: bool = True
    items: list[SmartMoneyStockItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 5. Tab 3 — Technical Pattern Scanner (VCP · Breakout · Base)
# ---------------------------------------------------------------------------


class PatternMetrics(StrictSchema):
    """Raw quantitative metrics exposed for client-side interactive filter sliders."""

    dist_from_52w_high_pct: float = Field(
        default=0.0,
        description="Percentage distance from 52-week high (e.g. -12.5 means 12.5% below 52W high)",
    )
    contraction_r1_pct: float | None = None
    contraction_r2_pct: float | None = None
    contraction_r3_pct: float | None = None
    tight_10d_range_pct: float | None = None
    vol_dryup_ratio_10d_50d: float | None = Field(
        default=None,
        description="10d avg volume / 50d avg volume in % (<= 70% indicates dry-up)",
    )
    vol_surge_ratio_20d: float = Field(
        default=100.0,
        description="Current volume / 20d avg volume in % (>= 150~200% indicates breakout surge)",
    )
    close_position_ratio: float = Field(
        default=0.5,
        description="(Close - Low) / (High - Low), 0.0 ~ 1.0 (>= 0.7 filters upper wicks)",
    )
    pivot_price: float | None = None
    support_price: float | None = None
    distance_to_pivot_pct: float | None = None
    breakout_window_days: int | None = None  # 20, 60, or 250
    base_duration_days: int | None = None
    ma_convergence_pct: float | None = None
    accum_spike_days_20d: int = 0
    ma20: float | None = None
    ma50: float | None = None
    ma150: float | None = None
    ma200: float | None = None
    ma200_slope_pct: float | None = None


class PatternStockItem(StockEnrichmentMixin):
    """Candidate detected by VCP, Breakout, or Base scanner."""

    code: str
    name: str
    market: MarketType
    pattern_type: PatternKind
    score: float = Field(..., ge=0.0, le=100.0)
    price: float
    change_pct: float
    trading_value_100m: float
    market_cap_100m: float = 0.0
    sector_name: str = ""
    summary: str = ""
    metrics: PatternMetrics


class PatternSection(StrictSchema):
    """Tab 3 payload."""

    scan_mode: Literal["INTRADAY_BREAKOUT", "FULL_EOD"]
    vcp_candidates: list[PatternStockItem] = Field(default_factory=list)
    breakout_candidates: list[PatternStockItem] = Field(default_factory=list)
    base_candidates: list[PatternStockItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 6. Tab 4 — Narrative & Catalyst (Disclosures & News Clusters)
# ---------------------------------------------------------------------------


class DisclosureItem(StrictSchema):
    """Tagged corporate disclosure from Naver Stock or OpenDART."""

    disclosure_id: str
    code: str
    name: str
    market: MarketType = "KOSPI"
    title: str
    published_at: str
    source: Literal["NAVER", "DART"] = "NAVER"
    url: str
    sentiment: DisclosureSentiment = "NEUTRAL"
    tags: list[str] = Field(default_factory=list)


class NewsHeadline(StrictSchema):
    """News headline item linked to a stock or narrative cluster."""

    article_id: str
    title: str
    press: str
    published_at: str
    url: str
    code: str | None = None
    stock_name: str | None = None


class RelatedStockRef(StrictSchema):
    """Compact stock reference inside a narrative cluster."""

    code: str
    name: str
    market: MarketType = "KOSPI"
    change_pct: float = 0.0


class NarrativeCluster(StrictSchema):
    """Top market-moving narrative extracted by headline keyword clustering."""

    cluster_id: str
    rank: int
    title: str
    keywords: list[str]
    article_count: int
    summary: str = ""
    related_stocks: list[RelatedStockRef] = Field(default_factory=list)
    headlines: list[NewsHeadline] = Field(default_factory=list)


class NarrativeSection(StrictSchema):
    """Tab 4 payload."""

    disclosures: list[DisclosureItem] = Field(default_factory=list)
    narratives: list[NarrativeCluster] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 7. Slide-over Stock Detail Drawer Payload
# ---------------------------------------------------------------------------


class OhlcvBar(StrictSchema):
    """Daily OHLCV bar formatted for TradingView Lightweight Charts."""

    time: str  # YYYY-MM-DD
    open: float
    high: float
    low: float
    close: float
    volume: int


class PriceLineSpec(StrictSchema):
    """Horizontal resistance/pivot/support line drawn on the candlestick chart."""

    price: float
    label: str
    kind: Literal["PIVOT", "RESISTANCE", "SUPPORT", "STOP", "TARGET"] = "PIVOT"


class DailyVolHistoryPoint(StrictSchema):
    """Lightweight 20-day volume & trading value point for Detail Drawer histogram."""

    date: str
    close_chg_pct: float
    volume: int
    trading_value: float = Field(..., description="Daily trading value in 억원")


class StockThemeScoreRef(StrictSchema):
    """Per-theme heat transparency badge inside the Stock Detail Drawer."""

    theme_name: str
    theme_heat_score: float = 0.0
    avg_change_pct: float = 0.0
    is_noise: bool = False
    is_selected: bool = False


class StockDetailPayload(StockEnrichmentMixin):
    """Per-stock drawer bundle keyed by 6-digit stock code."""

    code: str
    name: str
    market: MarketType
    security_type: SecurityType = "STOCK"
    sector_name: str = ""
    themes: list[str] = Field(default_factory=list)
    belonging_themes: list[StockThemeScoreRef] = Field(default_factory=list)
    daily_vol_history: list[DailyVolHistoryPoint] = Field(default_factory=list)
    price: float
    change: float = 0.0
    change_pct: float
    volume: int = 0
    trading_value_100m: float = 0.0
    market_cap_100m: float = 0.0
    foreign_hold_pct: float = 0.0
    per: float | None = None
    pbr: float | None = None
    ohlcv: list[OhlcvBar] = Field(default_factory=list)
    price_lines: list[PriceLineSpec] = Field(default_factory=list)
    investor_20d: list[InvestorFlowPoint] = Field(default_factory=list)
    signal_tags: list[str] = Field(default_factory=list)
    pattern_metrics: PatternMetrics | None = None
    disclosures: list[DisclosureItem] = Field(default_factory=list)
    news: list[NewsHeadline] = Field(default_factory=list)
    ai_briefing: list[str] | None = None


# ---------------------------------------------------------------------------
# 8. Tab 5 — Notable Money-Flow VCP 3-Track Monitor & Trade Planner
# ---------------------------------------------------------------------------

VcpTrackType = Literal[
    "TRACK_1_STAGE2",
    "TRACK_2_MA_CONVERGENCE",
    "TRACK_3_TIGHT_FLAG",
]
VcpFitGrade = Literal["강함", "관찰 필요", "형성 대기"]
VcpStageCategory = Literal["ACTIONABLE", "REVALIDATION", "FORMING", "INVALIDATED"]
VcpSourceKind = Literal[
    "LEADING_SECTOR",
    "TRADING_VALUE",
    "VOLUME_SURGE",
    "SMART_MONEY",
]


class VcpPoolEntry(StrictSchema):
    """Persistent rolling watchlist entry collected from KRX money-flow surges."""

    code: str
    name: str
    market: MarketType
    sector_name: str = ""
    themes: list[str] = Field(default_factory=list)
    first_detected_date: str
    last_signal_date: str
    signal_days_count: int = 1
    source_kinds: list[VcpSourceKind] = Field(default_factory=list)
    source_badges: list[str] = Field(default_factory=list)
    peak_trading_value_100m: float = 0.0
    peak_volume_surge_pct: float = 0.0
    trigger_price: float = 0.0


class VcpPoolStore(StrictSchema):
    """JSON document persisted at `web/public/data/vcp_watchlist_pool.json`."""

    updated_at: str
    entries: dict[str, VcpPoolEntry] = Field(default_factory=dict)


class VcpMonitorItem(StrictSchema):
    """Evaluated 3-Track VCP & KRX R/R Trade Plan for a tracked notable stock."""

    code: str
    name: str
    market: MarketType
    sector_name: str = ""
    price: float
    change_pct: float
    trading_value_100m: float
    market_cap_100m: float = 0.0
    first_detected_date: str
    last_signal_date: str
    tracked_days: int = 1
    is_today_signal: bool = True
    source_kinds: list[VcpSourceKind] = Field(default_factory=list)
    source_badges: list[str] = Field(default_factory=list)
    peak_trading_value_100m: float = 0.0
    peak_volume_surge_pct: float = 0.0
    track: VcpTrackType
    track_label: str
    fit_grade: VcpFitGrade
    stage: VcpStageCategory
    vcp_score: float = Field(..., ge=0.0, le=100.0)
    pivot_price: float
    signal_entry: float
    worst_entry: float
    stop_price: float
    target_2r: float
    target_3r: float
    risk_pct_worst: float
    distance_to_pivot_pct: float
    contraction_20d_pct: float | None = None
    contraction_10d_pct: float | None = None
    contraction_5d_pct: float | None = None
    minervini_contractions: int = 0
    minervini_depths_pct: list[float] = Field(default_factory=list)
    higher_lows: bool = False
    vdu_ratio: float | None = None
    latest_vol_ratio: float | None = None
    rsi_14: float | None = None
    ma_spread_pct: float | None = None
    impulse_gain_10d_pct: float | None = None
    pause_range_3d_pct: float | None = None
    reason_codes: list[str] = Field(default_factory=list)
    summary_note: str = ""


class VcpMonitorSection(StrictSchema):
    """Tab 5 payload monitoring VCP formation across notable money-flow stocks."""

    pool_size: int = 0
    today_inflow_count: int = 0
    actionable_count: int = 0
    revalidation_count: int = 0
    forming_count: int = 0
    items: list[VcpMonitorItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Root Snapshot Document & 20-Day Manifest
# ---------------------------------------------------------------------------


class MarketSnapshot(StrictSchema):
    """Top-level JSON document written to `YYYY-MM-DD/{slot}.json` and `latest.json`."""

    meta: SnapshotMeta
    market_pulse: MarketPulse
    theme_flows: list[ThemeFlowItem] = Field(default_factory=list)
    confluence_radar: list[ConfluenceItem] = Field(default_factory=list)
    money_flow: MoneyFlowSection
    smart_money: SmartMoneySection
    patterns: PatternSection
    narrative: NarrativeSection
    vcp_monitor: VcpMonitorSection = Field(default_factory=VcpMonitorSection)
    stock_details: dict[str, StockDetailPayload] = Field(default_factory=dict)


class ManifestSlotEntry(StrictSchema):
    """Available snapshot slot within a trading day."""

    slot: SlotCode
    label: str
    is_market_close: bool
    generated_at: str
    path: str = Field(..., description="Relative URL under /data/, e.g. 2026-12-24/1200.json")


class ManifestDateEntry(StrictSchema):
    """Available snapshots for a single trading date."""

    date: str
    slots: list[ManifestSlotEntry]


class SnapshotManifest(StrictSchema):
    """Index of recent 20 trading days written to `web/public/data/manifest.json`."""

    updated_at: str
    latest_date: str
    latest_slot: SlotCode
    latest_path: str
    dates: list[ManifestDateEntry] = Field(default_factory=list)
