"""End-to-end Snapshot & Manifest Builder (`python -m src.builder`).

Executes slot-aware collection & analysis and writes static JSON files to:
- `web/public/data/YYYY-MM-DD/{slot}.json`
- `web/public/data/latest.json`
- `web/public/data/manifest.json` (retaining the latest 20 trading days)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

from src.analyzers.confluence import BADGE_KO_LABELS, build_confluence_radar
from src.analyzers.delta import apply_intraday_deltas, load_prior_same_day_snapshots
from src.analyzers.flow_metrics import (
    TickerFlowMetrics,
    build_prior_slot_lookup,
    compute_ticker_flow_metrics,
)
from src.analyzers.narrative import (
    NarrativeScanOutput,
    analyze_narrative_and_catalysts,
    generate_optional_gemini_briefings,
)
from src.analyzers.patterns import PatternScanOutput, analyze_patterns
from src.analyzers.sectors import SectorAnalysisResult, analyze_sectors
from src.analyzers.smart_money import analyze_smart_money
from src.analyzers.theme_classifier import (
    TickerThemeClassification,
    classify_ticker_theme,
    compute_theme_flows,
    load_custom_theme_config,
    load_kr_taxonomy_master,
)
from src.analyzers.universe import (
    CandidateStockBundle,
    UniverseFunnelOutput,
    build_two_stage_universe,
)
from src.analyzers.vcp_monitor import (
    analyze_vcp_monitor,
    backfill_quiet_pool_candidates,
    update_and_persist_notable_pool,
)
from src.config import (
    KST,
    ORDERED_SLOTS,
    SLOT_DEFINITIONS,
    PipelineConfig,
    SlotCode,
    resolve_nearest_slot,
)
from src.providers.base import DataProvider
from src.providers.dart_provider import OpenDartProvider
from src.providers.naver_provider import NaverDataProvider
from src.schemas import (
    ManifestDateEntry,
    ManifestSlotEntry,
    MarketSnapshot,
    MoneyFlowSection,
    NarrativeSection,
    OhlcvBar,
    PatternSection,
    PriceLineSpec,
    RankedStockItem,
    SectionWarning,
    SmartMoneySection,
    SnapshotManifest,
    SnapshotMeta,
    StockDetailPayload,
    StockEnrichmentMixin,
    ThemeFlowItem,
    VcpMonitorSection,
)
from src.scrapers.build_theme_dict import load_theme_dictionary
from src.utils.calendar_krx import is_krx_trading_day

logger = logging.getLogger(__name__)
DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TEnriched = TypeVar("TEnriched", bound=StockEnrichmentMixin)


def _enrichment_dict(
    tc: TickerThemeClassification | None,
    fm: TickerFlowMetrics | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if tc is not None:
        display_sector = tc.driver_tag or tc.primary_theme or tc.official_sector
        payload.update(
            {
                "official_sector": tc.official_sector,
                "primary_theme": tc.primary_theme,
                "theme_source": tc.theme_source,
                "driver_tag": tc.driver_tag,
                "driver_evidence": tc.driver_evidence,
                "sector_name": display_sector,
            }
        )
    if fm is not None:
        payload.update(
            {
                "value_slots": fm.value_slots,
                "value_deltas": fm.value_deltas,
                "volume_deltas": fm.volume_deltas,
                "slot_change_pcts": fm.slot_change_pcts,
                "value_accel_ratio": fm.value_accel_ratio,
                "rvol_20d": fm.rvol_20d,
                "rvol_projected": fm.rvol_projected,
            }
        )
    return payload


def _apply_stock_enrichment(
    item: TEnriched,
    code: str,
    theme_map: dict[str, TickerThemeClassification],
    flow_map: dict[str, TickerFlowMetrics],
) -> TEnriched:
    updates = _enrichment_dict(theme_map.get(code), flow_map.get(code))
    # Only pass `sector_name` if the target model defines it (all stock models do)
    if "sector_name" in updates and "sector_name" not in type(item).model_fields:
        updates.pop("sector_name", None)
    return item.model_copy(update=updates)


def _assemble_stock_details(
    funnel_out: UniverseFunnelOutput,
    smart_money: SmartMoneySection,
    pattern_out: PatternScanOutput,
    narrative_out: NarrativeScanOutput,
    ai_briefings: dict[str, list[str]],
    theme_map: dict[str, TickerThemeClassification],
    flow_map: dict[str, TickerFlowMetrics],
    *,
    drawer_bars: int = 160,
) -> dict[str, StockDetailPayload]:
    """Build O(1) lookup detail drawer payloads for all universe & ranking tickers."""
    sm_by_code = {x.code: x for x in smart_money.items}
    details: dict[str, StockDetailPayload] = {}

    for code, bundle in funnel_out.candidates.items():
        q = bundle.base_quote
        ohlcv_bars: list[OhlcvBar] = []
        if not bundle.ohlcv_df.empty:
            for row in bundle.ohlcv_df.tail(drawer_bars).itertuples(index=False):
                ohlcv_bars.append(
                    OhlcvBar(
                        time=str(row.date),
                        open=float(row.open),
                        high=float(row.high),
                        low=float(row.low),
                        close=float(row.close),
                        volume=int(row.volume),
                    )
                )

        tc = theme_map.get(code)
        fm = flow_map.get(code)

        tags: list[str] = []
        if tc and tc.driver_tag:
            tags.append(f"재료:{tc.driver_tag}")
        if bundle.in_trading_value_top:
            tags.append("거래대금 TOP")
        if bundle.in_volume_surge_top:
            tags.append("거래량 급증")
        if fm and (fm.value_accel_ratio or 0.0) >= 1.5:
            tags.append(f"자금가속 {fm.value_accel_ratio:.1f}x")
        if fm and (fm.rvol_20d or 0.0) >= 2.5:
            tags.append(f"RVOL {fm.rvol_20d:.1f}x")
        if bundle.in_leading_sector:
            tags.append("주도테마")
        sm_item = sm_by_code.get(code)
        if sm_item:
            tags.extend(BADGE_KO_LABELS[b] for b in sm_item.badges)
        tags.extend(pattern_out.tags_by_code.get(code, []))
        tags.extend(narrative_out.bullish_tags_by_code.get(code, []))
        for c_tag in narrative_out.caution_tags_by_code.get(code, []):
            tags.append(f"주의:{c_tag}")

        dedup_tags = list(dict.fromkeys(tags))
        ov = bundle.overview
        enrich = _enrichment_dict(tc, fm)
        display_sector = enrich.pop(
            "sector_name",
            q.sector_name or (q.themes[0] if q.themes else ""),
        )

        details[code] = StockDetailPayload(
            code=code,
            name=bundle.name,
            market=bundle.market,
            security_type=q.security_type,
            sector_name=display_sector,
            themes=[r.theme_name for r in tc.belonging_themes] if tc and tc.belonging_themes else q.themes,
            belonging_themes=tc.belonging_themes if tc else [],
            daily_vol_history=fm.daily_vol_history if fm else [],
            price=q.price,
            change=q.change,
            change_pct=q.change_pct,
            volume=q.volume,
            trading_value_100m=q.trading_value_100m,
            market_cap_100m=q.market_cap_100m,
            foreign_hold_pct=q.foreign_hold_pct or (ov.foreign_hold_pct if ov else 0.0),
            per=ov.per if ov else None,
            pbr=ov.pbr if ov else None,
            ohlcv=ohlcv_bars,
            price_lines=pattern_out.price_lines_by_code.get(code, []),
            investor_20d=bundle.investor_trend_20d[-20:],
            signal_tags=dedup_tags,
            pattern_metrics=pattern_out.metrics_by_code.get(code),
            disclosures=bundle.disclosures[:8],
            news=bundle.news[:8],
            ai_briefing=ai_briefings.get(code),
            **enrich,
        )

    # Lightweight drawer fallback entries for ETF/ETN/SPAC rows visible when user unchecks exclusion
    def _ensure_fallback_entry(item: RankedStockItem) -> None:
        if item.code in details:
            return
        tc = theme_map.get(item.code)
        fm = flow_map.get(item.code)
        enrich = _enrichment_dict(tc, fm)
        display_sector = enrich.pop("sector_name", item.sector_name or item.security_type)
        details[item.code] = StockDetailPayload(
            code=item.code,
            name=item.name,
            market=item.market,
            security_type=item.security_type,
            sector_name=display_sector,
            themes=item.themes,
            belonging_themes=tc.belonging_themes if tc else [],
            daily_vol_history=fm.daily_vol_history if fm else [],
            price=item.price,
            change=item.change,
            change_pct=item.change_pct,
            volume=item.volume,
            trading_value_100m=item.trading_value_100m,
            market_cap_100m=item.market_cap_100m,
            foreign_hold_pct=item.foreign_hold_pct,
            signal_tags=[item.security_type],
            **enrich,
        )

    for r_item in (*funnel_out.trading_value_top_all, *funnel_out.volume_surge_top_all):
        _ensure_fallback_entry(r_item)

    return details


def _write_json_atomic(target_path: Path, json_text: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(json_text, encoding="utf-8")
    tmp_path.replace(target_path)


def rebuild_manifest(
    output_dir: Path,
    *,
    latest_date: str,
    latest_slot: SlotCode,
    max_trading_days: int = 20,
    prune_expired: bool = True,
) -> SnapshotManifest:
    """Scan `output_dir/YYYY-MM-DD/{slot}.json`, prune >20d dirs, and write `manifest.json`."""
    all_date_dirs = sorted(
        [p for p in output_dir.iterdir() if p.is_dir() and DATE_DIR_RE.match(p.name)],
        key=lambda p: p.name,
        reverse=True,
    )
    date_dirs = all_date_dirs[:max_trading_days]

    if prune_expired and len(all_date_dirs) > max_trading_days:
        for stale_dir in all_date_dirs[max_trading_days:]:
            shutil.rmtree(stale_dir, ignore_errors=True)
            logger.info(
                "Pruned expired snapshot directory (> %d trading days): %s",
                max_trading_days,
                stale_dir.name,
            )

    date_entries: list[ManifestDateEntry] = []
    for d_dir in date_dirs:
        slot_entries: list[ManifestSlotEntry] = []
        for slot_code in ORDERED_SLOTS:
            s_file = d_dir / f"{slot_code}.json"
            if not s_file.is_file():
                continue
            slot_def = SLOT_DEFINITIONS[slot_code]
            gen_at = ""
            try:
                raw_header = json.loads(s_file.read_text(encoding="utf-8"))
                gen_at = str((raw_header.get("meta") or {}).get("generated_at") or "")
            except Exception:
                gen_at = dt.datetime.now(tz=KST).isoformat(timespec="seconds")

            slot_entries.append(
                ManifestSlotEntry(
                    slot=slot_code,
                    label=slot_def.label,
                    is_market_close=slot_def.is_market_close,
                    generated_at=gen_at,
                    path=f"{d_dir.name}/{slot_code}.json",
                )
            )
        if slot_entries:
            date_entries.append(ManifestDateEntry(date=d_dir.name, slots=slot_entries))

    now_iso = dt.datetime.now(tz=KST).isoformat(timespec="seconds")
    manifest = SnapshotManifest(
        updated_at=now_iso,
        latest_date=latest_date,
        latest_slot=latest_slot,
        latest_path=f"{latest_date}/{latest_slot}.json",
        dates=date_entries,
    )
    _write_json_atomic(
        output_dir / "manifest.json",
        manifest.model_dump_json(indent=2),
    )
    return manifest


def build_snapshot(
    *,
    slot: SlotCode | Literal["auto"] = "auto",
    target_date: dt.date | None = None,
    config: PipelineConfig | None = None,
    provider: DataProvider | None = None,
    force_holiday: bool = False,
    skip_if_exists: bool = False,
) -> MarketSnapshot | None:
    """Run the full 2-stage batch pipeline and persist static JSON outputs.

    Returns `None` when skipped due to a KRX holiday (unless `force_holiday=True`)
    or when `skip_if_exists=True` and `{date}/{slot}.json` already exists.
    """
    t0 = time.perf_counter()
    cfg = config or PipelineConfig()
    now_kst = dt.datetime.now(tz=KST)
    date_obj = target_date or now_kst.date()
    date_str = date_obj.strftime("%Y-%m-%d")

    resolved_slot: SlotCode = (
        resolve_nearest_slot(now_kst.hour, now_kst.minute)
        if slot == "auto"
        else cast(SlotCode, slot)
    )
    slot_def = SLOT_DEFINITIONS[resolved_slot]

    # Fast guard for backup cron runs: skip immediately if slot snapshot already exists
    existing_slot_path = cfg.output_dir / date_str / f"{resolved_slot}.json"
    if skip_if_exists and existing_slot_path.is_file():
        logger.info(
            "Skipping backup build: snapshot %s already exists.",
            existing_slot_path,
        )
        return None

    data_provider = provider or NaverDataProvider(cfg.http)

    # 1. Holiday Guard (prevents overwriting latest.json on holidays)
    http_client = getattr(data_provider, "http", None)
    is_open, cal_reason = is_krx_trading_day(
        date_obj,
        http_client=http_client,
        live_probe=True,
    )
    if not is_open and not force_holiday:
        logger.info("Skipping snapshot build on KRX non-trading day %s: %s", date_str, cal_reason)
        return None

    logger.info(
        "Starting KRX Pulse batch: date=%s slot=%s (%s, close=%s)",
        date_str,
        resolved_slot,
        slot_def.label,
        slot_def.is_market_close,
    )

    warnings: list[SectionWarning] = []
    date_dir = cfg.output_dir / date_str
    prior_snaps = load_prior_same_day_snapshots(date_dir, resolved_slot)
    prior_slot_lookup = build_prior_slot_lookup(prior_snaps)

    # Load cached master theme dictionary + 100% KRX taxonomy master
    theme_dict = load_theme_dictionary(auto_build_if_stale=True, max_age_days=7)
    custom_theme_cfg = load_custom_theme_config()
    taxonomy_master = load_kr_taxonomy_master()

    # 2. Market Pulse
    market_pulse, market_status = data_provider.fetch_market_pulse(
        is_market_close=slot_def.is_market_close
    )

    # 3. Leading Sectors & Full Theme Summary List (3 JSON calls for all 264 themes)
    try:
        sector_res = analyze_sectors(
            data_provider,
            top_k=cfg.funnel.top_sectors_count,
            leaders_per_sector=cfg.funnel.leaders_per_sector,
        )
        all_live_themes = data_provider.fetch_sector_groups("THEME", limit=300)
    except Exception as exc:
        logger.exception("Sector analysis degraded: %s", exc)
        warnings.append(
            SectionWarning(
                section="money_flow.leading_sectors",
                provider=data_provider.provider_name,
                message=f"Sector rotation scan degraded: {exc}",
            )
        )
        sector_res = SectorAnalysisResult()
        all_live_themes = []

    # 4. Two-Stage Candidate Universe Funnel
    funnel_out = build_two_stage_universe(data_provider, sector_res, cfg.funnel)

    # Hydrate full-market (~2,775 KOSPI/KOSDAQ stocks) quote pool for 100% theme_flows coverage
    try:
        import FinanceDataReader as fdr
        from src.utils.filters import classify_security, krw_to_100m

        krx_df = fdr.StockListing("KRX")
        if krx_df is not None and not krx_df.empty:
            chg_col = "ChangesRatio" if "ChangesRatio" in krx_df.columns else "ChagesRatio"
            added_full = 0
            for row in krx_df.itertuples(index=False):
                c = str(getattr(row, "Code", "")).strip()
                nm = str(getattr(row, "Name", "")).strip()
                mk_raw = str(getattr(row, "Market", "")).strip().upper()
                if not c or c in funnel_out.all_quotes_by_code:
                    continue
                if mk_raw not in ("KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"):
                    continue
                sec_t, is_excl = classify_security(c, nm)
                if is_excl:
                    continue
                mk_typed: Literal["KOSPI", "KOSDAQ"] = "KOSPI" if mk_raw == "KOSPI" else "KOSDAQ"
                funnel_out.all_quotes_by_code[c] = RankedStockItem(
                    code=c,
                    name=nm,
                    market=mk_typed,
                    security_type=sec_t,
                    is_etf_etn_spac=False,
                    price=float(getattr(row, "Close", 0) or 0),
                    change=float(getattr(row, "Changes", 0) or 0),
                    change_pct=round(float(getattr(row, chg_col, 0) or 0), 2)
                    if hasattr(row, chg_col)
                    else 0.0,
                    volume=int(getattr(row, "Volume", 0) or 0),
                    trading_value_100m=krw_to_100m(float(getattr(row, "Amount", 0) or 0)),
                    market_cap_100m=krw_to_100m(float(getattr(row, "Marcap", 0) or 0)),
                )
                added_full += 1
            logger.info(
                "Hydrated full-market quote pool for theme aggregation: %d total KRX quotes (+%d from FDR)",
                len(funnel_out.all_quotes_by_code),
                added_full,
            )
    except Exception as exc:
        logger.warning("Full-market FDR quote hydration skipped (%s); using Stage 1 quotes.", exc)

    # Merge top sector constituent quotes into `all_quotes_by_code` for thorough theme flow totals
    for member in sector_res.constituent_pool:
        if member.code not in funnel_out.all_quotes_by_code and not member.is_etf_etn_spac:
            funnel_out.all_quotes_by_code[member.code] = RankedStockItem(
                code=member.code,
                name=member.name,
                market=member.market,
                price=member.price,
                change=0.0,
                change_pct=member.change_pct,
                volume=member.volume,
                trading_value_100m=member.trading_value_100m,
            )

    # 5. Compute Snapshot-wide Theme Heat Scores & Money Flow Deltas (`theme_flows[]`)
    prior_theme_flows: list[ThemeFlowItem] | None = (
        prior_snaps[-1].theme_flows if (prior_snaps and prior_snaps[-1].theme_flows) else None
    )
    immediate_prior_vals: dict[str, float] | None = None
    if prior_snaps and not prior_theme_flows:
        prev_slot_code = prior_snaps[-1].meta.slot
        if prev_slot_code in prior_slot_lookup:
            immediate_prior_vals = prior_slot_lookup[prev_slot_code][0]

    top_theme_flows, all_theme_score_map = compute_theme_flows(
        all_live_themes,
        theme_dict,
        funnel_out.all_quotes_by_code,
        prior_theme_flows=prior_theme_flows,
        prior_quote_values=immediate_prior_vals,
        custom_cfg=custom_theme_cfg,
        top_flow_limit=36,
    )
    hot_theme_names = {tf.theme_name for tf in top_theme_flows[:12]}

    # 6. Intraday 4-Slot Value/Volume Deltas, RVOL & Dynamic Theme/Driver Attribution
    flow_metrics_by_code: dict[str, TickerFlowMetrics] = {}
    theme_class_by_code: dict[str, TickerThemeClassification] = {}

    for code, bundle in funnel_out.candidates.items():
        q = bundle.base_quote
        fm = compute_ticker_flow_metrics(
            code,
            current_slot=resolved_slot,
            current_value_100m=q.trading_value_100m,
            current_volume=q.volume,
            current_change_pct=q.change_pct,
            prev_day_volume=q.prev_volume,
            ohlcv_df=bundle.ohlcv_df,
            trading_date=date_str,
            prior_slot_maps=prior_slot_lookup,
        )
        flow_metrics_by_code[code] = fm

        tc = classify_ticker_theme(
            code,
            change_pct=q.change_pct,
            rvol_20d=fm.rvol_20d,
            rvol_projected=fm.rvol_projected,
            fallback_sector=q.sector_name,
            fallback_themes=q.themes,
            news=bundle.news,
            disclosures=bundle.disclosures,
            theme_dict=theme_dict,
            theme_score_map=all_theme_score_map,
            custom_cfg=custom_theme_cfg,
            taxonomy_master=taxonomy_master,
        )
        theme_class_by_code[code] = tc
        bundle.base_quote = _apply_stock_enrichment(
            q, code, theme_class_by_code, flow_metrics_by_code
        )
        if tc.primary_theme in hot_theme_names or tc.driver_tag:
            bundle.in_leading_sector = True

    # Also compute theme & flow metrics for non-candidate rows in Tab 1 tables (e.g., ETFs or rank 40~60)
    for r_item in (*funnel_out.trading_value_top_all, *funnel_out.volume_surge_top_all):
        if r_item.code not in flow_metrics_by_code:
            flow_metrics_by_code[r_item.code] = compute_ticker_flow_metrics(
                r_item.code,
                current_slot=resolved_slot,
                current_value_100m=r_item.trading_value_100m,
                current_volume=r_item.volume,
                current_change_pct=r_item.change_pct,
                prev_day_volume=r_item.prev_volume,
                trading_date=date_str,
                prior_slot_maps=prior_slot_lookup,
            )
        if r_item.code not in theme_class_by_code:
            fm_r = flow_metrics_by_code[r_item.code]
            theme_class_by_code[r_item.code] = classify_ticker_theme(
                r_item.code,
                change_pct=r_item.change_pct,
                rvol_20d=fm_r.rvol_20d,
                rvol_projected=fm_r.rvol_projected,
                fallback_sector=r_item.sector_name or r_item.security_type,
                fallback_themes=r_item.themes,
                theme_dict=theme_dict,
                theme_score_map=all_theme_score_map,
                custom_cfg=custom_theme_cfg,
                taxonomy_master=taxonomy_master,
            )

    funnel_out.trading_value_top_all = [
        _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
        for x in funnel_out.trading_value_top_all
    ]
    funnel_out.volume_surge_top_all = [
        _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
        for x in funnel_out.volume_surge_top_all
    ]

    # 7. Smart Money (4-badge scanner + 20d cumulative trend)
    try:
        smart_money = analyze_smart_money(
            funnel_out.candidates,
            trading_date=date_str,
            is_market_close=slot_def.is_market_close,
        )
        smart_money = smart_money.model_copy(
            update={
                "items": [
                    _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
                    for x in smart_money.items
                ]
            }
        )
    except Exception as exc:
        logger.exception("Smart money scan degraded: %s", exc)
        warnings.append(
            SectionWarning(
                section="smart_money",
                provider=data_provider.provider_name,
                message=f"Smart money analysis degraded: {exc}",
            )
        )
        smart_money = SmartMoneySection(is_provisional=not slot_def.is_market_close)

    # 8. Technical Pattern Engine (Intraday Breakout vs EOD Full VCP/Breakout/Base)
    try:
        pattern_out = analyze_patterns(
            funnel_out.candidates,
            trading_date=date_str,
            slot=resolved_slot,
            is_market_close=slot_def.is_market_close,
        )
        pattern_out.section = pattern_out.section.model_copy(
            update={
                "vcp_candidates": [
                    _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
                    for x in pattern_out.section.vcp_candidates
                ],
                "breakout_candidates": [
                    _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
                    for x in pattern_out.section.breakout_candidates
                ],
                "base_candidates": [
                    _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
                    for x in pattern_out.section.base_candidates
                ],
            }
        )
    except Exception as exc:
        logger.exception("Pattern scan degraded: %s", exc)
        warnings.append(
            SectionWarning(
                section="patterns",
                provider="pattern_engine",
                message=f"Pattern scanner degraded: {exc}",
            )
        )
        pattern_out = PatternScanOutput(
            section=PatternSection(
                scan_mode="FULL_EOD" if slot_def.is_market_close else "INTRADAY_BREAKOUT"
            )
        )

    # 9. Disclosures & Top 5 News Narratives
    dart_provider = OpenDartProvider(api_key=cfg.dart_api_key, http_config=cfg.http)
    try:
        narrative_out = analyze_narrative_and_catalysts(
            funnel_out.candidates,
            sector_res,
            trading_date=date_str,
            dart_provider=dart_provider,
        )
    except Exception as exc:
        logger.exception("Narrative scan degraded: %s", exc)
        warnings.append(
            SectionWarning(
                section="narrative",
                provider="narrative_engine",
                message=f"Narrative & disclosure scan degraded: {exc}",
            )
        )
        narrative_out = NarrativeScanOutput(section=NarrativeSection())

    # 10. Confluence Radar (2+ simultaneous pillars) + Optional Gemini 3-line Briefing
    confluence_raw = [
        _apply_stock_enrichment(x, x.code, theme_class_by_code, flow_metrics_by_code)
        for x in build_confluence_radar(
            funnel_out.candidates,
            sector_res,
            smart_money,
            pattern_out,
            narrative_out,
        )
    ]

    ai_briefings: dict[str, list[str]] = {}
    if slot_def.is_market_close and cfg.gemini_api_key:
        ai_briefings = generate_optional_gemini_briefings(
            confluence_raw,
            funnel_out.candidates,
            api_key=cfg.gemini_api_key,
            max_stocks=10,
        )
        if ai_briefings:
            confluence_raw = [
                item.model_copy(update={"summary_3line": ai_briefings.get(item.code)})
                if item.code in ai_briefings
                else item
                for item in confluence_raw
            ]

    # 11. Slot-over-Slot Delta Tracking
    (
        tv_with_delta,
        vs_with_delta,
        sec_with_delta,
        sm_with_delta,
        conf_with_delta,
        prev_slot,
    ) = apply_intraday_deltas(
        trading_value_top=funnel_out.trading_value_top_all,
        volume_surge_top=funnel_out.volume_surge_top_all,
        leading_sectors=sector_res.leading_sectors,
        smart_money_items=smart_money.items,
        confluence_items=confluence_raw,
        prior_snapshots=prior_snaps,
    )

    # 11.5. Notable Money-Flow Rolling Pool + 3-Track VCP Monitor
    try:
        vcp_pool = update_and_persist_notable_pool(
            cfg.output_dir,
            date_str,
            funnel_out,
            sector_res,
            smart_money,
            confluence_raw,
        )
        backfill_quiet_pool_candidates(
            vcp_pool,
            funnel_out,
            data_provider,
            ohlcv_bars=cfg.funnel.ohlcv_lookback_bars,
        )
        vcp_monitor = analyze_vcp_monitor(
            vcp_pool,
            funnel_out.candidates,
            trading_date=date_str,
            slot=resolved_slot,
        )
    except Exception as exc:
        logger.exception("VCP monitor scan degraded: %s", exc)
        warnings.append(
            SectionWarning(
                section="vcp_monitor",
                provider="vcp_monitor_engine",
                message=f"VCP monitor degraded: {exc}",
            )
        )
        vcp_monitor = VcpMonitorSection()

    # 12. Slide-over Detail Drawer Bundles
    stock_details = _assemble_stock_details(
        funnel_out,
        smart_money,
        pattern_out,
        narrative_out,
        ai_briefings,
        theme_class_by_code,
        flow_metrics_by_code,
        drawer_bars=cfg.funnel.drawer_ohlcv_bars,
    )
    for v_item in vcp_monitor.items:
        det = stock_details.get(v_item.code)
        if det and not det.price_lines:
            det.price_lines = [
                PriceLineSpec(price=v_item.pivot_price, label="VCP Pivot", kind="PIVOT"),
                PriceLineSpec(price=v_item.stop_price, label="VCP Stop", kind="STOP"),
            ]

    warnings.extend(data_provider.drain_warnings())
    warnings.extend(dart_provider.warnings)
    elapsed_sec = round(time.perf_counter() - t0, 2)

    snapshot = MarketSnapshot(
        meta=SnapshotMeta(
            date=date_str,
            slot=resolved_slot,
            slot_label=slot_def.label,
            is_market_close=slot_def.is_market_close,
            market_status="CLOSE" if slot_def.is_market_close and market_status == "CLOSE" else market_status,
            generated_at=dt.datetime.now(tz=KST).isoformat(timespec="seconds"),
            previous_slot=prev_slot,
            universe_size=len(funnel_out.candidates),
            elapsed_sec=elapsed_sec,
            warnings=warnings,
        ),
        market_pulse=market_pulse,
        theme_flows=top_theme_flows,
        confluence_radar=conf_with_delta,
        money_flow=MoneyFlowSection(
            trading_value_top=tv_with_delta,
            volume_surge_top=vs_with_delta,
            leading_sectors=sec_with_delta,
        ),
        smart_money=smart_money.model_copy(update={"items": sm_with_delta}),
        patterns=pattern_out.section,
        narrative=narrative_out.section,
        vcp_monitor=vcp_monitor,
        stock_details=stock_details,
    )

    # 13. Persist `{slot}.json`, `latest.json`, and `manifest.json`
    serialized = snapshot.model_dump_json()
    slot_path = date_dir / f"{resolved_slot}.json"
    latest_path = cfg.output_dir / "latest.json"

    _write_json_atomic(slot_path, serialized)
    _write_json_atomic(latest_path, serialized)
    manifest = rebuild_manifest(
        cfg.output_dir,
        latest_date=date_str,
        latest_slot=resolved_slot,
        max_trading_days=cfg.funnel.manifest_max_trading_days,
    )

    logger.info(
        "Snapshot saved in %.2fs -> %s (universe=%d, themes=%d, confluence=%d, vcp=%d, breakout=%d, base=%d, manifest_days=%d)",
        elapsed_sec,
        slot_path,
        snapshot.meta.universe_size,
        len(snapshot.theme_flows),
        len(snapshot.confluence_radar),
        len(snapshot.patterns.vcp_candidates),
        len(snapshot.patterns.breakout_candidates),
        len(snapshot.patterns.base_candidates),
        len(manifest.dates),
    )
    return snapshot


def _parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KRX Pulse — Snapshot & Trading Signal Batch Builder"
    )
    parser.add_argument(
        "--slot",
        default="auto",
        choices=["auto", *ORDERED_SLOTS],
        help="Execution time slot in KST (1000, 1200, 1400, 1600, or auto)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Override trading date in YYYY-MM-DD (defaults to current KST date)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Override output directory (defaults to web/public/data)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run even if target date is detected as a KRX market holiday",
    )
    parser.add_argument(
        "--skip-if-exists",
        action="store_true",
        help="Exit cleanly without rebuilding if target date/slot JSON already exists",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_cli_args()
    target_d = dt.date.fromisoformat(args.date) if args.date else None
    cfg = (
        PipelineConfig(output_dir=Path(args.output_dir).resolve())
        if args.output_dir
        else PipelineConfig()
    )
    snap = build_snapshot(
        slot=args.slot,
        target_date=target_d,
        config=cfg,
        force_holiday=args.force,
        skip_if_exists=args.skip_if_exists,
    )
    if snap is None:
        print("Skipped snapshot generation cleanly (holiday or slot already exists).")
    else:
        print(
            f"Generated {snap.meta.date}/{snap.meta.slot}.json & latest.json "
            f"in {snap.meta.elapsed_sec:.2f}s (universe={snap.meta.universe_size}, "
            f"themes={len(snap.theme_flows)}, confluence={len(snap.confluence_radar)})"
        )


if __name__ == "__main__":
    main()
