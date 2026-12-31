"""Dynamic Active Theme Classifier & Ambiguous-Sector Driver Extractor.

Eliminates naive first-theme / broad-sector misclassifications by combining:
1. Master dictionary (`data/meta/theme_dictionary.json`) covering all KRX tickers,
   79 official industries, and 264 Naver themes.
2. User override & blacklist config (`config/custom_themes.json`).
3. Snapshot-level `theme_heat_score` (0~100) incorporating average return,
   breadth, total trading value, slot-over-slot trading value delta, and top-3
   leader momentum — with 0.2x penalty on overly broad (>80 tickers) or noise themes.
4. Headline/disclosure `driver_tag` extraction for surging stocks in ambiguous
   sectors (e.g., 창업투자, 지주사, 기타금융, 복합기업, 섬유의복).
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.config import REPO_ROOT
from src.providers.base import RawSectorGroup
from src.schemas import (
    DisclosureItem,
    NewsHeadline,
    RankedStockItem,
    SectorLeaderStock,
    StockThemeScoreRef,
    ThemeFlowItem,
    ThemeSource,
)

logger = logging.getLogger(__name__)

DEFAULT_CUSTOM_THEMES_PATH = REPO_ROOT / "config" / "custom_themes.json"
DEFAULT_TAXONOMY_MASTER_PATH = (
    REPO_ROOT / "kr-stock-taxonomy" / "data" / "kr_taxonomy_master.json"
)


def load_kr_taxonomy_master(
    master_path: Path = DEFAULT_TAXONOMY_MASTER_PATH,
) -> dict[str, dict[str, Any]]:
    """Load `kr-stock-taxonomy/data/kr_taxonomy_master.json` if present (non-blocking)."""
    if not master_path.is_file():
        return {}
    try:
        payload = json.loads(master_path.read_text(encoding="utf-8"))
        stocks = payload.get("stocks")
        return stocks if isinstance(stocks, dict) else {}
    except Exception as exc:
        logger.warning("Failed to load kr_taxonomy_master.json (%s); continuing.", exc)
        return {}


@dataclass
class CustomThemeConfig:
    """Parsed representation of `config/custom_themes.json`."""

    max_stock_count_before_penalty: int = 80
    noise_penalty_multiplier: float = 0.2
    exempt_broad_themes: list[str] = field(default_factory=list)
    ticker_overrides: dict[str, str] = field(default_factory=dict)
    noise_themes: list[str] = field(default_factory=list)
    ambiguous_sectors: list[str] = field(default_factory=list)
    driver_rules: list[tuple[re.Pattern[str], str]] = field(default_factory=list)

    def _is_exempt_broad_theme(self, theme_name: str) -> bool:
        norm = theme_name.strip().lower()
        for ex in self.exempt_broad_themes:
            e_low = ex.strip().lower()
            if e_low and (norm == e_low or e_low in norm):
                return True
        return False

    def is_noise_theme(self, theme_name: str, stock_count: int) -> bool:
        norm = theme_name.strip().lower()
        for noisy in self.noise_themes:
            n_low = noisy.strip().lower()
            if not n_low:
                continue
            if norm == n_low or n_low in norm:
                return True
        if stock_count > self.max_stock_count_before_penalty and not self._is_exempt_broad_theme(theme_name):
            return True
        return False

    def is_ambiguous_sector(self, official_sector: str) -> bool:
        if not official_sector:
            return False
        norm = official_sector.strip().lower()
        for amb in self.ambiguous_sectors:
            a_low = amb.strip().lower()
            if a_low and (norm == a_low or a_low in norm):
                return True
        return False


@dataclass
class TickerThemeClassification:
    """Resolved theme & driver attribution for a single stock."""

    official_sector: str
    primary_theme: str
    theme_source: ThemeSource
    driver_tag: str | None = None
    driver_evidence: str | None = None
    belonging_themes: list[StockThemeScoreRef] = field(default_factory=list)


def load_custom_theme_config(
    config_path: Path = DEFAULT_CUSTOM_THEMES_PATH,
) -> CustomThemeConfig:
    """Load `config/custom_themes.json` safely with sensible defaults if absent."""
    if not config_path.is_file():
        return CustomThemeConfig()

    try:
        raw: dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to parse %s (%s); using defaults", config_path, exc)
        return CustomThemeConfig()

    compiled_rules: list[tuple[re.Pattern[str], str]] = []
    for pattern_str, tag_label in (raw.get("driver_keywords") or {}).items():
        if not pattern_str or not tag_label:
            continue
        try:
            compiled_rules.append((re.compile(str(pattern_str), re.IGNORECASE), str(tag_label)))
        except re.error as exc:
            logger.warning("Invalid regex in custom_themes.json '%s': %s", pattern_str, exc)

    overrides = {
        str(k).strip(): str(v).strip()
        for k, v in (raw.get("ticker_overrides") or {}).items()
        if str(k).strip() and str(v).strip()
    }

    return CustomThemeConfig(
        max_stock_count_before_penalty=int(raw.get("max_theme_stock_count_before_penalty", 80)),
        noise_penalty_multiplier=float(raw.get("noise_penalty_multiplier", 0.2)),
        exempt_broad_themes=[str(x) for x in (raw.get("exempt_broad_themes") or [])],
        ticker_overrides=overrides,
        noise_themes=[str(x) for x in (raw.get("noise_themes") or [])],
        ambiguous_sectors=[str(x) for x in (raw.get("ambiguous_sectors") or [])],
        driver_rules=compiled_rules,
    )


def _min_max_norm(values: list[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if math.isclose(hi, lo):
        return [0.5 for _ in values]
    span = hi - lo
    return [(v - lo) / span for v in values]


def compute_theme_flows(
    live_theme_groups: list[RawSectorGroup],
    theme_dict: dict[str, Any],
    quote_by_code: dict[str, RankedStockItem],
    *,
    prior_theme_flows: list[ThemeFlowItem] | None = None,
    prior_quote_values: dict[str, float] | None = None,
    custom_cfg: CustomThemeConfig | None = None,
    top_flow_limit: int = 36,
) -> tuple[list[ThemeFlowItem], dict[str, ThemeFlowItem]]:
    """Compute `theme_heat_score` (0~100) and money-flow deltas across all themes.

    Returns:
        (top_non_noise_theme_flows, all_theme_flows_by_name)
    """
    cfg = custom_cfg or load_custom_theme_config()
    dict_themes: dict[str, dict[str, Any]] = theme_dict.get("themes") or {}
    prior_map: dict[str, ThemeFlowItem] = {
        tf.theme_name: tf for tf in (prior_theme_flows or [])
    }
    has_prior = len(prior_map) > 0 or bool(prior_quote_values)

    if not live_theme_groups:
        return [], {}

    staged: list[
        tuple[
            RawSectorGroup,
            bool,
            float,
            float,
            float | None,
            float,
            float,
            list[SectorLeaderStock],
        ]
    ] = []

    for grp in live_theme_groups:
        meta = dict_themes.get(grp.name) or {}
        member_codes: list[str] = meta.get("tickers") or []
        stock_count = max(grp.total_count, len(member_codes), 1)
        is_noise = cfg.is_noise_theme(grp.name, stock_count)

        matched_quotes = [
            quote_by_code[c]
            for c in member_codes
            if c in quote_by_code and not quote_by_code[c].is_etf_etn_spac
        ]
        total_tv = round(sum(q.trading_value_100m for q in matched_quotes), 1)

        prev_tf = prior_map.get(grp.name)
        prev_tv: float | None = None
        if prev_tf is not None:
            prev_tv = prev_tf.total_trading_value
        elif prior_quote_values:
            prev_tv = round(
                sum(prior_quote_values.get(q.code, 0.0) for q in matched_quotes), 1
            )

        if prev_tv is not None:
            raw_delta = round(max(0.0, total_tv - prev_tv), 1)
            delta_pct = (
                round((raw_delta / prev_tv) * 100.0, 1)
                if prev_tv >= 10.0
                else None
            )
        else:
            # First slot of day (10:00): cumulative trading value since 09:00 IS the slot delta
            raw_delta = total_tv
            delta_pct = None

        ranked_leaders = sorted(
            matched_quotes,
            key=lambda q: (
                1 if q.change_pct > 0 else 0,
                q.trading_value_100m * (1.0 + max(-0.5, q.change_pct / 20.0)),
            ),
            reverse=True,
        )[:3]

        leaders = [
            SectorLeaderStock(
                code=q.code,
                name=q.name,
                market=q.market,
                price=q.price,
                change_pct=q.change_pct,
                trading_value_100m=q.trading_value_100m,
            )
            for q in ranked_leaders
        ]
        leaders_avg_chg = (
            sum(ld.change_pct for ld in leaders) / len(leaders)
            if leaders
            else grp.avg_change_pct
        )
        breadth = min(1.0, max(0.0, grp.rising_count / max(1, grp.total_count)))

        staged.append(
            (
                grp,
                is_noise,
                breadth,
                total_tv,
                delta_pct,
                raw_delta,
                leaders_avg_chg,
                leaders,
            )
        )

    norm_avg_chg = _min_max_norm([s[0].avg_change_pct for s in staged])
    norm_log_tv = _min_max_norm([math.log1p(max(0.0, s[3])) for s in staged])
    norm_log_delta = _min_max_norm([math.log1p(max(0.0, s[5])) for s in staged])
    norm_leader_chg = _min_max_norm([s[6] for s in staged])

    all_by_name: dict[str, ThemeFlowItem] = {}
    for idx, (
        grp,
        is_noise,
        breadth,
        total_tv,
        delta_pct,
        raw_delta,
        _leaders_avg_chg,
        leaders,
    ) in enumerate(staged):
        if has_prior:
            raw_heat = (
                0.28 * norm_avg_chg[idx]
                + 0.14 * breadth
                + 0.20 * norm_log_tv[idx]
                + 0.18 * norm_log_delta[idx]
                + 0.20 * norm_leader_chg[idx]
            ) * 100.0
        else:
            raw_heat = (
                0.32 * norm_avg_chg[idx]
                + 0.16 * breadth
                + 0.30 * norm_log_tv[idx]
                + 0.22 * norm_leader_chg[idx]
            ) * 100.0

        if is_noise:
            raw_heat *= cfg.noise_penalty_multiplier

        heat_score = round(min(100.0, max(0.0, raw_heat)), 1)
        tf_item = ThemeFlowItem(
            theme_name=grp.name,
            theme_code=grp.group_id,
            theme_heat_score=heat_score,
            stock_count=grp.total_count,
            advancing_count=grp.rising_count,
            total_trading_value=total_tv,
            slot_value_delta=raw_delta,
            slot_value_delta_pct=delta_pct,
            avg_change_pct=round(grp.avg_change_pct, 2),
            is_noise=is_noise,
            top_leaders=leaders,
        )
        all_by_name[grp.name] = tf_item

    non_noise_flows = [
        tf
        for tf in all_by_name.values()
        if not tf.is_noise and tf.total_trading_value > 0
    ]
    non_noise_flows.sort(
        key=lambda x: (x.theme_heat_score, x.total_trading_value),
        reverse=True,
    )
    return non_noise_flows[:top_flow_limit], all_by_name


def extract_driver_tag(
    *,
    official_sector: str,
    change_pct: float,
    rvol_20d: float | None,
    rvol_projected: float | None,
    news: list[NewsHeadline],
    disclosures: list[DisclosureItem],
    custom_cfg: CustomThemeConfig,
) -> tuple[str | None, str | None]:
    """Extract real catalyst `driver_tag` + 1-line `driver_evidence` for surging ambiguous-sector stocks."""
    if not custom_cfg.is_ambiguous_sector(official_sector):
        return None, None

    effective_rvol = max(rvol_20d or 0.0, rvol_projected or 0.0)
    if change_pct < 4.0 and effective_rvol < 2.0:
        return None, None

    # Scan news headlines first (most specific for 특징주 catalysts), then disclosures
    evidence_pool: list[tuple[str, str]] = []
    for n in news:
        title = (n.title or "").strip()
        if title:
            prefix = f"[{n.press}] " if n.press else ""
            evidence_pool.append((title, f"{prefix}{title}"))
    for d in disclosures:
        title = (d.title or "").strip()
        if title:
            evidence_pool.append((title, f"[공시] {title}"))

    for raw_text, formatted_evidence in evidence_pool:
        for regex, driver_label in custom_cfg.driver_rules:
            if regex.search(raw_text):
                return driver_label, formatted_evidence[:140]

    return None, None


def classify_ticker_theme(
    code: str,
    *,
    change_pct: float,
    rvol_20d: float | None = None,
    rvol_projected: float | None = None,
    fallback_sector: str = "",
    fallback_themes: list[str] | None = None,
    news: list[NewsHeadline] | None = None,
    disclosures: list[DisclosureItem] | None = None,
    theme_dict: dict[str, Any],
    theme_score_map: dict[str, ThemeFlowItem],
    custom_cfg: CustomThemeConfig | None = None,
    taxonomy_master: dict[str, dict[str, Any]] | None = None,
) -> TickerThemeClassification:
    """Resolve `primary_theme`, `official_sector`, `driver_tag`, and transparency breakdown.

    Strict priority:
    1) `config/custom_themes.json` -> `ticker_overrides` (`custom_override`)
       or `kr-stock-taxonomy/config/manual_overrides.yaml` (`has_manual_override`)
    2) Surging ambiguous-sector headline/disclosure match -> `driver_tag` (`narrative_override`)
    3) Highest-heat direction-aligned non-noise theme -> `primary_theme` (`active_theme`)
    4) Official KRX/WICS/Naver industry -> `official_sector` (`official_sector`)
    """
    cfg = custom_cfg or load_custom_theme_config()
    ticker_meta: dict[str, Any] = (theme_dict.get("tickers") or {}).get(code) or {}
    tax_rec: dict[str, Any] = (taxonomy_master or {}).get(code) or {}

    official_sector = (
        str(tax_rec.get("primary_path") or "").strip()
        or str(tax_rec.get("krics_industry_group") or "").strip()
        or str(tax_rec.get("naver_industry") or "").strip()
        or str(ticker_meta.get("official_sector") or "").strip()
        or fallback_sector.strip()
    )
    raw_themes: list[str] = list(
        dict.fromkeys(
            [
                *(ticker_meta.get("themes") or []),
                *(tax_rec.get("raw_naver_themes") or []),
                *(fallback_themes or []),
            ]
        )
    )

    # Build transparency list of all belonging themes sorted by today's heat score
    scored_refs: list[StockThemeScoreRef] = []
    for t_name in raw_themes:
        tf = theme_score_map.get(t_name)
        if tf is not None:
            scored_refs.append(
                StockThemeScoreRef(
                    theme_name=t_name,
                    theme_heat_score=tf.theme_heat_score,
                    avg_change_pct=tf.avg_change_pct,
                    is_noise=tf.is_noise,
                    is_selected=False,
                )
            )
        else:
            is_noise = cfg.is_noise_theme(t_name, 0)
            scored_refs.append(
                StockThemeScoreRef(
                    theme_name=t_name,
                    theme_heat_score=5.0 if is_noise else 15.0,
                    avg_change_pct=0.0,
                    is_noise=is_noise,
                    is_selected=False,
                )
            )
    scored_refs.sort(key=lambda r: (not r.is_noise, r.theme_heat_score), reverse=True)

    # Priority 1: User manual ticker override (custom_themes.json > kr-stock-taxonomy manual_overrides.yaml)
    if code in cfg.ticker_overrides:
        override_theme = cfg.ticker_overrides[code]
        marked = [
            r.model_copy(update={"is_selected": r.theme_name == override_theme})
            for r in scored_refs
        ]
        return TickerThemeClassification(
            official_sector=official_sector,
            primary_theme=override_theme,
            theme_source="custom_override",
            belonging_themes=marked,
        )

    if tax_rec.get("has_manual_override") and tax_rec.get("primary_tag"):
        p_clean = str(tax_rec["primary_tag"]).lstrip("#").strip()
        c_tags = [str(t).lstrip("#").strip() for t in (tax_rec.get("cross_tags") or [])[:2]]
        override_theme = f"{p_clean} · {'/'.join(c_tags)}" if c_tags else p_clean
        if override_theme:
            return TickerThemeClassification(
                official_sector=official_sector,
                primary_theme=override_theme,
                theme_source="custom_override",
                belonging_themes=scored_refs,
            )

    # Priority 2: Ambiguous sector + surging stock -> driver_tag from news/disclosures
    ambig_check_sector = str(tax_rec.get("naver_industry") or official_sector)
    driver_tag, driver_evidence = extract_driver_tag(
        official_sector=ambig_check_sector,
        change_pct=change_pct,
        rvol_20d=rvol_20d,
        rvol_projected=rvol_projected,
        news=news or [],
        disclosures=disclosures or [],
        custom_cfg=cfg,
    )
    if driver_tag:
        return TickerThemeClassification(
            official_sector=official_sector,
            primary_theme=driver_tag,
            theme_source="narrative_override",
            driver_tag=driver_tag,
            driver_evidence=driver_evidence,
            belonging_themes=scored_refs,
        )

    # Priority 3: Dynamic Active Theme aligned with stock price direction
    best_theme: str | None = None
    non_noise_refs = [r for r in scored_refs if not r.is_noise]

    if non_noise_refs:
        if change_pct >= 0.5:
            # Rising stock -> pick hottest theme that isn't collapsing
            aligned = [
                r
                for r in non_noise_refs
                if r.theme_heat_score >= 22.0 and r.avg_change_pct >= -0.8
            ]
            if aligned:
                best_theme = aligned[0].theme_name
        else:
            # Flat or pullback stock -> still attribute to dominant active theme if heat is meaningful
            warm = [r for r in non_noise_refs if r.theme_heat_score >= 32.0]
            if warm:
                best_theme = warm[0].theme_name

    if best_theme:
        marked = [
            r.model_copy(update={"is_selected": r.theme_name == best_theme})
            for r in scored_refs
        ]
        return TickerThemeClassification(
            official_sector=official_sector,
            primary_theme=best_theme,
            theme_source="active_theme",
            belonging_themes=marked,
        )

    # Priority 3.5: Use KRICS v2.0 sub-category + cross-cutting tags from kr_taxonomy_master.json
    tax_primary = str(tax_rec.get("primary_tag") or "").lstrip("#").strip()
    tax_cross = [str(t).lstrip("#").strip() for t in (tax_rec.get("cross_tags") or [])[:2]]
    if tax_primary:
        krics_label = f"{tax_primary} · {'/'.join(tax_cross)}" if tax_cross else tax_primary
        return TickerThemeClassification(
            official_sector=official_sector,
            primary_theme=krics_label,
            theme_source="active_theme" if tax_cross else "official_sector",
            belonging_themes=scored_refs,
        )

    # Priority 4: Fallback to official KRX/Naver sector
    fallback_label = official_sector or (non_noise_refs[0].theme_name if non_noise_refs else "기타")
    return TickerThemeClassification(
        official_sector=official_sector,
        primary_theme=fallback_label,
        theme_source="official_sector",
        belonging_themes=scored_refs,
    )
