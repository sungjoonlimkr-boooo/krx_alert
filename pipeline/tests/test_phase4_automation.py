"""Phase 4 verification tests: 20-day snapshot pruning, GitHub Actions YAML & Vercel JSON config."""

from __future__ import annotations

import json
from pathlib import Path

from src.builder import rebuild_manifest
from src.config import REPO_ROOT


def test_manifest_prunes_beyond_20_trading_days(tmp_path: Path) -> None:
    # Create 23 trading date folders with valid slot files
    all_dates = [f"2026-11-{day:02d}" for day in range(1, 24)]
    for d in all_dates:
        slot_file = tmp_path / d / "1600.json"
        slot_file.parent.mkdir(parents=True, exist_ok=True)
        slot_file.write_text(
            json.dumps({"meta": {"generated_at": f"{d}T16:00:05+09:00"}}),
            encoding="utf-8",
        )

    manifest = rebuild_manifest(
        tmp_path,
        latest_date="2026-11-23",
        latest_slot="1600",
        max_trading_days=20,
        prune_expired=True,
    )

    assert len(manifest.dates) == 20
    assert manifest.dates[0].date == "2026-11-23"
    assert manifest.dates[-1].date == "2026-11-04"

    # Oldest 3 directories (01, 02, 03) must be pruned from disk
    remaining_dirs = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert len(remaining_dirs) == 20
    assert "2026-11-01" not in remaining_dirs
    assert "2026-11-03" not in remaining_dirs
    assert "2026-11-04" in remaining_dirs


def test_deployment_and_workflow_configs_exist_and_valid() -> None:
    snapshot_wf = REPO_ROOT / ".github" / "workflows" / "snapshot.yml"
    pages_wf = REPO_ROOT / ".github" / "workflows" / "deploy-pages.yml"
    vercel_cfg = REPO_ROOT / "vercel.json"
    pwa_manifest = REPO_ROOT / "web" / "public" / "manifest.webmanifest"

    assert snapshot_wf.is_file()
    assert pages_wf.is_file()
    assert vercel_cfg.is_file()
    assert pwa_manifest.is_file()

    snap_txt = snapshot_wf.read_text(encoding="utf-8")
    assert 'cron: "7 1 * * 1-5"' in snap_txt
    assert 'cron: "11 7 * * 1-5"' in snap_txt
    assert "--skip-if-exists" in snap_txt
    assert "workflow_dispatch:" in snap_txt
    assert "contents: write" in snap_txt
    assert "python -m src.builder" in snap_txt

    pages_txt = pages_wf.read_text(encoding="utf-8")
    assert 'workflows: ["KRX Pulse Snapshot Batch"]' in pages_txt
    assert "actions/deploy-pages@v4" in pages_txt

    v_json = json.loads(vercel_cfg.read_text(encoding="utf-8"))
    assert v_json["outputDirectory"] == "web/dist"

    pwa_json = json.loads(pwa_manifest.read_text(encoding="utf-8"))
    assert pwa_json["display"] == "standalone"

    refresh_wf = REPO_ROOT / ".github" / "workflows" / "refresh-theme-dict.yml"
    custom_themes = REPO_ROOT / "config" / "custom_themes.json"
    theme_dict_file = REPO_ROOT / "data" / "meta" / "theme_dictionary.json"

    assert refresh_wf.is_file()
    assert 'cron: "17 13 * * 0"' in refresh_wf.read_text(encoding="utf-8")
    assert custom_themes.is_file()
    ct_json = json.loads(custom_themes.read_text(encoding="utf-8"))
    assert "ticker_overrides" in ct_json
    assert "noise_themes" in ct_json
    assert "driver_keywords" in ct_json
    assert theme_dict_file.is_file()
