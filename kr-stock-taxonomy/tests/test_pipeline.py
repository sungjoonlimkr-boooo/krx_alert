"""Unit tests for kr-stock-taxonomy: merge priority, manual override preservation, normalization, and drop validation."""

from __future__ import annotations

from pathlib import Path

from src.exporter import build_tag_inverted_index, compute_diff_summary, export_all_artifacts
from src.layer1_universe import UniverseRecord
from src.layer2_market_themes import Layer2ThemeSignals
from src.layer3_dart_llm_audit import Layer3AuditOutput
from src.normalizer import (
    build_normalized_master,
    load_manual_overrides,
    load_taxonomy_rules,
    normalize_single_tag,
)
from src.validator import validate_master_taxonomy

TAXONOMY_ROOT = Path(__file__).resolve().parents[1]


def test_alias_normalization_and_noise_filtering() -> None:
    rules = load_taxonomy_rules(TAXONOMY_ROOT / "config" / "tag_taxonomy.yaml")

    assert normalize_single_tag("HBM(고대역폭메모리)", rules) == "#AI반도체"
    assert normalize_single_tag("스페이스X(SpaceX)", rules) == "#방산·우주항공"
    assert normalize_single_tag("피지컬 AI/휴머노이드 로봇", rules) == "#휴머노이드·로봇"
    # Noise tags must be filtered out
    assert normalize_single_tag("고배당", rules) is None
    assert normalize_single_tag("지주사", rules) is None
    assert normalize_single_tag("S7(삼성전자/SK하이닉스 등)", rules) is None


def test_manual_override_priority_and_preservation(tmp_path: Path) -> None:
    rules = load_taxonomy_rules(TAXONOMY_ROOT / "config" / "tag_taxonomy.yaml")

    override_yaml = tmp_path / "manual_overrides.yaml"
    original_yaml_text = (
        "overrides:\n"
        '  "027360":\n'
        '    pin_primary_tag: "#방산·우주항공"\n'
        "    add_tags:\n"
        '      - "#방산·우주항공"\n'
        '      - "#생성형AI·SW"\n'
        "    remove_tags:\n"
        '      - "#엔터·게임·콘텐츠"\n'
        '    note: "스페이스X 초기 지분 핵심주"\n'
        '  "999999":\n'
        '    lock_tags: true\n'
        '    override_sector: "AI반도체"\n'
        "    add_tags:\n"
        '      - "#AI반도체"\n'
        '    note: "잠금 테스트"\n'
    )
    override_yaml.write_text(original_yaml_text, encoding="utf-8")
    overrides = load_manual_overrides(override_yaml)

    universe = {
        "027360": UniverseRecord(
            code="027360",
            name="아주IB투자",
            market="KOSDAQ",
            wics_sector="금융",
            wics_industry_group="다각화된금융",
            naver_industry="창업투자",
            market_cap_100m=6100.0,
        ),
        "999999": UniverseRecord(
            code="999999",
            name="테스트잠금",
            market="KOSPI",
            wics_sector="기타",
            wics_industry_group="기타",
            market_cap_100m=1200.0,
        ),
    }
    layer2 = Layer2ThemeSignals(
        naver_themes_by_code={
            "027360": ["창투사", "야놀자(Yanolja)"],
            "999999": ["2차전지", "화장품"],
        },
        etf_tags_by_code={"027360": ["#밸류업·금융"]},
    )
    master = build_normalized_master(universe, layer2, Layer3AuditOutput(), rules, overrides)

    # 027360: pinned primary tag, removed #엔터·게임·콘텐츠 (mapped from 야놀자), kept note, flagged shell sector
    rec_ajou = master["027360"]
    assert rec_ajou["primary_tag"] == "#방산·우주항공"
    assert rec_ajou["tags"][0] == "#방산·우주항공"
    assert "#생성형AI·SW" in rec_ajou["tags"]
    assert "#엔터·게임·콘텐츠" not in rec_ajou["tags"]
    assert rec_ajou["is_shell_sector"] is True
    assert rec_ajou["has_manual_override"] is True
    assert rec_ajou["manual_note"] == "스페이스X 초기 지분 핵심주"

    # 999999: lock_tags=True discards auto tags (#2차전지·ESS, #K뷰티·화장품) & overrides sector
    rec_locked = master["999999"]
    assert rec_locked["tags"] == ["#AI반도체"]
    assert rec_locked["wics_sector"] == "AI반도체"

    # Non-destructive check: manual_overrides.yaml file content untouched
    assert override_yaml.read_text(encoding="utf-8") == original_yaml_text


def test_validator_drop_guard_and_exporter(tmp_path: Path) -> None:
    prev_master = {
        f"{i:06d}": {
            "code": f"{i:06d}",
            "name": f"종목{i}",
            "market": "KOSPI",
            "wics_sector": "IT",
            "wics_industry_group": "반도체",
            "primary_tag": "#AI반도체",
            "tags": ["#AI반도체"],
            "market_cap_100m": 1000.0,
        }
        for i in range(1, 21)
    }
    # Simulate 25% sudden drop (20 -> 15) => validator must fail when allow_drop=False
    curr_dropped = {k: v for i, (k, v) in enumerate(prev_master.items()) if i < 15}
    bad_report = validate_master_taxonomy(
        curr_dropped,
        previous_master=prev_master,
        min_expected_stocks=10,
        max_drop_ratio=0.10,
        allow_drop=False,
    )
    assert bad_report.ok is False
    assert any("Sudden universe drop" in e for e in bad_report.errors)

    # Normal export & inverted index & changelog diff
    curr_ok = dict(prev_master)
    curr_ok["000021"] = {
        "code": "000021",
        "name": "신규상장주",
        "market": "KOSDAQ",
        "wics_sector": "건강관리",
        "wics_industry_group": "제약과생물공학",
        "primary_tag": "#바이오·신약",
        "tags": ["#바이오·신약"],
        "market_cap_100m": 3200.0,
    }
    ok_report = validate_master_taxonomy(
        curr_ok, previous_master=prev_master, min_expected_stocks=10
    )
    assert ok_report.ok is True

    inv = build_tag_inverted_index(curr_ok)
    assert inv["#바이오·신약"]["count"] == 1
    assert inv["#AI반도체"]["count"] == 20

    diff = compute_diff_summary(prev_master, curr_ok)
    assert len(diff["added"]) == 1 and diff["added"][0]["code"] == "000021"

    paths = export_all_artifacts(
        tmp_path,
        master=curr_ok,
        previous_master=prev_master,
        layer3=Layer3AuditOutput(),
        validation=ok_report,
    )
    for p in paths.values():
        assert p.is_file()
    assert "신규상장주(000021)" in paths["changelog_md"].read_text(encoding="utf-8")
