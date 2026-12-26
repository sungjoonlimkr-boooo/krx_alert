"""Corporate Disclosure Tagger, News Narrative Clusterer, and Optional Gemini Briefing."""

from __future__ import annotations

import collections
import datetime as dt
import logging
import re
from dataclasses import dataclass, field

import requests

from src.analyzers.sectors import SectorAnalysisResult
from src.analyzers.universe import CandidateStockBundle
from src.providers.dart_provider import OpenDartProvider
from src.schemas import (
    ConfluenceItem,
    DisclosureItem,
    DisclosureSentiment,
    NarrativeCluster,
    NarrativeSection,
    NewsHeadline,
    RelatedStockRef,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Disclosure Keyword Rules (Bullish vs Caution)
# ---------------------------------------------------------------------------

BULLISH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("단일판매·공급계약", re.compile(r"(단일판매|공급계약)")),
    ("수주", re.compile(r"(수주|낙찰|우선협상대상자|공사수주)")),
    ("영업이익 증가/흑자전환", re.compile(r"(흑자전환|영업이익.*증가|잠정.*실적|매출액또는손익구조)")),
    ("자사주 매입/소각", re.compile(r"(자기주식취득|자기주식소각|자사주.*소각|자사주.*매입|주식소각결정)")),
    ("무상증자", re.compile(r"무상증자")),
    ("임상/품목허가/FDA", re.compile(r"(임상|품목허가|FDA|EMA|신약|기술이전|라이선스아웃)", re.IGNORECASE)),
    ("신규시설투자", re.compile(r"(신규시설투자|설비투자)")),
    ("특허", re.compile(r"(특허권?취득|특허등록|특허출원)")),
)

CAUTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("유상증자", re.compile(r"유상증자")),
    ("전환사채(CB)/BW", re.compile(r"(전환사채|신주인수권부사채|교환사채|\bCB\b|\bBW\b|\bEB\b)")),
    ("관리종목", re.compile(r"(관리종목|투자주의환기종목|상장적격성|거래정지)")),
    ("불성실공시", re.compile(r"불성실공시")),
    ("감자", re.compile(r"(감자결정|자본감소)")),
    ("최대주주 변경", re.compile(r"최대주주변경")),
)

# Routine administrative noise to deprioritize unless tagged
ROUTINE_NOISE_RE = re.compile(r"(증권발행실적보고서|임원ㆍ주요주주특정증권등소유상황보고서|주주명부폐쇄)")

# ---------------------------------------------------------------------------
# 2. Domain Theme Clusters for Market-Moving Narrative Extraction
# ---------------------------------------------------------------------------

NARRATIVE_TOPICS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "ai_software",
        "AI 에이전트 · LLM · SW 모멘텀",
        ("AI", "인공지능", "챗봇", "챗GPT", "LLM", "에이전트", "클라우드", "데이터센터", "GPU", "소프트웨어"),
    ),
    (
        "semiconductor_hbm",
        "반도체 · HBM · 첨단 패키징 수급",
        ("반도체", "HBM", "파운드리", "엔비디아", "메모리", "D램", "낸드", "CXL", "유리기판", "소부장", "하이닉스"),
    ),
    (
        "robotics_mobility",
        "휴머노이드 로봇 · 자율주행 부각",
        ("로봇", "휴머노이드", "자율주행", "모빌리티", "협동로봇", "스마트팩토리", "드론"),
    ),
    (
        "bio_healthcare",
        "바이오 · 임상 데이터 · 신약 허가 기대",
        ("임상", "FDA", "신약", "바이오", "품목허가", "항암", "비만", "기술수출", "치료제", "헬스케어"),
    ),
    (
        "defense_shipbuilding",
        "방산 · 조선 · 글로벌 대규모 수주",
        ("방산", "수출", "수주", "조선", "LNG", "잠수함", "전차", "우주", "위성", "해군", "MRO"),
    ),
    (
        "power_nuclear",
        "전력기기 · 원전 · AI 인프라 전력망",
        ("전력", "변압기", "원전", "SMR", "전선", "초고압", "송전", "신재생", "태양광", "ESS"),
    ),
    (
        "battery_ev",
        "이차전지 · 전기차 벨류체인 반등",
        ("이차전지", "2차전지", "배터리", "양극재", "전고체", "리튬", "전기차", "EV"),
    ),
    (
        "valueup_shareholder",
        "기업 밸류업 · 자사주 소각 · 주주환원",
        ("밸류업", "자사주", "배당", "주주환원", "소각", "지배구조", "공개매수", "지주"),
    ),
    (
        "k_culture_export",
        "K-뷰티 · K-푸드 · 엔터 글로벌 수출 호조",
        ("화장품", "뷰티", "엔터", "게임", "신작", "음식료", "라면", "역대최대", "아마존"),
    ),
    (
        "crypto_fintech",
        "가상자산 · 핀테크 · 벤처투자 강세",
        ("비트코인", "가상자산", "스테이블코인", "블록체인", "창투", "핀테크", "토큰"),
    ),
)

STOPWORDS = {
    "오늘",
    "장중",
    "마감",
    "코스피",
    "코스닥",
    "주가",
    "상승",
    "하락",
    "급등",
    "강세",
    "약세",
    "특징주",
    "관련주",
    "전망",
    "분석",
    "국내",
    "시장",
    "증시",
    "투자",
    "매수",
    "매도",
    "기대",
    "우려",
}


@dataclass
class NarrativeScanOutput:
    """Section payload plus stock-level catalyst tags for Confluence Radar."""

    section: NarrativeSection
    bullish_tags_by_code: dict[str, list[str]] = field(default_factory=dict)
    caution_tags_by_code: dict[str, list[str]] = field(default_factory=dict)
    narrative_codes: dict[str, str] = field(default_factory=dict)


def classify_disclosure_title(title: str) -> tuple[DisclosureSentiment, list[str]]:
    """Classify a corporate disclosure title into BULLISH / CAUTION / NEUTRAL and tags."""
    # Strip subsidiary caveat notice check only when evaluating caution vs bullish priority
    bullish_hits = [label for label, pat in BULLISH_RULES if pat.search(title)]
    caution_hits = [label for label, pat in CAUTION_RULES if pat.search(title)]

    # Exclude '감자' false positive on '감사보고서' (handled by regex (감자결정|자본감소))
    if caution_hits and not bullish_hits:
        return "CAUTION", caution_hits
    if bullish_hits and not caution_hits:
        return "BULLISH", bullish_hits
    if bullish_hits and caution_hits:
        # e.g., 종속회사 유상증자 참여 등 복합 공시는 주의 태그 우선 병기
        return "CAUTION", [*caution_hits, *bullish_hits]
    return "NEUTRAL", []


def _is_recent_disclosure(published_at: str, trading_date: str, max_days: int = 5) -> bool:
    """Return True if disclosure timestamp is within `max_days` of `trading_date`."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", published_at or "")
    if not m:
        return False
    try:
        pub_d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        ref_d = dt.date.fromisoformat(trading_date)
        delta_days = (ref_d - pub_d).days
        return -1 <= delta_days <= max_days
    except ValueError:
        return False


def analyze_narrative_and_catalysts(
    candidates: dict[str, CandidateStockBundle],
    sector_res: SectorAnalysisResult,
    *,
    trading_date: str,
    dart_provider: OpenDartProvider | None = None,
) -> NarrativeScanOutput:
    """Tag disclosures from Naver (+ optional OpenDART) and cluster TOP 5 news narratives."""
    bullish_by_code: dict[str, list[str]] = {}
    caution_by_code: dict[str, list[str]] = {}
    merged_disclosures: list[DisclosureItem] = []
    seen_disc_keys: set[tuple[str, str]] = set()

    # 1. Optional OpenDART today's filings
    if dart_provider is not None and dart_provider.is_configured:
        try:
            ref_date = dt.date.fromisoformat(trading_date)
        except ValueError:
            ref_date = None
        for d_item in dart_provider.fetch_today_disclosures(target_date=ref_date, page_count=100):
            sentiment, tags = classify_disclosure_title(d_item.title)
            tagged = d_item.model_copy(update={"sentiment": sentiment, "tags": tags})
            key = (tagged.code, tagged.title[:28])
            seen_disc_keys.add(key)
            if tags or tagged.code in candidates:
                merged_disclosures.append(tagged)
            if tagged.code in candidates:
                candidates[tagged.code].disclosures.insert(0, tagged)
            if sentiment == "BULLISH" and tags:
                bullish_by_code.setdefault(tagged.code, []).extend(
                    t for t in tags if t not in bullish_by_code.get(tagged.code, [])
                )
            elif sentiment == "CAUTION" and tags:
                caution_by_code.setdefault(tagged.code, []).extend(
                    t for t in tags if t not in caution_by_code.get(tagged.code, [])
                )

    # 2. Candidate stocks' Naver disclosures
    for bundle in candidates.values():
        updated_bundle_discs: list[DisclosureItem] = []
        for raw_d in bundle.disclosures:
            sentiment, tags = classify_disclosure_title(raw_d.title)
            tagged = raw_d.model_copy(update={"sentiment": sentiment, "tags": tags})
            updated_bundle_discs.append(tagged)

            is_same_day = tagged.published_at.startswith(trading_date)
            is_recent = _is_recent_disclosure(tagged.published_at, trading_date, max_days=5)

            if is_same_day or (is_recent and tags):
                key = (tagged.code, tagged.title[:28])
                if key not in seen_disc_keys:
                    seen_disc_keys.add(key)
                    if tags or not ROUTINE_NOISE_RE.search(tagged.title):
                        merged_disclosures.append(tagged)

            # Catalyst credit for Confluence Radar only for very fresh (<= 2 days) bullish filings
            if sentiment == "BULLISH" and tags and _is_recent_disclosure(
                tagged.published_at, trading_date, max_days=2
            ):
                bucket = bullish_by_code.setdefault(bundle.code, [])
                for t in tags:
                    if t not in bucket:
                        bucket.append(t)
            elif sentiment == "CAUTION" and tags and _is_recent_disclosure(
                tagged.published_at, trading_date, max_days=3
            ):
                bucket = caution_by_code.setdefault(bundle.code, [])
                for t in tags:
                    if t not in bucket:
                        bucket.append(t)

        bundle.disclosures = updated_bundle_discs

    # Sort disclosures: Today's tagged items first, then timestamp descending
    merged_disclosures.sort(
        key=lambda d: (
            1 if d.published_at.startswith(trading_date) else 0,
            1 if d.tags else 0,
            1 if d.sentiment == "BULLISH" else 0,
            d.published_at,
        ),
        reverse=True,
    )

    # 3. Headline Keyword Clustering -> Top 5 Market Narratives
    all_headlines: list[NewsHeadline] = []
    seen_titles: set[str] = set()
    for bundle in candidates.values():
        for h in bundle.news:
            norm_t = re.sub(r"\s+", " ", h.title).strip()
            if norm_t and norm_t not in seen_titles:
                seen_titles.add(norm_t)
                all_headlines.append(h)

    topic_buckets: dict[str, list[NewsHeadline]] = collections.defaultdict(list)
    topic_matched_kw: dict[str, collections.Counter[str]] = collections.defaultdict(
        collections.Counter
    )
    unmatched_headlines: list[NewsHeadline] = []

    for h in all_headlines:
        matched_any = False
        for topic_id, _topic_title, keywords in NARRATIVE_TOPICS:
            hits = [kw for kw in keywords if kw.lower() in h.title.lower()]
            if hits:
                topic_buckets[topic_id].append(h)
                for kw in hits:
                    topic_matched_kw[topic_id][kw] += 1
                matched_any = True
        if not matched_any:
            unmatched_headlines.append(h)

    clusters_raw: list[tuple[float, str, str, list[str], list[NewsHeadline]]] = []
    topic_meta = {tid: (title, kws) for tid, title, kws in NARRATIVE_TOPICS}

    for tid, h_list in topic_buckets.items():
        if len(h_list) < 2:
            continue
        title, _kws = topic_meta[tid]
        top_kws = [kw for kw, _ in topic_matched_kw[tid].most_common(5)]
        # Weight by article count + positive momentum of mentioned stocks
        momentum_bonus = 0.0
        mentioned_codes = {h.code for h in h_list if h.code and h.code in candidates}
        for c in mentioned_codes:
            momentum_bonus += max(0.0, candidates[c].base_quote.change_pct) * 0.35
        cluster_weight = len(h_list) * 2.5 + len(mentioned_codes) * 1.8 + momentum_bonus
        clusters_raw.append((cluster_weight, tid, title, top_kws, h_list))

    # Fallback dynamic sector-linked clusters if fewer than 5 domain clusters formed
    if len(clusters_raw) < 5:
        used_codes = {
            h.code for _, _, _, _, hl in clusters_raw for h in hl if h.code
        }
        for sec in sector_res.leading_sectors:
            if len(clusters_raw) >= 5:
                break
            sec_codes = {ld.code for ld in sec.leaders}
            sec_news = [
                h for h in unmatched_headlines if h.code in sec_codes and h.code not in used_codes
            ]
            if not sec_news:
                sec_news = [h for b_code in sec_codes if b_code in candidates for h in candidates[b_code].news[:2]]
            if sec_news:
                tokens = re.findall(r"[가-힣A-Za-z0-9]{2,}", " ".join(x.title for x in sec_news))
                freq = collections.Counter(t for t in tokens if t not in STOPWORDS)
                kws = [sec.name, *[w for w, _ in freq.most_common(4) if w != sec.name]][:4]
                clusters_raw.append(
                    (
                        sec.money_flow_score * 0.15,
                        f"sector_{sec.group_id}",
                        f"{sec.name} 강세 (평균 {sec.avg_change_pct:+.2f}%)",
                        kws,
                        sec_news[:5],
                    )
                )

    clusters_raw.sort(key=lambda x: x[0], reverse=True)
    narratives: list[NarrativeCluster] = []
    narrative_codes: dict[str, str] = {}

    for rank_idx, (_weight, cid, ctitle, kws, h_list) in enumerate(clusters_raw[:5], start=1):
        rel_codes: list[str] = []
        for h in h_list:
            if h.code and h.code in candidates and h.code not in rel_codes:
                rel_codes.append(h.code)
        rel_codes.sort(
            key=lambda c: (
                candidates[c].base_quote.change_pct > 0,
                candidates[c].base_quote.trading_value_100m,
            ),
            reverse=True,
        )
        related_refs = [
            RelatedStockRef(
                code=c,
                name=candidates[c].name,
                market=candidates[c].market,
                change_pct=candidates[c].base_quote.change_pct,
            )
            for c in rel_codes[:6]
        ]
        for ref in related_refs:
            if ref.change_pct > 0 and ref.code not in narrative_codes:
                narrative_codes[ref.code] = ctitle

        lead_names = ", ".join(f"{r.name}({r.change_pct:+.1f}%)" for r in related_refs[:3])
        summary = (
            f"핵심 키워드 [{', '.join(kws[:4])}] 중심 뉴스 {len(h_list)}건 포착"
            + (f" · 주요 관련주: {lead_names}" if lead_names else "")
        )
        narratives.append(
            NarrativeCluster(
                cluster_id=cid,
                rank=rank_idx,
                title=ctitle,
                keywords=kws,
                article_count=len(h_list),
                summary=summary,
                related_stocks=related_refs,
                headlines=h_list[:5],
            )
        )

    return NarrativeScanOutput(
        section=NarrativeSection(
            disclosures=merged_disclosures[:40],
            narratives=narratives,
        ),
        bullish_tags_by_code=bullish_by_code,
        caution_tags_by_code=caution_by_code,
        narrative_codes=narrative_codes,
    )


def generate_optional_gemini_briefings(
    confluence_items: list[ConfluenceItem],
    candidates: dict[str, CandidateStockBundle],
    *,
    api_key: str | None,
    max_stocks: int = 10,
) -> dict[str, list[str]]:
    """Optionally generate 3-line briefings for Top 10 EOD Confluence stocks via Gemini API.

    Strictly non-blocking: returns `{}` without raising if `GEMINI_API_KEY` is unset or errors.
    """
    if not api_key or not confluence_items:
        return {}

    briefings: dict[str, list[str]] = {}
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"

    for item in confluence_items[:max_stocks]:
        bundle = candidates.get(item.code)
        headlines = [h.title for h in (bundle.news[:3] if bundle else [])]
        discs = [d.title for d in (bundle.disclosures[:2] if bundle else []) if d.tags]
        prompt = (
            f"한국 주식 종목 '{item.name}({item.code})'의 장마감 요약 브리핑을 한국어 3줄로 작성해줘.\n"
            f"- 등락률: {item.change_pct:+.2f}%, 거래대금: {item.trading_value_100m:,.0f}억원, 업종: {item.sector_name}\n"
            f"- 수급 시그널: {', '.join(item.smart_money_tags) or '특이사항 없음'}\n"
            f"- 차트 패턴: {', '.join(item.pattern_tags) or '특이사항 없음'}\n"
            f"- 공시/뉴스: {', '.join(discs + headlines) or '특이사항 없음'}\n"
            "각 줄은 번호나 불릿 없이 핵심만 60자 이내 평서문으로 총 3줄만 출력해."
        )
        try:
            resp = requests.post(
                url,
                params={"key": api_key},
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=8.0,
            )
            if resp.status_code != 200:
                logger.warning("Gemini API returned HTTP %d; skipping remaining briefings", resp.status_code)
                break
            data = resp.json()
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
            )
            lines = [
                ln.lstrip("-•*0123456789. ").strip()
                for ln in text.splitlines()
                if ln.strip()
            ][:3]
            if lines:
                briefings[item.code] = lines
        except Exception as exc:
            logger.warning("Optional Gemini briefing skipped (%s)", exc)
            break

    return briefings
