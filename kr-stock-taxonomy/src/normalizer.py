"""Hashtag Normalizer, Alias Resolver, and Non-Destructive Manual Override Merger.

Merge & priority contract:
1. Normalize every raw Naver theme, ETF PDF tag, and Layer 3 tag using
   `config/tag_taxonomy.yaml` (`canonical_tags` alias lookup + `noise_tags` removal).
2. Always format output hashtags with leading `#` and deduplicate preserving priority.
3. Apply `config/manual_overrides.yaml` with **strict highest priority**:
   - `override_sector`: replaces standard sector
   - `lock_tags: true`: discards auto tags and keeps only `add_tags`
   - `remove_tags`: removes unwanted auto-collected tags
   - `add_tags`: prepends/merges user tags
   - `pin_primary_tag`: pins primary `#해시태그` at index 0
   - `note`: preserved verbatim on master record
   `manual_overrides.yaml` is strictly read-only and never overwritten by automation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.layer1_universe import UniverseRecord
from src.layer2_market_themes import Layer2ThemeSignals
from src.layer3_dart_llm_audit import Layer3AuditOutput

logger = logging.getLogger(__name__)


@dataclass
class TaxonomyRules:
    """Loaded rules from `config/tag_taxonomy.yaml`."""

    version: str = "1.1.0"
    shell_sectors: list[str] = field(default_factory=list)
    noise_tags: set[str] = field(default_factory=set)
    secondary_priority_tags: set[str] = field(default_factory=set)
    canonical_tags: dict[str, dict[str, Any]] = field(default_factory=dict)
    alias_to_canonical: dict[str, str] = field(default_factory=dict)
    theme_etf_map: dict[str, str] = field(default_factory=dict)


@dataclass
class ManualOverrideEntry:
    """Per-ticker manual override parsed from `config/manual_overrides.yaml`."""

    code: str
    pin_primary_tag: str | None = None
    add_tags: list[str] = field(default_factory=list)
    remove_tags: list[str] = field(default_factory=list)
    override_sector: str | None = None
    lock_tags: bool = False
    note: str = ""


def _ensure_hash(tag: str) -> str:
    clean = str(tag).strip()
    if not clean:
        return ""
    return clean if clean.startswith("#") else f"#{clean}"


def _norm_key(raw: str) -> str:
    return str(raw).strip().lstrip("#").lower()


def load_taxonomy_rules(yaml_path: Path) -> TaxonomyRules:
    """Load `config/tag_taxonomy.yaml` into normalized lookup structures."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    canonical_tags: dict[str, dict[str, Any]] = {}
    alias_to_canonical: dict[str, str] = {}

    for c_tag, meta in (raw.get("canonical_tags") or {}).items():
        canon = _ensure_hash(c_tag)
        if not canon:
            continue
        meta_dict = meta if isinstance(meta, dict) else {}
        canonical_tags[canon] = meta_dict
        alias_to_canonical[_norm_key(canon)] = canon
        for alias in meta_dict.get("aliases") or []:
            ak = _norm_key(str(alias))
            if ak:
                alias_to_canonical[ak] = canon

    noise_set = {_norm_key(x) for x in (raw.get("noise_tags") or []) if str(x).strip()}
    secondary_set = {
        _ensure_hash(str(x))
        for x in (raw.get("secondary_priority_tags") or [])
        if str(x).strip()
    }
    etf_map = {
        str(k).strip(): _ensure_hash(str(v))
        for k, v in (raw.get("theme_etf_map") or {}).items()
        if str(k).strip() and str(v).strip()
    }

    return TaxonomyRules(
        version=str(raw.get("version") or "1.1.0"),
        shell_sectors=[str(x).strip() for x in (raw.get("shell_sectors") or []) if str(x).strip()],
        noise_tags=noise_set,
        secondary_priority_tags=secondary_set,
        canonical_tags=canonical_tags,
        alias_to_canonical=alias_to_canonical,
        theme_etf_map=etf_map,
    )


def load_manual_overrides(yaml_path: Path) -> dict[str, ManualOverrideEntry]:
    """Load `config/manual_overrides.yaml` safely (never modifies the file)."""
    if not yaml_path.is_file():
        return {}
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    entries: dict[str, ManualOverrideEntry] = {}

    for code_raw, spec in (raw.get("overrides") or {}).items():
        code = str(code_raw).strip().zfill(6)
        if not isinstance(spec, dict):
            continue
        pin = _ensure_hash(spec["pin_primary_tag"]) if spec.get("pin_primary_tag") else None
        add_tags = [_ensure_hash(t) for t in (spec.get("add_tags") or []) if str(t).strip()]
        remove_tags = [_ensure_hash(t) for t in (spec.get("remove_tags") or []) if str(t).strip()]
        entries[code] = ManualOverrideEntry(
            code=code,
            pin_primary_tag=pin,
            add_tags=add_tags,
            remove_tags=remove_tags,
            override_sector=str(spec["override_sector"]).strip() if spec.get("override_sector") else None,
            lock_tags=bool(spec.get("lock_tags", False)),
            note=str(spec.get("note") or "").strip(),
        )

    logger.info("Loaded %d manual override entries from %s", len(entries), yaml_path.name)
    return entries


def normalize_single_tag(raw_tag: str, rules: TaxonomyRules) -> str | None:
    """Map raw theme/tag string to canonical `#해시태그` or None if blacklisted noise."""
    key = _norm_key(raw_tag)
    if not key:
        return None
    # Check canonical alias map first so curated aliases (e.g. 지주사/저PBR/밸류업 -> #상법개정·밸류업) resolve cleanly
    if key in rules.alias_to_canonical:
        return rules.alias_to_canonical[key]
    if key in rules.noise_tags:
        return None
    for noise_kw in rules.noise_tags:
        if len(noise_kw) >= 3 and noise_kw in key:
            return None
    # Keep granular Naver theme as normalized `#ThemeName` if not a noise tag
    compact = re_clean_tag(raw_tag)
    return _ensure_hash(compact) if compact else None


def re_clean_tag(raw: str) -> str:
    cleaned = str(raw).strip().lstrip("#")
    return " ".join(cleaned.split())


FINANCIAL_HOLDING_SECTORS: tuple[str, ...] = (
    "은행",
    "증권",
    "보험",
    "생명보험",
    "손해보험",
    "다각화된금융",
    "금융",
    "기타금융",
    "지주사",
    "복합기업",
)

COMMERCIAL_ACT_TAG = "#상법개정·밸류업"


def _is_commercial_act_value_stock(
    rec: UniverseRecord,
    *,
    raw_naver_themes: list[str],
    standard_sector: str,
    industry_group: str,
) -> tuple[bool, bool]:
    """Identify whether a stock belongs to `#상법개정·밸류업` via holding/financial/low-PBR fundamentals.

    Returns:
        (should_add_commercial_act_tag, is_holding_or_financial_core)
    """
    sector_hay = f"{standard_sector} {industry_group} {rec.naver_industry}".lower()
    name_str = rec.name.strip()

    is_holding_name = any(
        suffix in name_str for suffix in ("지주", "홀딩스", "Holdings")
    )
    is_holding_theme = any("지주사" in t for t in raw_naver_themes)
    is_financial_sector = any(s in sector_hay for s in FINANCIAL_HOLDING_SECTORS)
    is_core_governance = is_holding_name or is_holding_theme or is_financial_sector

    pbr = rec.pbr
    per = rec.per
    div_y = rec.div_yield

    # 1. Core financial/holding companies (banks, brokers, insurers, holding cos) with low/moderate PBR
    if is_core_governance and (
        is_holding_name
        or is_holding_theme
        or any(s in sector_hay for s in ("은행", "증권", "보험", "생명보험", "손해보험"))
        or (pbr is not None and 0.0 < pbr <= 0.90)
    ):
        return True, True

    # 2. General deep low-PBR asset/value plays (filter out distressed penny deficit stocks)
    if pbr is not None and 0.0 < pbr <= 0.55:
        is_profitable = per is not None and per > 0.0
        is_dividend_payer = div_y is not None and div_y >= 2.0
        is_substantial_cap = rec.market_cap_100m >= 1500.0
        if is_profitable or is_dividend_payer or is_substantial_cap:
            return True, False

    return False, is_core_governance


def build_normalized_master(
    universe: dict[str, UniverseRecord],
    layer2: Layer2ThemeSignals,
    layer3: Layer3AuditOutput,
    rules: TaxonomyRules,
    overrides: dict[str, ManualOverrideEntry],
) -> dict[str, dict[str, Any]]:
    """Merge Layer 1 + Layer 2 + Layer 3 + Manual Overrides into the canonical master dict."""
    shell_lower = [s.lower() for s in rules.shell_sectors]
    master: dict[str, dict[str, Any]] = {}

    for code, rec in sorted(universe.items()):
        override = overrides.get(code)
        raw_naver_themes = list(layer2.naver_themes_by_code.get(code, []))
        etf_tags = list(layer2.etf_tags_by_code.get(code, []))
        etf_sources = list(layer2.etf_sources_by_code.get(code, []))
        l3_tags = list(layer3.inferred_tags_by_code.get(code, []))
        dart_pivots = list(layer3.dart_pivots_by_code.get(code, []))

        # 1. Sector resolution & shell-sector flag
        standard_sector = rec.wics_sector or rec.naver_industry or "미분류"
        industry_group = rec.wics_industry_group or rec.naver_industry or standard_sector
        is_shell_sector = any(
            sh in f"{standard_sector} {industry_group} {rec.naver_industry}".lower()
            for sh in shell_lower
        )

        # 2. Normalize automated tags in priority order: ETF PDF > Layer 3 DART/LLM > Naver Themes
        auto_canonical: list[str] = []
        auto_granular: list[str] = []

        def _push_tag(raw_t: str) -> None:
            norm = normalize_single_tag(raw_t, rules)
            if not norm:
                return
            if norm in rules.canonical_tags:
                if norm not in auto_canonical:
                    auto_canonical.append(norm)
            else:
                if norm not in auto_granular:
                    auto_granular.append(norm)

        for t in etf_tags:
            _push_tag(t)
        for t in l3_tags:
            _push_tag(t)
        for t in raw_naver_themes:
            _push_tag(t)

        # 3. Quantitative Low-PBR / Financial / Holding Co -> `#상법개정·밸류업` enrichment
        is_low_pbr_value, is_core_governance = _is_commercial_act_value_stock(
            rec,
            raw_naver_themes=raw_naver_themes,
            standard_sector=standard_sector,
            industry_group=industry_group,
        )
        added_via_low_pbr = False
        if is_low_pbr_value and COMMERCIAL_ACT_TAG in rules.canonical_tags:
            if COMMERCIAL_ACT_TAG not in auto_canonical:
                auto_canonical.append(COMMERCIAL_ACT_TAG)
                added_via_low_pbr = True

        # 4. Smart ordering for secondary_priority_tags (e.g. `#상법개정·밸류업`):
        #    - For operating tech/industrial/bio companies with a clear industry canonical tag
        #      (not a holding/financial/shell company), keep the core operating tag first and
        #      place `#상법개정·밸류업` right behind it.
        #    - For holding companies, financials, shell-sector deep-value plays (e.g. 조광피혁),
        #      or stocks without another industry canonical tag, promote `#상법개정·밸류업` to #1!
        non_secondary_canon = [
            t for t in auto_canonical if t not in rules.secondary_priority_tags
        ]
        secondary_canon = [
            t for t in auto_canonical if t in rules.secondary_priority_tags
        ]
        if secondary_canon:
            promote_secondary = (
                is_core_governance
                or is_shell_sector
                or not non_secondary_canon
            )
            if promote_secondary:
                ordered_canonical = [*secondary_canon, *non_secondary_canon]
            else:
                ordered_canonical = [*non_secondary_canon, *secondary_canon]
        else:
            ordered_canonical = auto_canonical

        # Keep canonical tags first, followed by top granular non-noise Naver themes
        merged_tags: list[str] = [*ordered_canonical, *auto_granular[:6]]

        # Fallback: if a stock still has zero hashtags, derive a hashtag from its WICS industry group
        if not merged_tags and industry_group and industry_group != "미분류":
            fallback_tag = normalize_single_tag(industry_group, rules) or _ensure_hash(industry_group)
            if fallback_tag:
                merged_tags.append(fallback_tag)

        # 5. Non-destructive Manual Overrides (STRICT HIGHEST PRIORITY)
        has_manual_override = False
        user_note = ""
        primary_tag = merged_tags[0] if merged_tags else _ensure_hash(industry_group or "기타")

        if override is not None:
            has_manual_override = True
            user_note = override.note
            if override.override_sector:
                standard_sector = override.override_sector
                industry_group = override.override_sector

            if override.lock_tags:
                merged_tags = list(dict.fromkeys(override.add_tags))
            else:
                remove_keys = {_norm_key(t) for t in override.remove_tags}
                filtered = [t for t in merged_tags if _norm_key(t) not in remove_keys]
                merged_tags = list(dict.fromkeys([*override.add_tags, *filtered]))

            if override.pin_primary_tag:
                pinned = override.pin_primary_tag
                merged_tags = [pinned, *[t for t in merged_tags if _norm_key(t) != _norm_key(pinned)]]
                primary_tag = pinned
            elif merged_tags:
                primary_tag = merged_tags[0]

        sources = list(rec.raw_sector_sources)
        if raw_naver_themes:
            sources.append("NAVER_THEME")
        if etf_tags:
            sources.append("ETF_PDF")
        if added_via_low_pbr:
            sources.append("KRX_FUNDAMENTAL_LOW_PBR")
        if l3_tags or dart_pivots:
            sources.append("DART_LLM_AUDIT")
        if has_manual_override:
            sources.append("MANUAL_OVERRIDE")

        master[code] = {
            "code": code,
            "name": rec.name,
            "market": rec.market,
            "wics_sector": standard_sector,
            "wics_industry_group": industry_group,
            "naver_industry": rec.naver_industry,
            "is_shell_sector": is_shell_sector,
            "primary_tag": primary_tag,
            "tags": merged_tags,
            "raw_naver_themes": raw_naver_themes,
            "etf_sources": etf_sources,
            "dart_pivots": dart_pivots,
            "market_cap_100m": rec.market_cap_100m,
            "pbr": rec.pbr,
            "per": rec.per,
            "div_yield": rec.div_yield,
            "has_manual_override": has_manual_override,
            "manual_note": user_note,
            "sources": list(dict.fromkeys(sources)),
        }

    return master
