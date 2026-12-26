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
import time
from pathlib import Path
from typing import Literal, cast

from src.analyzers.confluence import BADGE_KO_LABELS, build_confluence_radar
from src.analyzers.delta import apply_intraday_deltas, load_prior_same_day_snapshots
from src.analyzers.narrative import (
    NarrativeScanOutput,
    analyze_narrative_and_catalysts,
    generate_optional_gemini_briefings,
)
from src.analyzers.patterns import PatternScanOutput, analyze_patterns
from src.analyzers.sectors import SectorAnalysisResult, analyze_sectors
from src.analyzers.smart_money import analyze_smart_money
from src.analyzers.universe import CandidateStockBundle, UniverseFunnelOutput, build_two_stage_universe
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
    OhlcvBar,
    RankedStockItem,
    SectionWarning,
    SmartMoneySection,
    SnapshotManifest,
    SnapshotMeta,
    StockDetailPayload,
)
from src.utils.calendar_krx import is_krx_trading_day

logger = logging.getLogger(__name__)
DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _assemble_stock_details(
    funnel_out: UniverseFunnelOutput,
    smart_money: SmartMoneySection,
    pattern_out: PatternScanOutput,
    narrative_out: NarrativeScanOutput,
    ai_briefings: dict[str, list[str]],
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

        tags: list[str] = []
        if bundle.in_trading_value_top:
            tags.append("거래대금 TOP")
        if bundle.in_volume_surge_top:
            tags.append("거래량 급증")
        if bundle.in_leading_sector:
            tags.append("주도섹터")
        sm_item = sm_by_code.get(code)
        if sm_item:
            tags.extend(BADGE_KO_LABELS[b] for b in sm_item.badges)
        tags.extend(pattern_out.tags_by_code.get(code, []))
        tags.extend(narrative_out.bullish_tags_by_code.get(code, []))
        for c_tag in narrative_out.caution_tags_by_code.get(code, []):
            tags.append(f"주의:{c_tag}")

        dedup_tags = list(dict.fromkeys(tags))
        ov = bundle.overview

        details[code] = StockDetailPayload(
            code=code,
            name=bundle.name,
            market=bundle.market,
            security_type=q.security_type,
            sector_name=q.sector_name or (q.themes[0] if q.themes else ""),
            themes=q.themes,
            price=q.price,
            change=q.change,
            change_pct=q.change_pct,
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
        )

    # Lightweight drawer fallback entries for ETF/ETN/SPAC rows visible when user unchecks exclusion
    def _ensure_fallback_entry(item: RankedStockItem) -> None:
        if item.code in details:
            return
        details[item.code] = StockDetailPayload(
            code=item.code,
            name=item.name,
            market=item.market,
            security_type=item.security_type,
            sector_name=item.sector_name or item.security_type,
            themes=item.themes,
            price=item.price,
            change=item.change,
            change_pct=item.change_pct,
            trading_value_100m=item.trading_value_100m,
            market_cap_100m=item.market_cap_100m,
            foreign_hold_pct=item.foreign_hold_pct,
            signal_tags=[item.security_type],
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
    import shutil

    all_date_dirs = sorted(
        [p for p in output_dir.iterdir() if p.is_dir() and DATE_DIR_RE.match(p.name)],
        key=lambda p: p.name,
        reverse=True,
    )
    date_dirs = all_date_dirs[:max_trading_days]

    if prune_expired and len(all_date_dirs) > max_trading_days:
        for stale_dir in all_date_dirs[max_trading_days:]:
            shutil.rmtree(stale_dir, ignore_errors=True)
            logger.info("Pruned expired snapshot directory (> %d trading days): %s", max_trading_days, stale_dir.name)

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
) -> MarketSnapshot | None:
    """Run the full 2-stage batch pipeline and persist static JSON outputs.

    Returns `None` when skipped due to a KRX holiday (unless `force_holiday=True`).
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

    # 2. Market Pulse
    market_pulse, market_status = data_provider.fetch_market_pulse(
        is_market_close=slot_def.is_market_close
    )

    # 3. Leading Sectors & Money Flow Score
    try:
        sector_res = analyze_sectors(
            data_provider,
            top_k=cfg.funnel.top_sectors_count,
            leaders_per_sector=cfg.funnel.leaders_per_sector,
        )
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

    # 4. Two-Stage Candidate Universe Funnel
    funnel_out = build_two_stage_universe(data_provider, sector_res, cfg.funnel)

    # 5. Smart Money (4-badge scanner + 20d cumulative trend)
    try:
        smart_money = analyze_smart_money(
            funnel_out.candidates,
            trading_date=date_str,
            is_market_close=slot_def.is_market_close,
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

    # 6. Technical Pattern Engine (Intraday Breakout vs EOD Full VCP/Breakout/Base)
    try:
        pattern_out = analyze_patterns(
            funnel_out.candidates,
            trading_date=date_str,
            slot=resolved_slot,
            is_market_close=slot_def.is_market_close,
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
        from src.schemas import PatternSection

        pattern_out = PatternScanOutput(
            section=PatternSection(
                scan_mode="FULL_EOD" if slot_def.is_market_close else "INTRADAY_BREAKOUT"
            )
        )

    # 7. Disclosures & Top 5 News Narratives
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
        from src.schemas import NarrativeSection

        narrative_out = NarrativeScanOutput(section=NarrativeSection())

    # 8. Confluence Radar (2+ simultaneous pillars) + Optional Gemini 3-line Briefing
    confluence_raw = build_confluence_radar(
        funnel_out.candidates,
        sector_res,
        smart_money,
        pattern_out,
        narrative_out,
    )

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

    # 9. Slot-over-Slot Delta Tracking
    date_dir = cfg.output_dir / date_str
    prior_snaps = load_prior_same_day_snapshots(date_dir, resolved_slot)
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

    # 10. Slide-over Detail Drawer Bundles
    stock_details = _assemble_stock_details(
        funnel_out,
        smart_money,
        pattern_out,
        narrative_out,
        ai_briefings,
        drawer_bars=cfg.funnel.drawer_ohlcv_bars,
    )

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
        confluence_radar=conf_with_delta,
        money_flow=MoneyFlowSection(
            trading_value_top=tv_with_delta,
            volume_surge_top=vs_with_delta,
            leading_sectors=sec_with_delta,
        ),
        smart_money=smart_money.model_copy(update={"items": sm_with_delta}),
        patterns=pattern_out.section,
        narrative=narrative_out.section,
        stock_details=stock_details,
    )

    # 11. Persist `{slot}.json`, `latest.json`, and `manifest.json`
    # Compact serialization cuts file size by ~65% (~2.4MB raw / ~400KB gzipped) for instant mobile loads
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
        "Snapshot saved in %.2fs -> %s (universe=%d, confluence=%d, vcp=%d, breakout=%d, base=%d, manifest_days=%d)",
        elapsed_sec,
        slot_path,
        snapshot.meta.universe_size,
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
    )
    if snap is None:
        print("KRX market holiday detected — skipped snapshot generation cleanly.")
    else:
        print(
            f"Generated {snap.meta.date}/{snap.meta.slot}.json & latest.json "
            f"in {snap.meta.elapsed_sec:.2f}s (universe={snap.meta.universe_size}, "
            f"confluence={len(snap.confluence_radar)})"
        )


if __name__ == "__main__":
    main()
