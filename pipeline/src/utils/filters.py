"""Numeric parsers and ETF/ETN/SPAC/REIT/Preferred security classification."""

from __future__ import annotations

import re
from typing import Any

from src.schemas import SecurityType

ETF_BRAND_PREFIXES: tuple[str, ...] = (
    "KODEX ",
    "TIGER ",
    "KBSTAR ",
    "RISE ",
    "ACE ",
    "SOL ",
    "HANARO ",
    "KOSEF ",
    "PLUS ",
    "ARIRANG ",
    "TIMEFOLIO ",
    "WOORI ",
    "WON ",
    "HK ",
    "FOCUS ",
    "TREX ",
    "마이티 ",
    "히어로즈 ",
    "코Act ",
    "KoAct ",
    "1Q ",
    "UNICORN ",
    "VITA ",
    "BNK ",
    "에셋플러스 ",
)

SPAC_PATTERN = re.compile(r"(스팩|제\d+호스팩|기업인수목적)", re.IGNORECASE)
PREF_NAME_PATTERN = re.compile(r"(\d*우[ABC]?|\(전환\))$")


def parse_float(val: Any, default: float = 0.0) -> float:
    """Safely parse stringified numbers with commas, signs, or percent symbols."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    cleaned = str(val).strip().replace(",", "").replace("%", "").replace("+", "")
    if not cleaned or cleaned in ("-", "N/A", "nan", "null", "None"):
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


def parse_int(val: Any, default: int = 0) -> int:
    """Safely parse stringified integers."""
    if val is None:
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    cleaned = str(val).strip().replace(",", "").replace("%", "").replace("+", "")
    if not cleaned or cleaned in ("-", "N/A", "nan", "null", "None"):
        return default
    try:
        return int(float(cleaned))
    except ValueError:
        return default


def krw_to_100m(amount_krw: float | int) -> float:
    """Convert raw KRW to 억원 (100M KRW) rounded to 1 decimal place."""
    return round(float(amount_krw) / 100_000_000.0, 1)


def million_krw_to_100m(amount_million_krw: float | int) -> float:
    """Convert 백만원 (1M KRW, used by Naver mobile APIs) to 억원 (100M KRW)."""
    return round(float(amount_million_krw) / 100.0, 1)


def classify_security(
    code: str,
    name: str,
    *,
    stock_end_type: str | None = None,
    raw_type: str | None = None,
) -> tuple[SecurityType, bool]:
    """Classify a KRX ticker and flag whether it should be excluded by default (ETF/ETN/SPAC).

    Returns:
        (security_type, is_etf_etn_spac)
    """
    end_type = (stock_end_type or "").lower().strip()
    rtype = (raw_type or "").upper().strip()
    trimmed_name = (name or "").strip()

    if end_type == "etf" or rtype == "EF" or trimmed_name.startswith(ETF_BRAND_PREFIXES):
        return "ETF", True

    if end_type == "etn" or rtype == "EN" or " ETN" in trimmed_name or trimmed_name.endswith("ETN"):
        return "ETN", True

    if SPAC_PATTERN.search(trimmed_name) or rtype == "SP":
        return "SPAC", True

    if trimmed_name.endswith("리츠") or "리츠" in trimmed_name and rtype in ("RT", "REIT"):
        return "REIT", False

    # Standard 6-digit KRX preferred shares usually end with non-'0' digit and name ending in 우/우B
    if len(code) == 6 and code[-1] != "0" and PREF_NAME_PATTERN.search(trimmed_name):
        return "PREF", False

    return "STOCK", False
