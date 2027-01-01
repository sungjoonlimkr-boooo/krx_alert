/**
 * Common TypeScript interfaces mirroring `pipeline/src/schemas.py` 1:1.
 * All v1.1 fields are marked optional (`?`) where appropriate so older snapshots
 * or partial 10:00 morning snapshots degrade gracefully without crashing.
 */

export type MarketType = "KOSPI" | "KOSDAQ";
export type SlotCode = "1000" | "1200" | "1400" | "1600";
export type MarketStatus =
  | "OPEN"
  | "CLOSE"
  | "PRE_MARKET"
  | "POST_MARKET"
  | "HOLIDAY"
  | "UNKNOWN";
export type SecurityType = "STOCK" | "ETF" | "ETN" | "SPAC" | "REIT" | "PREF";
export type ConfluencePillar =
  | "MONEY_FLOW"
  | "SECTOR"
  | "SMART_MONEY"
  | "PATTERN"
  | "CATALYST";
export type SmartMoneyBadge =
  | "DUAL_BUY"
  | "ACCUM_STREAK"
  | "MCAP_INTENSITY"
  | "FLOW_REVERSAL";
export type PatternKind = "VCP" | "BREAKOUT" | "BASE";
export type DisclosureSentiment = "BULLISH" | "CAUTION" | "NEUTRAL";
export type ThemeSource =
  | "custom_override"
  | "narrative_override"
  | "active_theme"
  | "official_sector";

export interface StockEnrichmentFields {
  official_sector?: string;
  primary_theme?: string;
  theme_source?: ThemeSource;
  driver_tag?: string | null;
  driver_evidence?: string | null;
  value_slots?: (number | null)[];
  value_deltas?: (number | null)[];
  volume_deltas?: (number | null)[];
  slot_change_pcts?: (number | null)[];
  value_accel_ratio?: number | null;
  rvol_20d?: number | null;
  rvol_projected?: number | null;
}

export interface SectionWarning {
  section: string;
  provider: string;
  message: string;
  fallback_used: boolean;
}

export interface SnapshotMeta {
  schema_version: string;
  date: string;
  slot: SlotCode;
  slot_label: string;
  is_market_close: boolean;
  market_status: MarketStatus;
  generated_at: string;
  previous_slot: SlotCode | null;
  universe_size: number;
  elapsed_sec: number;
  warnings: SectionWarning[];
}

export interface DeltaInfo {
  rank: number;
  prev_rank: number | null;
  rank_delta: number | null;
  is_new: boolean;
  streak_slots: number;
}

export interface MarketBreadth {
  upper_limit: number;
  rising: number;
  steady: number;
  falling: number;
  lower_limit: number;
  advance_ratio: number;
}

export interface MarketInvestorFlow {
  bizdate: string;
  foreign_100m: number;
  institution_100m: number;
  individual_100m: number;
  is_provisional: boolean;
}

export interface IndexPulse {
  code: MarketType;
  name: string;
  price: number;
  change: number;
  change_pct: number;
  open_price: number | null;
  high_price: number | null;
  low_price: number | null;
  traded_at: string | null;
  breadth: MarketBreadth;
  investor_flow: MarketInvestorFlow;
}

export interface FxPulse {
  pair: string;
  rate: number;
  change: number;
  change_pct: number;
  traded_at: string | null;
}

export interface MarketPulse {
  kospi: IndexPulse;
  kosdaq: IndexPulse;
  usd_krw: FxPulse | null;
}

export interface ConfluenceItem extends StockEnrichmentFields {
  code: string;
  name: string;
  market: MarketType;
  price: number;
  change_pct: number;
  trading_value_100m: number;
  market_cap_100m: number;
  sector_name: string;
  matched_pillars: ConfluencePillar[];
  pillar_count: number;
  confluence_score: number;
  pattern_tags: string[];
  smart_money_tags: string[];
  catalyst_tags: string[];
  rationale: string;
  summary_3line: string[] | null;
  delta: DeltaInfo | null;
}

export interface SectorLeaderStock {
  code: string;
  name: string;
  market: MarketType;
  price: number;
  change_pct: number;
  trading_value_100m: number;
}

export interface ThemeFlowItem {
  theme_name: string;
  theme_code?: string;
  theme_heat_score: number;
  stock_count: number;
  advancing_count: number;
  total_trading_value: number;
  slot_value_delta: number;
  slot_value_delta_pct: number | null;
  avg_change_pct: number;
  is_noise?: boolean;
  top_leaders: SectorLeaderStock[];
}

export interface RankedStockItem extends StockEnrichmentFields {
  code: string;
  name: string;
  market: MarketType;
  security_type: SecurityType;
  is_etf_etn_spac: boolean;
  price: number;
  change: number;
  change_pct: number;
  open_price: number;
  high_price: number;
  low_price: number;
  volume: number;
  prev_volume: number;
  volume_surge_pct: number;
  trading_value_100m: number;
  market_cap_100m: number;
  foreign_hold_pct: number;
  sector_name: string;
  themes: string[];
  delta: DeltaInfo | null;
}

export interface SectorMomentumItem {
  group_type: "INDUSTRY" | "THEME";
  group_id: string;
  name: string;
  avg_change_pct: number;
  rising_count: number;
  steady_count: number;
  falling_count: number;
  total_count: number;
  breadth_ratio: number;
  total_trading_value_100m: number;
  slot_value_delta_100m?: number;
  money_flow_score: number;
  leaders: SectorLeaderStock[];
  delta: DeltaInfo | null;
}

export interface MoneyFlowSection {
  trading_value_top: RankedStockItem[];
  volume_surge_top: RankedStockItem[];
  leading_sectors: SectorMomentumItem[];
}

export interface InvestorFlowPoint {
  date: string;
  close: number;
  foreign_net_qty: number;
  inst_net_qty: number;
  individual_net_qty: number;
  cum_foreign_qty: number;
  cum_inst_qty: number;
}

export interface SmartMoneyStockItem extends StockEnrichmentFields {
  code: string;
  name: string;
  market: MarketType;
  price: number;
  change_pct: number;
  market_cap_100m: number;
  trading_value_100m: number;
  sector_name: string;
  foreign_net_buy_qty: number;
  foreign_net_buy_100m: number;
  inst_net_buy_qty: number;
  inst_net_buy_100m: number;
  combined_net_buy_100m: number;
  intensity_pct_of_mcap: number;
  foreign_streak_days: number;
  inst_streak_days: number;
  foreign_hold_pct: number;
  badges: SmartMoneyBadge[];
  smart_money_score: number;
  history_20d: InvestorFlowPoint[];
  delta: DeltaInfo | null;
}

export interface SmartMoneySection {
  is_provisional: boolean;
  items: SmartMoneyStockItem[];
}

export interface PatternMetrics {
  dist_from_52w_high_pct: number;
  contraction_r1_pct: number | null;
  contraction_r2_pct: number | null;
  contraction_r3_pct: number | null;
  tight_10d_range_pct: number | null;
  vol_dryup_ratio_10d_50d: number | null;
  vol_surge_ratio_20d: number;
  close_position_ratio: number;
  pivot_price: number | null;
  support_price: number | null;
  distance_to_pivot_pct: number | null;
  breakout_window_days: number | null;
  base_duration_days: number | null;
  ma_convergence_pct: number | null;
  accum_spike_days_20d: number;
  ma20: number | null;
  ma50: number | null;
  ma150: number | null;
  ma200: number | null;
  ma200_slope_pct: number | null;
}

export interface PatternStockItem extends StockEnrichmentFields {
  code: string;
  name: string;
  market: MarketType;
  pattern_type: PatternKind;
  score: number;
  price: number;
  change_pct: number;
  trading_value_100m: number;
  market_cap_100m: number;
  sector_name: string;
  summary: string;
  metrics: PatternMetrics;
}

export interface PatternSection {
  scan_mode: "INTRADAY_BREAKOUT" | "FULL_EOD";
  vcp_candidates: PatternStockItem[];
  breakout_candidates: PatternStockItem[];
  base_candidates: PatternStockItem[];
}

export interface DisclosureItem {
  disclosure_id: string;
  code: string;
  name: string;
  market: MarketType;
  title: string;
  published_at: string;
  source: "NAVER" | "DART";
  url: string;
  sentiment: DisclosureSentiment;
  tags: string[];
}

export interface NewsHeadline {
  article_id: string;
  title: string;
  press: string;
  published_at: string;
  url: string;
  code: string | null;
  stock_name: string | null;
}

export interface RelatedStockRef {
  code: string;
  name: string;
  market: MarketType;
  change_pct: number;
}

export interface NarrativeCluster {
  cluster_id: string;
  rank: number;
  title: string;
  keywords: string[];
  article_count: number;
  summary: string;
  related_stocks: RelatedStockRef[];
  headlines: NewsHeadline[];
}

export interface NarrativeSection {
  disclosures: DisclosureItem[];
  narratives: NarrativeCluster[];
}

export interface OhlcvBar {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface PriceLineSpec {
  price: number;
  label: string;
  kind: "PIVOT" | "RESISTANCE" | "SUPPORT" | "STOP" | "TARGET";
}

export interface DailyVolHistoryPoint {
  date: string;
  close_chg_pct: number;
  volume: number;
  trading_value: number;
}

export interface StockThemeScoreRef {
  theme_name: string;
  theme_heat_score: number;
  avg_change_pct: number;
  is_noise: boolean;
  is_selected: boolean;
}

export interface StockDetailPayload extends StockEnrichmentFields {
  code: string;
  name: string;
  market: MarketType;
  security_type: SecurityType;
  sector_name: string;
  themes: string[];
  belonging_themes?: StockThemeScoreRef[];
  daily_vol_history?: DailyVolHistoryPoint[];
  price: number;
  change: number;
  change_pct: number;
  volume?: number;
  trading_value_100m: number;
  market_cap_100m: number;
  foreign_hold_pct: number;
  per: number | null;
  pbr: number | null;
  ohlcv: OhlcvBar[];
  price_lines: PriceLineSpec[];
  investor_20d: InvestorFlowPoint[];
  signal_tags: string[];
  pattern_metrics: PatternMetrics | null;
  disclosures: DisclosureItem[];
  news: NewsHeadline[];
  ai_briefing: string[] | null;
}

export type VcpTrackType =
  | "TRACK_1_STAGE2"
  | "TRACK_2_MA_CONVERGENCE"
  | "TRACK_3_TIGHT_FLAG";
export type VcpFitGrade = "강함" | "관찰 필요" | "형성 대기";
export type VcpStageCategory =
  | "ACTIONABLE"
  | "REVALIDATION"
  | "FORMING"
  | "INVALIDATED";
export type VcpSourceKind =
  | "LEADING_SECTOR"
  | "TRADING_VALUE"
  | "VOLUME_SURGE"
  | "SMART_MONEY";

export interface VcpMonitorItem {
  code: string;
  name: string;
  market: MarketType;
  sector_name: string;
  price: number;
  change_pct: number;
  trading_value_100m: number;
  market_cap_100m: number;
  first_detected_date: string;
  last_signal_date: string;
  tracked_days: number;
  is_today_signal: boolean;
  source_kinds: VcpSourceKind[];
  source_badges: string[];
  peak_trading_value_100m: number;
  peak_volume_surge_pct: number;
  track: VcpTrackType;
  track_label: string;
  fit_grade: VcpFitGrade;
  stage: VcpStageCategory;
  vcp_score: number;
  pivot_price: number;
  signal_entry: number;
  worst_entry: number;
  stop_price: number;
  target_2r: number;
  target_3r: number;
  risk_pct_worst: number;
  distance_to_pivot_pct: number;
  contraction_20d_pct: number | null;
  contraction_10d_pct: number | null;
  contraction_5d_pct: number | null;
  minervini_contractions?: number;
  minervini_depths_pct?: number[];
  higher_lows: boolean;
  vdu_ratio: number | null;
  latest_vol_ratio: number | null;
  rsi_14: number | null;
  ma_spread_pct: number | null;
  impulse_gain_10d_pct: number | null;
  pause_range_3d_pct: number | null;
  reason_codes: string[];
  summary_note: string;
}

export interface VcpMonitorSection {
  pool_size: number;
  today_inflow_count: number;
  actionable_count: number;
  revalidation_count: number;
  forming_count: number;
  items: VcpMonitorItem[];
}

export interface MarketSnapshot {
  meta: SnapshotMeta;
  market_pulse: MarketPulse;
  theme_flows?: ThemeFlowItem[];
  confluence_radar: ConfluenceItem[];
  money_flow: MoneyFlowSection;
  smart_money: SmartMoneySection;
  patterns: PatternSection;
  narrative: NarrativeSection;
  vcp_monitor?: VcpMonitorSection;
  stock_details: Record<string, StockDetailPayload>;
}

export interface ManifestSlotEntry {
  slot: SlotCode;
  label: string;
  is_market_close: boolean;
  generated_at: string;
  path: string;
}

export interface ManifestDateEntry {
  date: string;
  slots: ManifestSlotEntry[];
}

export interface SnapshotManifest {
  updated_at: string;
  latest_date: string;
  latest_slot: SlotCode;
  latest_path: string;
  dates: ManifestDateEntry[];
}
