"""Unit tests for KRICS v2.0.0 kr-stock-taxonomy:
- Clean-slate KRICS 9x24 + sub-category classification
- 8 Cross-Cutting / Policy / Global Theme tag evaluation
- Document benchmark stock accuracy (all 6 tagging guide examples + 조광피혁)
- Non-destructive manual override priority & preservation
- Validator drop guard & artifact export
"""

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


def test_krics_canonical_tag_validation() -> None:
    rules = load_taxonomy_rules(TAXONOMY_ROOT / "config" / "tag_taxonomy.yaml")

    assert len(rules.krics_sectors) == 9
    assert len(rules.krics_industry_groups) == 24
    assert len(rules.cross_cutting_tags) == 30

    assert normalize_single_tag("#반도체", rules) == "#반도체"
    assert normalize_single_tag("반도체 소부장", rules) == "#반도체소부장"
    assert normalize_single_tag("#AI_CapEx", rules) == "#AI_CapEx"
    assert normalize_single_tag("#스페이스X", rules) == "#스페이스X"
    assert normalize_single_tag("#에이전틱AI", rules) == "#에이전틱AI"
    assert normalize_single_tag("#사이버보안", rules) == "#사이버보안"
    assert normalize_single_tag("#희토류", rules) == "#희토류"
    assert normalize_single_tag("#미중갈등", rules) == "#미중갈등"
    assert normalize_single_tag("#한한령해제", rules) == "#한한령해제"
    assert normalize_single_tag("#조선기자재", rules) == "#조선기자재"
    assert normalize_single_tag("#원전", rules) == "#원전"
    assert normalize_single_tag("#반도체전공정", rules) == "#반도체전공정"
    assert normalize_single_tag("#반도체후공정", rules) == "#반도체후공정"
    assert normalize_single_tag("#증착", rules) == "#증착"
    assert normalize_single_tag("#식각", rules) == "#식각"
    assert normalize_single_tag("#노광", rules) == "#노광"
    assert normalize_single_tag("#세정", rules) == "#세정"
    assert normalize_single_tag("#패키징·본딩", rules) == "#패키징·본딩"
    assert normalize_single_tag("#테스트·검사", rules) == "#테스트·검사"
    assert normalize_single_tag("#메모리", rules) == "#메모리"
    assert normalize_single_tag("#태양광", rules) == "#태양광"
    assert normalize_single_tag("#바이오실험", rules) == "#바이오실험"
    assert normalize_single_tag("#오가노이드", rules) == "#오가노이드"
    # Subjective thematic tags must NOT pass strict canonical validation
    assert normalize_single_tag("온디바이스 AI", rules) is None
    assert normalize_single_tag("시스템반도체", rules) is None
    # Legacy noisy / non-KRICS themes must NOT pass strict canonical validation
    assert normalize_single_tag("여름", rules) is None
    assert normalize_single_tag("동전주", rules) is None
    assert normalize_single_tag("S7(삼성전자/SK하이닉스 등)", rules) is None


def test_krics_document_six_benchmark_examples_and_chokwang() -> None:
    """Verify all 6 tagging guide examples from the KRICS spec + 조광피혁."""
    rules = load_taxonomy_rules(TAXONOMY_ROOT / "config" / "tag_taxonomy.yaml")
    overrides = load_manual_overrides(TAXONOMY_ROOT / "config" / "manual_overrides.yaml")

    universe = {
        "000660": UniverseRecord(
            code="000660", name="SK하이닉스", market="KOSPI",
            naver_industry="반도체와반도체장비", products="DRAM, NAND, HBM 메모리 반도체",
            market_cap_100m=1500000.0, pbr=2.1, per=10.5,
        ),
        "267260": UniverseRecord(
            code="267260", name="HD현대일렉트릭", market="KOSPI",
            naver_industry="전기장비", products="변압기, 고압차단기, 배전반",
            market_cap_100m=130000.0, pbr=8.5, per=24.0,
        ),
        "105560": UniverseRecord(
            code="105560", name="KB금융", market="KOSPI",
            naver_industry="은행", products="금융지주회사",
            market_cap_100m=350000.0, pbr=0.87, per=7.2, div_yield=3.6,
        ),
        "005380": UniverseRecord(
            code="005380", name="현대차", market="KOSPI",
            naver_industry="자동차", products="승용차, 상용차, 자동차부품",
            market_cap_100m=500000.0, pbr=0.58, per=4.8, div_yield=4.9,
        ),
        "012450": UniverseRecord(
            code="012450", name="한화에어로스페이스", market="KOSPI",
            naver_industry="우주항공과국방", products="항공기엔진, 특수방산장비, 우주발사체",
            market_cap_100m=200000.0, pbr=3.9, per=22.0,
        ),
        "189300": UniverseRecord(
            code="189300", name="인텔리안테크", market="KOSDAQ",
            naver_industry="통신장비", products="위성통신 안테나",
            market_cap_100m=6000.0, pbr=2.5, per=30.0,
        ),
        "004700": UniverseRecord(
            code="004700", name="조광피혁", market="KOSPI",
            naver_industry="섬유,의류,신발,호화품", products="피혁원단 제조",
            market_cap_100m=4694.0, pbr=0.43, per=21.6,
        ),
        "277810": UniverseRecord(
            code="277810", name="레인보우로보틱스", market="KOSDAQ",
            naver_industry="기계", products="협동로봇, 모바일휴머노이드, 4족보행로봇",
            market_cap_100m=50000.0, pbr=15.0, per=None,
        ),
    }
    layer2 = Layer2ThemeSignals(
        naver_themes_by_code={
            "000660": ["HBM(고대역폭메모리)", "반도체 대표주(생산)"],
            "267260": ["전력설비"],
            "105560": ["은행", "지주사", "코리아 밸류업 지수(Korea Value-up Index)"],
            "005380": ["자동차 대표주", "자율주행차"],
            "012450": ["방위산업/전쟁 및 테러", "우주항공산업(누리호/인공위성 등)"],
            "189300": ["우주항공산업(누리호/인공위성 등)", "스페이스X(SpaceX)"],
            "004700": [],
            "277810": ["피지컬 AI/휴머노이드 로봇", "로봇(산업용/협동로봇 등)"],
        },
        etf_tags_by_code={
            "000660": ["#AI_CapEx"],
            "267260": ["#AI_CapEx"],
            "012450": ["#방산"],
            "277810": ["#피지컬AI"],
        },
    )
    master = build_normalized_master(universe, layer2, Layer3AuditOutput(), rules, overrides)

    # 1. SK하이닉스
    assert master["000660"]["primary_path"] == "정보기술(IT) > 반도체 및 디스플레이 > 반도체"
    assert master["000660"]["primary_tag"] == "#반도체"
    assert {"#AI_CapEx", "#데이터센터"} <= set(master["000660"]["cross_tags"])

    # 2. HD현대일렉트릭
    assert master["267260"]["primary_path"] == "산업재 > 배터리 및 전기 장비 > 전력기기"
    assert master["267260"]["primary_tag"] == "#전력기기"
    assert {"#AI_CapEx", "#데이터센터"} <= set(master["267260"]["cross_tags"])

    # 3. KB금융
    assert master["105560"]["primary_path"] == "금융 및 부동산 > 금융"
    assert master["105560"]["primary_tag"] == "#금융"
    assert {"#지주사", "#상법개정"} <= set(master["105560"]["cross_tags"])

    # 4. 현대차
    assert master["005380"]["primary_path"] == "모빌리티 > 자동차 및 부품 > 자동차"
    assert master["005380"]["primary_tag"] == "#자동차"
    assert {"#피지컬AI", "#상법개정"} <= set(master["005380"]["cross_tags"])

    # 5. 한화에어로스페이스
    assert master["012450"]["primary_path"] == "산업재 > 자본재 > 방산"
    assert master["012450"]["primary_tag"] == "#방산"
    assert "#우주" in master["012450"]["cross_tags"]
    assert "#방산" not in master["012450"]["cross_tags"]  # no duplication with primary_tag

    # 6. 인텔리안테크
    assert master["189300"]["primary_path"] == "정보기술(IT) > IT 하드웨어"
    assert master["189300"]["primary_tag"] == "#IT하드웨어"
    assert {"#우주", "#스페이스X"} <= set(master["189300"]["cross_tags"])

    # 7. 조광피혁 (자유소비재 + 저PBR 상법개정)
    assert master["004700"]["krics_sector"] == "소비재"
    assert master["004700"]["krics_industry_group"] == "자유소비재"
    assert "#상법개정" in master["004700"]["cross_tags"]

    # 8. 레인보우로보틱스 (기계 -> 모빌리티 > 자동차 및 부품 > 피지컬 AI 승격)
    assert master["277810"]["primary_path"] == "모빌리티 > 자동차 및 부품 > 피지컬 AI"
    assert master["277810"]["primary_tag"] == "#피지컬AI"


def test_manual_override_priority_and_preservation(tmp_path: Path) -> None:
    rules = load_taxonomy_rules(TAXONOMY_ROOT / "config" / "tag_taxonomy.yaml")

    override_yaml = tmp_path / "manual_overrides.yaml"
    original_yaml_text = (
        "overrides:\n"
        '  "027360":\n'
        '    override_krics_group: "금융"\n'
        "    add_tags:\n"
        '      - "#스페이스X"\n'
        '      - "#우주"\n'
        "    remove_tags:\n"
        '      - "#상법개정"\n'
        '    note: "스페이스X 초기 지분 핵심주"\n'
        '  "999999":\n'
        '    lock_tags: true\n'
        '    override_krics_sector: "정보기술(IT)"\n'
        "    add_tags:\n"
        '      - "#반도체"\n'
        '    note: "잠금 테스트"\n'
    )
    override_yaml.write_text(original_yaml_text, encoding="utf-8")
    overrides = load_manual_overrides(override_yaml)

    universe = {
        "027360": UniverseRecord(
            code="027360", name="아주IB투자", market="KOSDAQ",
            naver_industry="창업투자", market_cap_100m=6100.0, pbr=0.9,
        ),
        "999999": UniverseRecord(
            code="999999", name="테스트잠금", market="KOSPI",
            naver_industry="화학", market_cap_100m=1200.0,
        ),
    }
    layer2 = Layer2ThemeSignals(naver_themes_by_code={"027360": ["창투사"], "999999": ["2차전지"]})
    master = build_normalized_master(universe, layer2, Layer3AuditOutput(), rules, overrides)

    rec_ajou = master["027360"]
    assert rec_ajou["krics_sector"] == "금융 및 부동산"
    assert rec_ajou["primary_tag"] == "#금융"
    assert "#스페이스X" in rec_ajou["cross_tags"]
    assert "#상법개정" not in rec_ajou["tags"]
    assert rec_ajou["has_manual_override"] is True
    assert rec_ajou["manual_note"] == "스페이스X 초기 지분 핵심주"

    rec_locked = master["999999"]
    assert rec_locked["tags"] == ["#반도체"]
    assert rec_locked["krics_sector"] == "정보기술(IT)"

    # Non-destructive check: manual_overrides.yaml file content untouched
    assert override_yaml.read_text(encoding="utf-8") == original_yaml_text


def test_validator_drop_guard_and_exporter(tmp_path: Path) -> None:
    prev_master = {
        f"{i:06d}": {
            "code": f"{i:06d}",
            "name": f"종목{i}",
            "market": "KOSPI",
            "krics_sector": "정보기술(IT)",
            "krics_industry_group": "반도체 및 디스플레이",
            "krics_sub_category": "반도체",
            "primary_path": "정보기술(IT) > 반도체 및 디스플레이 > 반도체",
            "wics_sector": "정보기술(IT)",
            "wics_industry_group": "반도체 및 디스플레이",
            "primary_tag": "#반도체",
            "cross_tags": ["#AI_CapEx"],
            "tags": ["#반도체", "#AI_CapEx", "#반도체·디스플레이", "#IT"],
            "market_cap_100m": 1000.0,
        }
        for i in range(1, 21)
    }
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

    curr_ok = dict(prev_master)
    curr_ok["000021"] = {
        "code": "000021",
        "name": "신규상장주",
        "market": "KOSDAQ",
        "krics_sector": "헬스케어",
        "krics_industry_group": "제약 및 바이오",
        "krics_sub_category": "바이오",
        "primary_path": "헬스케어 > 제약 및 바이오 > 바이오",
        "wics_sector": "헬스케어",
        "wics_industry_group": "제약 및 바이오",
        "primary_tag": "#바이오",
        "cross_tags": [],
        "tags": ["#바이오", "#제약·바이오", "#헬스케어"],
        "market_cap_100m": 3200.0,
    }
    ok_report = validate_master_taxonomy(
        curr_ok, previous_master=prev_master, min_expected_stocks=10
    )
    assert ok_report.ok is True

    inv = build_tag_inverted_index(curr_ok)
    assert inv["#바이오"]["count"] == 1
    assert inv["#반도체"]["count"] == 20
    assert inv["#AI_CapEx"]["cross_count"] == 20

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
