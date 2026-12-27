"""CLI Orchestrator for `kr-stock-taxonomy` (`python -m src.main`)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from src.exporter import export_all_artifacts
from src.layer1_universe import collect_krx_universe
from src.layer2_market_themes import collect_market_themes
from src.layer3_dart_llm_audit import run_dart_and_llm_audit
from src.normalizer import (
    build_normalized_master,
    load_manual_overrides,
    load_taxonomy_rules,
)
from src.validator import validate_master_taxonomy

logger = logging.getLogger(__name__)
PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def _load_previous_master(master_json_path: Path) -> dict[str, dict[str, Any]]:
    if not master_json_path.is_file():
        return {}
    try:
        payload = json.loads(master_json_path.read_text(encoding="utf-8"))
        stocks = payload.get("stocks")
        return stocks if isinstance(stocks, dict) else {}
    except Exception as exc:
        logger.warning("Could not read previous master %s (%s)", master_json_path, exc)
        return {}


def run_pipeline(
    *,
    root_dir: Path = PACKAGE_ROOT,
    include_konex: bool = False,
    include_preferred: bool = False,
    skip_wics: bool = False,
    skip_etf: bool = False,
    skip_dart: bool = False,
    skip_llm: bool = False,
    allow_drop: bool = False,
    dry_run: bool = False,
) -> int:
    """Execute Layers 1 -> 2 -> 3 -> Normalizer -> Validator -> Exporter."""
    t0 = time.perf_counter()
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"

    rules = load_taxonomy_rules(config_dir / "tag_taxonomy.yaml")
    overrides = load_manual_overrides(config_dir / "manual_overrides.yaml")
    previous_master = _load_previous_master(data_dir / "kr_taxonomy_master.json")

    # Layer 1: KRX 100% Common Stock Universe + WICS + Naver Official Industry
    universe = collect_krx_universe(
        include_konex=include_konex,
        include_preferred=include_preferred,
        skip_wics=skip_wics,
    )

    # Layer 2: All 264 Naver Themes + Domestic Theme ETF PDF Reverse-Mapping
    layer2 = collect_market_themes(rules.theme_etf_map, skip_etf=skip_etf)

    # Layer 3: DART Business-Change Disclosures + Shell-Sector & Optional LLM Audit
    layer3 = run_dart_and_llm_audit(
        universe,
        layer2.naver_themes_by_code,
        shell_sectors=rules.shell_sectors,
        canonical_tag_list=list(rules.canonical_tags.keys()),
        previous_codes=set(previous_master.keys()),
        manual_override_codes=set(overrides.keys()),
        etf_codes=set(layer2.etf_tags_by_code.keys()),
        skip_dart=skip_dart,
        skip_llm=skip_llm,
    )

    # Normalizer + Non-destructive Manual Overrides Merge
    master = build_normalized_master(universe, layer2, layer3, rules, overrides)

    # Validator: Schema Integrity & Drop Protection
    report = validate_master_taxonomy(
        master,
        previous_master=previous_master,
        allow_drop=allow_drop,
    )
    for w in report.warnings:
        logger.warning("Validation warning: %s", w)
    if not report.ok:
        for err in report.errors:
            logger.error("Validation error: %s", err)
        return 1

    if dry_run:
        logger.info(
            "Dry-run validated %d stocks cleanly in %.2fs (no files written).",
            report.total_stocks,
            time.perf_counter() - t0,
        )
        return 0

    export_all_artifacts(
        data_dir,
        master=master,
        previous_master=previous_master,
        layer3=layer3,
        validation=report,
        taxonomy_version=rules.version,
    )
    logger.info(
        "kr-stock-taxonomy completed in %.2fs (%d stocks, missing_sector=%.2f%%, untagged=%.2f%%)",
        time.perf_counter() - t0,
        report.total_stocks,
        report.missing_sector_ratio * 100,
        report.untagged_ratio * 100,
    )
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="kr-stock-taxonomy — 100% KRX Universe & Normalized Hashtag Pipeline"
    )
    parser.add_argument("--include-konex", action="store_true", help="Include KONEX stocks")
    parser.add_argument("--include-preferred", action="store_true", help="Include preferred shares")
    parser.add_argument("--skip-wics", action="store_true", help="Skip WiseIndex WICS API")
    parser.add_argument("--skip-etf", action="store_true", help="Skip pykrx ETF PDF reverse-mapping")
    parser.add_argument("--skip-dart", action="store_true", help="Skip OpenDART filing audit")
    parser.add_argument("--skip-llm", action="store_true", help="Skip optional Gemini LLM audit")
    parser.add_argument("--allow-drop", action="store_true", help="Bypass sudden-drop validator guard")
    parser.add_argument("--dry-run", action="store_true", help="Validate without overwriting data/")
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_args()
    rc = run_pipeline(
        include_konex=args.include_konex,
        include_preferred=args.include_preferred,
        skip_wics=args.skip_wics,
        skip_etf=args.skip_etf,
        skip_dart=args.skip_dart,
        skip_llm=args.skip_llm,
        allow_drop=args.allow_drop,
        dry_run=args.dry_run,
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
