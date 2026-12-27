"""Schema Integrity, Missing-Rate, and Sudden-Drop Validator for `kr-stock-taxonomy`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ValidationReport:
    """Result of pre-export quality checks."""

    ok: bool
    total_stocks: int
    missing_sector_ratio: float
    untagged_ratio: float
    drop_ratio_vs_prev: float | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_master_taxonomy(
    master: dict[str, dict[str, Any]],
    *,
    previous_master: dict[str, dict[str, Any]] | None = None,
    min_expected_stocks: int = 2000,
    max_missing_sector_ratio: float = 0.05,
    max_drop_ratio: float = 0.10,
    allow_drop: bool = False,
) -> ValidationReport:
    """Validate master record integrity before committing outputs to `data/`."""
    errors: list[str] = []
    warnings: list[str] = []

    total = len(master)
    if total == 0:
        return ValidationReport(
            ok=False,
            total_stocks=0,
            missing_sector_ratio=1.0,
            untagged_ratio=1.0,
            errors=["Master taxonomy is empty (0 stocks)."],
        )

    if total < min_expected_stocks and not allow_drop:
        errors.append(
            f"Stock count ({total}) is below minimum threshold ({min_expected_stocks})."
        )

    required_keys = {"code", "name", "market", "wics_sector", "primary_tag", "tags"}
    missing_sector_cnt = 0
    untagged_cnt = 0

    for code, rec in master.items():
        if len(code) != 6:
            errors.append(f"Invalid ticker code length: '{code}'")
            if len(errors) > 10:
                break
        missing_cols = required_keys - set(rec.keys())
        if missing_cols:
            errors.append(f"Ticker {code} missing required fields: {sorted(missing_cols)}")
        if not rec.get("wics_sector") or rec.get("wics_sector") == "미분류":
            missing_sector_cnt += 1
        tags = rec.get("tags") or []
        if not tags:
            untagged_cnt += 1
        else:
            bad_tags = [t for t in tags if not str(t).startswith("#")]
            if bad_tags:
                errors.append(f"Ticker {code} has non-hashtag entries: {bad_tags[:3]}")

    missing_sector_ratio = round(missing_sector_cnt / total, 4)
    untagged_ratio = round(untagged_cnt / total, 4)

    if missing_sector_ratio > max_missing_sector_ratio:
        warnings.append(
            f"Missing/unclassified sector ratio is {missing_sector_ratio * 100:.2f}% "
            f"(threshold {max_missing_sector_ratio * 100:.1f}%)."
        )

    drop_ratio: float | None = None
    if previous_master and len(previous_master) > 0:
        prev_n = len(previous_master)
        diff = prev_n - total
        drop_ratio = round(diff / prev_n, 4)
        if drop_ratio > max_drop_ratio and not allow_drop:
            errors.append(
                f"Sudden universe drop detected: {prev_n} -> {total} "
                f"(-{drop_ratio * 100:.2f}%, max allowed -{max_drop_ratio * 100:.1f}%)."
            )

    return ValidationReport(
        ok=len(errors) == 0,
        total_stocks=total,
        missing_sector_ratio=missing_sector_ratio,
        untagged_ratio=untagged_ratio,
        drop_ratio_vs_prev=drop_ratio,
        errors=errors,
        warnings=warnings,
    )
