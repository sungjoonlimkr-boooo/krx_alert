"""Exporter for `kr_taxonomy_master.json`, `kr_tag_index.json`, `kr_taxonomy_master.csv`, `pending_review.md`, and `changelog.md`."""

from __future__ import annotations

import csv
import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.layer3_dart_llm_audit import Layer3AuditOutput
from src.validator import ValidationReport

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")


def _write_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding=encoding)
    tmp.replace(path)


def build_tag_inverted_index(master: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build `#해시태그 -> { count, primary_count, cross_count, ticker_codes, stocks }`."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for code, rec in master.items():
        primary = rec.get("primary_tag") or ""
        cross_set = set(rec.get("cross_tags") or [])
        for tag in rec.get("tags") or []:
            buckets.setdefault(tag, []).append(
                {
                    "code": code,
                    "name": rec["name"],
                    "market": rec["market"],
                    "krics_sector": rec.get("krics_sector") or rec.get("wics_sector", ""),
                    "krics_industry_group": rec.get("krics_industry_group") or rec.get("wics_industry_group", ""),
                    "krics_sub_category": rec.get("krics_sub_category", ""),
                    "market_cap_100m": rec.get("market_cap_100m", 0.0),
                    "is_primary": tag == primary,
                    "is_cross": tag in cross_set,
                }
            )

    index_out: dict[str, dict[str, Any]] = {}
    for tag, members in sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        members.sort(key=lambda m: (m["is_primary"], m["market_cap_100m"]), reverse=True)
        index_out[tag] = {
            "count": len(members),
            "primary_count": sum(1 for m in members if m["is_primary"]),
            "cross_count": sum(1 for m in members if m["is_cross"]),
            "ticker_codes": [m["code"] for m in members],
            "stocks": members,
        }
    return index_out


def compute_diff_summary(
    previous_master: dict[str, dict[str, Any]],
    current_master: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute added stocks, removed/delisted stocks, and sector/tag mutations vs prior master."""
    prev_codes = set(previous_master.keys())
    curr_codes = set(current_master.keys())

    added_codes = sorted(curr_codes - prev_codes)
    removed_codes = sorted(prev_codes - curr_codes)

    tag_changes: list[dict[str, Any]] = []
    sector_changes: list[dict[str, Any]] = []

    for code in sorted(prev_codes & curr_codes):
        old_rec = previous_master[code]
        new_rec = current_master[code]
        old_tags = set(old_rec.get("tags") or [])
        new_tags = set(new_rec.get("tags") or [])
        if old_tags != new_tags:
            tag_changes.append(
                {
                    "code": code,
                    "name": new_rec["name"],
                    "added_tags": sorted(new_tags - old_tags),
                    "removed_tags": sorted(old_tags - new_tags),
                }
            )
        old_sec = old_rec.get("primary_path") or old_rec.get("wics_industry_group") or ""
        new_sec = new_rec.get("primary_path") or new_rec.get("wics_industry_group") or ""
        if old_sec != new_sec:
            sector_changes.append(
                {
                    "code": code,
                    "name": new_rec["name"],
                    "from": old_sec,
                    "to": new_sec,
                }
            )

    return {
        "is_initial": len(previous_master) == 0,
        "added": [
            {"code": c, "name": current_master[c]["name"], "market": current_master[c]["market"]}
            for c in added_codes
        ],
        "removed": [
            {"code": c, "name": previous_master[c]["name"], "market": previous_master[c]["market"]}
            for c in removed_codes
        ],
        "tag_changes": tag_changes,
        "sector_changes": sector_changes,
    }


def export_all_artifacts(
    data_dir: Path,
    *,
    master: dict[str, dict[str, Any]],
    previous_master: dict[str, dict[str, Any]],
    layer3: Layer3AuditOutput,
    validation: ValidationReport,
    taxonomy_version: str = "2.0.0",
) -> dict[str, Path]:
    """Write master JSON, inverted tag index JSON, UTF-8-SIG CSV, pending_review.md, and changelog.md."""
    now_iso = dt.datetime.now(tz=KST).isoformat(timespec="seconds")
    now_date = now_iso[:10]

    # Sector counts summary
    sector_counts: dict[str, int] = {}
    for rec in master.values():
        sec = rec.get("krics_sector") or rec.get("wics_sector") or "미분류"
        sector_counts[sec] = sector_counts.get(sec, 0) + 1

    # 1. `kr_taxonomy_master.json`
    master_doc = {
        "meta": {
            "version": taxonomy_version,
            "taxonomy_standard": "KRICS-9x24-SubSegmented",
            "generated_at": now_iso,
            "total_stocks": len(master),
            "kospi_count": sum(1 for r in master.values() if r["market"] == "KOSPI"),
            "kosdaq_count": sum(1 for r in master.values() if r["market"] == "KOSDAQ"),
            "manual_override_count": sum(1 for r in master.values() if r.get("has_manual_override")),
            "missing_sector_ratio": validation.missing_sector_ratio,
            "untagged_ratio": validation.untagged_ratio,
            "krics_sector_counts": dict(sorted(sector_counts.items(), key=lambda kv: -kv[1])),
        },
        "stocks": master,
    }
    master_json_path = data_dir / "kr_taxonomy_master.json"
    _write_atomic(master_json_path, json.dumps(master_doc, ensure_ascii=False, indent=2))

    # 2. `kr_tag_index.json`
    tag_index = build_tag_inverted_index(master)
    tag_index_doc = {
        "meta": {
            "version": taxonomy_version,
            "taxonomy_standard": "KRICS-9x24-SubSegmented",
            "generated_at": now_iso,
            "total_tags": len(tag_index),
            "total_stocks": len(master),
        },
        "tags": tag_index,
    }
    tag_index_path = data_dir / "kr_tag_index.json"
    _write_atomic(tag_index_path, json.dumps(tag_index_doc, ensure_ascii=False, indent=2))

    # 3. `kr_taxonomy_master.csv` (UTF-8-SIG for Excel / Google Sheets)
    csv_path = data_dir / "kr_taxonomy_master.csv"
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp_csv = csv_path.with_suffix(".csv.tmp")
    with tmp_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "종목코드",
                "종목명",
                "시장",
                "KRICS_섹터",
                "KRICS_산업그룹",
                "세분화_하위분류",
                "Primary_경로",
                "대표_해시태그",
                "교차_해시태그",
                "전체_해시태그",
                "시가총액(억)",
                "PBR",
                "PER",
                "배당수익률(%)",
                "수동오버라이드",
                "사용자메모",
            ]
        )
        for code, rec in sorted(
            master.items(),
            key=lambda kv: (-float(kv[1].get("market_cap_100m", 0.0)), kv[0]),
        ):
            writer.writerow(
                [
                    code,
                    rec["name"],
                    rec["market"],
                    rec.get("krics_sector") or rec.get("wics_sector", ""),
                    rec.get("krics_industry_group") or rec.get("wics_industry_group", ""),
                    rec.get("krics_sub_category", ""),
                    rec.get("primary_path", ""),
                    rec.get("primary_tag", ""),
                    " ".join(rec.get("cross_tags") or []),
                    " ".join(rec.get("tags") or []),
                    rec.get("market_cap_100m", 0.0),
                    rec.get("pbr") if rec.get("pbr") is not None else "",
                    rec.get("per") if rec.get("per") is not None else "",
                    rec.get("div_yield") if rec.get("div_yield") is not None else "",
                    "Y" if rec.get("has_manual_override") else "N",
                    rec.get("manual_note", ""),
                ]
            )
    tmp_csv.replace(csv_path)

    # 4. `pending_review.md`
    pending_lines = [
        "# Pending Review — 신규 테마 후보 및 오분류 의심 종목 리포트",
        "",
        f"- **생성 시각:** `{now_iso}`",
        f"- **검토 대기 항목:** `{len(layer3.pending_reviews)}건`",
        "",
    ]
    if layer3.emerging_theme_candidates:
        pending_lines.append("## 신규 부상 테마 후보 (LLM 포착)")
        for cand in layer3.emerging_theme_candidates:
            pending_lines.append(f"- `{cand}`")
        pending_lines.append("")

    pending_lines.append("## 종목별 검수 대상 (DART 사업변경 · 껍데기 업종 · 신규 상장)")
    if not layer3.pending_reviews:
        pending_lines.append("- 현재 검수가 필요한 신규 이상 항목이 없습니다.")
    else:
        pending_lines.append("| 구분 | 종목코드 | 종목명 | 시장 | 공식 업종 | 제안 태그 | 사유 / 근거 |")
        pending_lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for item in layer3.pending_reviews:
            sug = " ".join(item.suggested_tags) if item.suggested_tags else "-"
            detail = item.reason + (f" (`{item.evidence}`)" if item.evidence else "")
            pending_lines.append(
                f"| `{item.category}` | `{item.code}` | {item.name} | {item.market} "
                f"| {item.official_sector} | {sug} | {detail} |"
            )
    pending_path = data_dir / "pending_review.md"
    _write_atomic(pending_path, "\n".join(pending_lines) + "\n")

    # 5. `changelog.md` (prepend latest run diff cleanly)
    diff = compute_diff_summary(previous_master, master)
    entry_lines = [
        f"## [{now_date}] 자동 갱신 ({now_iso})",
        f"- **총 종목 수:** `{len(master):,}종목` (KOSPI `{master_doc['meta']['kospi_count']:,}`, KOSDAQ `{master_doc['meta']['kosdaq_count']:,}`)",
        f"- **표준 해시태그 수:** `{len(tag_index):,}개` · **수동 오버라이드 보존:** `{master_doc['meta']['manual_override_count']}종목`",
    ]
    if diff["is_initial"]:
        entry_lines.append("- **초기 마스터 구축:** KRX 보통주 전 종목 100% 베이스라인 생성 완료")
    else:
        entry_lines.append(
            f"- **종목 변동:** 신규 상장/편입 `+{len(diff['added'])}`, 상장폐지/제외 `-{len(diff['removed'])}`"
        )
        entry_lines.append(
            f"- **분류 변동:** 해시태그 변경 `{len(diff['tag_changes'])}종목`, 섹터 변경 `{len(diff['sector_changes'])}종목`"
        )
        if diff["added"]:
            sample = ", ".join(f"{x['name']}({x['code']})" for x in diff["added"][:15])
            entry_lines.append(f"  - 신규 편입: {sample}")
        if diff["removed"]:
            sample = ", ".join(f"{x['name']}({x['code']})" for x in diff["removed"][:15])
            entry_lines.append(f"  - 제외/상폐: {sample}")
        for tc in diff["tag_changes"][:15]:
            entry_lines.append(
                f"  - 태그 변경 `{tc['name']}({tc['code']})`: "
                f"+{tc['added_tags']} / -{tc['removed_tags']}"
            )

    changelog_path = data_dir / "changelog.md"
    new_block = "\n".join(entry_lines) + "\n\n"
    header = "# KRX Stock Taxonomy Changelog\n\n"
    if changelog_path.is_file():
        old_text = changelog_path.read_text(encoding="utf-8")
        body = old_text.replace(header, "", 1) if old_text.startswith(header) else old_text
        combined = header + new_block + body
    else:
        combined = header + new_block
    _write_atomic(changelog_path, combined)

    logger.info(
        "Exported all 5 artifacts to %s (master=%d stocks, tag_index=%d tags)",
        data_dir,
        len(master),
        len(tag_index),
    )
    return {
        "master_json": master_json_path,
        "tag_index_json": tag_index_path,
        "master_csv": csv_path,
        "pending_review_md": pending_path,
        "changelog_md": changelog_path,
    }
