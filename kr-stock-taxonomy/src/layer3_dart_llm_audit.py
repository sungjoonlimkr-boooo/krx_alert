"""Layer 3: DART Business-Change Disclosure Detection + Incremental LLM / Rule-Based Audit.

Detects:
1. Recent DART corporate filings signaling business pivots (신규사업, 영업양수, 타법인주식취득,
   상호변경, 합병/분할, 단일판매·공급계약) when `DART_API_KEY` is configured.
2. Newly listed stocks or shell-sector stocks (창업투자, 지주사, 금융, 복합기업) lacking
   normalized business hashtags.
3. Optional Gemini LLM (`GEMINI_API_KEY`) incremental hashtag refinement & emerging theme
   discovery -> writes suspect misclassifications & new theme candidates for `pending_review.md`.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import requests

from src.layer1_universe import UniverseRecord

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")

BUSINESS_PIVOT_RE = re.compile(
    r"(상호변경|신규사업|영업양수|타법인주식및출자증권취득|합병결정|회사분할|단일판매|공급계약|신규시설투자|품목허가|임상)"
)

# Rule-based fallback keyword -> KRICS v2.0 cross-cutting hashtag extractor
KEYWORD_TO_TAG_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(스페이스X|SpaceX|스타링크|Starlink)", re.IGNORECASE), "#스페이스X"),
    (re.compile(r"(인공위성|위성|발사체|우주|항공우주)", re.IGNORECASE), "#우주"),
    (re.compile(r"(방산|방위산업|무기체계|미사일|전차|함정)", re.IGNORECASE), "#방산"),
    (re.compile(r"(HBM|AI반도체|유리기판|CXL|초고압\s*변압기|전력기기|SMR|원전)", re.IGNORECASE), "#AI_CapEx"),
    (re.compile(r"(데이터센터|AIDC|클라우드|액침냉각|광트랜시버)", re.IGNORECASE), "#데이터센터"),
    (re.compile(r"(로봇|휴머노이드|협동로봇|액추에이터|자율주행)", re.IGNORECASE), "#피지컬AI"),
    (re.compile(r"(지주회사|지주사\s*전환|인적분할)", re.IGNORECASE), "#지주사"),
    (re.compile(r"(상법\s*개정|자사주\s*소각|주식소각|밸류업|주주환원|지배구조|공개매수)", re.IGNORECASE), "#상법개정"),
    (re.compile(r"(에이전틱\s*AI|AI\s*에이전트|생성형\s*AI|LLM|대규모언어모델)", re.IGNORECASE), "#에이전틱AI"),
    (re.compile(r"(사이버\s*보안|정보보안|네트워크\s*보안|제로트러스트|양자암호)", re.IGNORECASE), "#사이버보안"),
    (re.compile(r"(희토류|희귀금속|영구자석|페라이트)", re.IGNORECASE), "#희토류"),
    (re.compile(r"(미중\s*갈등|수출통제|관세\s*부과|보복\s*관세)", re.IGNORECASE), "#미중갈등"),
    (re.compile(r"(한한령|단체관광|면세점|중국\s*공연|판호)", re.IGNORECASE), "#한한령해제"),
    (re.compile(r"(선박용?\s*엔진|조선기자재|선박\s*블록|보냉재|관이음쇠|피팅|선박\s*부품)", re.IGNORECASE), "#조선기자재"),
    (re.compile(r"(원전|원자력|SMR|소형모듈원전|핵연료|원전\s*해체)", re.IGNORECASE), "#원전"),
    (re.compile(r"(비임상|영장류|실험동물|세포\s*전처리|라이브셀|홀로토모그래피|단백질.*분석|CRO)", re.IGNORECASE), "#바이오실험"),
    (re.compile(r"(오가노이드|미니\s*장기|3D\s*바이오프린팅|동물실험\s*대체|NAMs)", re.IGNORECASE), "#오가노이드"),
)


@dataclass
class AuditFinding:
    """Single item queued into `data/pending_review.md` for human review."""

    code: str
    name: str
    market: str
    official_sector: str
    category: str  # "SHELL_SECTOR_UNTAGGED" | "DART_BUSINESS_PIVOT" | "NEW_THEME_CANDIDATE"
    reason: str
    suggested_tags: list[str] = field(default_factory=list)
    evidence: str = ""


@dataclass
class Layer3AuditOutput:
    """Incremental hashtags discovered in Layer 3 + human review report items."""

    inferred_tags_by_code: dict[str, list[str]] = field(default_factory=dict)
    dart_pivots_by_code: dict[str, list[str]] = field(default_factory=dict)
    pending_reviews: list[AuditFinding] = field(default_factory=list)
    emerging_theme_candidates: list[str] = field(default_factory=list)


def _fetch_recent_dart_pivot_filings(
    api_key: str | None,
    *,
    lookback_days: int = 7,
) -> dict[str, list[str]]:
    """Query OpenDART for business-change disclosures over the past N days."""
    if not api_key:
        return {}

    end_d = dt.datetime.now(tz=KST).date()
    bgn_d = end_d - dt.timedelta(days=lookback_days)
    pivots: dict[str, list[str]] = {}

    for corp_cls in ("Y", "K"):
        try:
            resp = requests.get(
                "https://opendart.fss.or.kr/api/list.json",
                params={
                    "crtfc_key": api_key,
                    "bgn_de": bgn_d.strftime("%Y%m%d"),
                    "end_de": end_d.strftime("%Y%m%d"),
                    "corp_cls": corp_cls,
                    "page_no": 1,
                    "page_count": 100,
                },
                headers={"Authorization": f"Bearer {api_key}", "User-Agent": "Mozilla/5.0"},
                timeout=8,
            )
            if resp.status_code != 200:
                logger.warning("Layer 3 OpenDART HTTP %d; degrading gracefully", resp.status_code)
                break
            payload = resp.json()
            if payload.get("status") != "000":
                continue
            for row in payload.get("list") or []:
                stock_code = str(row.get("stock_code") or "").strip()
                report_nm = " ".join(str(row.get("report_nm") or "").split())
                if len(stock_code) == 6 and BUSINESS_PIVOT_RE.search(report_nm):
                    bucket = pivots.setdefault(stock_code, [])
                    if report_nm not in bucket and len(bucket) < 3:
                        bucket.append(report_nm)
        except Exception as exc:
            logger.warning("Layer 3 OpenDART skipped (%s)", exc)
            break

    logger.info("Layer 3 (DART): detected business-pivot filings for %d stocks", len(pivots))
    return pivots


def _call_gemini_incremental_audit(
    api_key: str,
    targets: list[dict[str, Any]],
    canonical_tags: list[str],
) -> dict[str, dict[str, Any]]:
    """Optionally call Gemini 2.5 Flash to refine shell/pivot stocks & flag emerging themes."""
    if not api_key or not targets:
        return {}

    batch = targets[:25]
    prompt = (
        "너는 한국 주식시장(KRX) 종목 분류 애널리스트다.\n"
        f"허용된 표준 해시태그 목록: {', '.join(canonical_tags)}\n"
        "아래 종목 목록(껍데기 업종 또는 최근 사업변경 공시 종목)에 대해 JSON 객체로 응답해줘.\n"
        '형식: {"<종목코드>": {"tags": ["#표준태그"], "new_theme": "신규테마후보 또는 빈문자열", "reason": "30자 이내 사유"}}\n'
        f"대상 종목:\n{json.dumps(batch, ensure_ascii=False)}"
    )
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    try:
        resp = requests.post(
            url,
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning("Layer 3 Gemini audit returned HTTP %d; skipping", resp.status_code)
            return {}
        text = (
            resp.json()
            .get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        logger.warning("Layer 3 Gemini audit skipped gracefully (%s)", exc)
        return {}


def run_dart_and_llm_audit(
    universe: dict[str, UniverseRecord],
    raw_themes_by_code: dict[str, list[str]],
    *,
    shell_sectors: list[str],
    canonical_tag_list: list[str],
    previous_codes: set[str] | None = None,
    manual_override_codes: set[str] | None = None,
    etf_codes: set[str] | None = None,
    skip_dart: bool = False,
    skip_llm: bool = False,
) -> Layer3AuditOutput:
    """Run incremental Layer 3 audit across DART filings, shell sectors, and optional LLM."""
    out = Layer3AuditOutput()
    dart_key = None if skip_dart else (os.getenv("DART_API_KEY") or "").strip() or None
    gemini_key = None if skip_llm else (os.getenv("GEMINI_API_KEY") or "").strip() or None

    dart_pivots = _fetch_recent_dart_pivot_filings(dart_key)
    out.dart_pivots_by_code = dart_pivots

    shell_lower = [s.strip().lower() for s in shell_sectors if s.strip()]
    prev_set = previous_codes or set()
    override_set = manual_override_codes or set()
    etf_set = etf_codes or set()

    def _is_shell(rec: UniverseRecord) -> bool:
        hay = f"{rec.wics_sector} {rec.wics_industry_group} {rec.naver_industry}".lower()
        return any(s in hay for s in shell_lower)

    def _is_auto_commercial_act(rec: UniverseRecord) -> bool:
        hay = f"{rec.wics_sector} {rec.wics_industry_group} {rec.naver_industry}".lower()
        if any(s in hay for s in ("은행", "증권", "보험", "생명보험", "손해보험")):
            return True
        if any(s in rec.name for s in ("지주", "홀딩스", "Holdings")):
            return True
        if rec.pbr is not None and 0.0 < rec.pbr <= 0.55:
            if (rec.per is not None and rec.per > 0) or (rec.div_yield is not None and rec.div_yield >= 2.0) or rec.market_cap_100m >= 1500.0:
                return True
        if any(s in hay for s in ("금융", "지주", "복합기업")) and rec.pbr is not None and 0.0 < rec.pbr <= 0.90:
            return True
        return False

    llm_candidates: list[dict[str, Any]] = []

    for code, rec in universe.items():
        existing_raw = raw_themes_by_code.get(code, [])
        pivots = dart_pivots.get(code, [])
        is_new_listing = bool(prev_set and code not in prev_set)
        is_shell = _is_shell(rec)

        # 1. Rule-based tag inference from DART business-pivot filings
        if pivots:
            inferred: list[str] = []
            joined = " ".join(pivots)
            for regex, tag in KEYWORD_TO_TAG_RULES:
                if regex.search(joined) and tag not in inferred:
                    inferred.append(tag)
            if inferred:
                out.inferred_tags_by_code[code] = inferred
            out.pending_reviews.append(
                AuditFinding(
                    code=code,
                    name=rec.name,
                    market=rec.market,
                    official_sector=rec.wics_industry_group or rec.wics_sector,
                    category="DART_BUSINESS_PIVOT",
                    reason="최근 7일 내 사업변경·대규모 수주·타법인취득 공시 감지",
                    suggested_tags=inferred,
                    evidence=" / ".join(pivots[:2]),
                )
            )
            llm_candidates.append(
                {
                    "code": code,
                    "name": rec.name,
                    "sector": rec.wics_industry_group,
                    "filings": pivots[:2],
                    "themes": existing_raw[:5],
                }
            )
        elif (
            is_shell
            and not existing_raw
            and code not in override_set
            and code not in etf_set
            and not _is_auto_commercial_act(rec)
            and rec.market_cap_100m >= 1000.0
        ):
            # High-cap shell-sector company with zero Naver/ETF/low-PBR/manual classification -> flag for review
            pbr_note = f" · PBR {rec.pbr:.2f}" if rec.pbr is not None else ""
            out.pending_reviews.append(
                AuditFinding(
                    code=code,
                    name=rec.name,
                    market=rec.market,
                    official_sector=rec.wics_industry_group or rec.wics_sector,
                    category="SHELL_SECTOR_UNTAGGED",
                    reason=f"껍데기/모호 업종({rec.wics_industry_group}) · 시총 {rec.market_cap_100m:,.0f}억{pbr_note} · 테마 미배정",
                    suggested_tags=[],
                )
            )
            llm_candidates.append(
                {
                    "code": code,
                    "name": rec.name,
                    "sector": rec.wics_industry_group,
                    "filings": [],
                    "themes": [],
                }
            )
        elif is_new_listing and not existing_raw:
            out.pending_reviews.append(
                AuditFinding(
                    code=code,
                    name=rec.name,
                    market=rec.market,
                    official_sector=rec.wics_industry_group or rec.wics_sector,
                    category="NEW_LISTING_AUDIT",
                    reason="신규 상장 종목 — 초기 테마 해시태그 검수 필요",
                    suggested_tags=[],
                )
            )

    # 2. Optional Gemini LLM incremental audit (only on prioritized delta/shell candidates)
    if gemini_key and llm_candidates:
        llm_res = _call_gemini_incremental_audit(gemini_key, llm_candidates, canonical_tag_list)
        for code, info in llm_res.items():
            if code not in universe or not isinstance(info, dict):
                continue
            tags = [
                t if str(t).startswith("#") else f"#{t}"
                for t in (info.get("tags") or [])
                if str(t).strip()
            ]
            if tags:
                bucket = out.inferred_tags_by_code.setdefault(code, [])
                for t in tags:
                    if t not in bucket:
                        bucket.append(t)
            new_theme = str(info.get("new_theme") or "").strip()
            if new_theme:
                if new_theme not in out.emerging_theme_candidates:
                    out.emerging_theme_candidates.append(new_theme)
                rec = universe[code]
                out.pending_reviews.append(
                    AuditFinding(
                        code=code,
                        name=rec.name,
                        market=rec.market,
                        official_sector=rec.wics_industry_group or rec.wics_sector,
                        category="NEW_THEME_CANDIDATE",
                        reason=str(info.get("reason") or "LLM 신규 테마 후보 포착"),
                        suggested_tags=[new_theme if new_theme.startswith("#") else f"#{new_theme}"],
                    )
                )

    # Sort pending reviews by priority & market cap
    out.pending_reviews.sort(
        key=lambda f: (
            0 if f.category == "DART_BUSINESS_PIVOT" else 1 if f.category == "NEW_THEME_CANDIDATE" else 2,
            -(universe[f.code].market_cap_100m if f.code in universe else 0.0),
        )
    )
    out.pending_reviews = out.pending_reviews[:60]
    return out
