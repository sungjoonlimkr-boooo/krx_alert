"""Layer 1: 100% KRX Listed Common Stock Universe + WICS Standard Sector Collector.

Data sources:
1. FinanceDataReader `StockListing('KRX')` -> Complete KRX listing (~2,883 total;
   KOSPI + KOSDAQ + KOSDAQ GLOBAL common stocks, filtering out SPACs/REITs/Prefs
   cleanly while retaining 100% of listed operating companies).
2. WiseIndex WICS API (`wiseindex.com/Index/GetIndexComponets`) -> All 10 WICS
   major sectors (`G10`..`G55`) + 24 WICS industry groups (`G1010`..`G5510`).
3. Fallback: Naver 79 official industries (`m.stock.naver.com/api/stocks/industry`)
   so newly listed IPOs not yet in WICS still receive a clean standard sector.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import FinanceDataReader as fdr
import requests

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")

# All 10 WICS Level-1 Sectors & 24 Level-2 Industry Groups
WICS_SECTOR_CODES: tuple[str, ...] = (
    "G10", "G15", "G20", "G25", "G30", "G35", "G40", "G45", "G50", "G55",
)
WICS_INDUSTRY_GROUP_CODES: tuple[str, ...] = (
    "G1010",  # 에너지
    "G1510",  # 소재
    "G2010",  # 자본재
    "G2020",  # 상업서비스와공급품
    "G2030",  # 운송
    "G2510",  # 자동차와부품
    "G2520",  # 내구소비재와의류
    "G2530",  # 호텔,레스토랑,레저등
    "G2550",  # 소매(유통)
    "G2560",  # 교육서비스
    "G3010",  # 식품과기본식료품소매
    "G3020",  # 식품,음료,담배
    "G3030",  # 가정용품과개인용품
    "G3510",  # 건강관리장비와서비스
    "G3520",  # 제약과생물공학
    "G4010",  # 은행
    "G4020",  # 증권
    "G4030",  # 다각화된금융
    "G4040",  # 보험
    "G4050",  # 부동산
    "G4510",  # 소프트웨어와서비스
    "G4520",  # 기술하드웨어와장비
    "G4530",  # 반도체와반도체장비
    "G4535",  # 디스플레이
    "G4540",  # 전자와전기제품
    "G5010",  # 전기통신서비스
    "G5020",  # 미디어와엔터테인먼트
    "G5510",  # 유틸리티
)

SPAC_RE = re.compile(r"(스팩|제\d+호스팩|기업인수목적)", re.IGNORECASE)
PREF_RE = re.compile(r"(\d*우[ABC]?|\(전환\)|\(신형\))$")
REIT_RE = re.compile(r"(리츠|맥쿼리인프라|맵스리얼티|신한알파|롯데리츠|제이알글로벌|SK리츠|ESR켄달스퀘어)")
ETF_ETN_RE = re.compile(
    r"^(KODEX|TIGER|KBSTAR|RISE|ACE|SOL|HANARO|KOSEF|PLUS|ARIRANG|TIMEFOLIO|WOORI|WON|HK|FOCUS|TREX|1Q|KoAct|BNK)\s|\bETN\b",
    re.IGNORECASE,
)


@dataclass
class UniverseRecord:
    """Base Layer 1 record for a single KRX listed stock."""

    code: str
    name: str
    market: str  # KOSPI or KOSDAQ (or KONEX if included)
    wics_sector: str = ""
    wics_industry_group: str = ""
    naver_industry: str = ""
    ksic_industry: str = ""
    products: str = ""
    market_cap_100m: float = 0.0
    close_price: float = 0.0
    change_pct: float = 0.0
    trading_value_100m: float = 0.0
    volume: int = 0
    pbr: float | None = None
    per: float | None = None
    div_yield: float | None = None
    is_preferred: bool = False
    is_reit: bool = False
    raw_sector_sources: list[str] = field(default_factory=list)


def _is_excluded_non_common(
    code: str,
    name: str,
    *,
    include_preferred: bool = False,
    include_spac: bool = False,
    include_reit: bool = False,
) -> tuple[bool, bool, bool]:
    """Check whether ticker is ETF/ETN/SPAC/Pref/REIT.

    Returns:
        (should_exclude, is_preferred, is_reit)
    """
    trimmed = name.strip()
    if ETF_ETN_RE.search(trimmed):
        return True, False, False
    if SPAC_RE.search(trimmed):
        return (not include_spac), False, False

    is_pref = bool(len(code) == 6 and code[-1] != "0" and PREF_RE.search(trimmed))
    if is_pref and not include_preferred:
        return True, True, False

    is_reit = bool(REIT_RE.search(trimmed))
    if is_reit and not include_reit:
        return True, False, True

    return False, is_pref, is_reit


def _resolve_recent_wics_date(session: requests.Session) -> str:
    """Find the most recent business date accepted by WiseIndex WICS API."""
    today = dt.datetime.now(tz=KST).date()
    for offset in range(0, 12):
        candidate = today - dt.timedelta(days=offset)
        if candidate.weekday() >= 5:
            continue
        ymd = candidate.strftime("%Y%m%d")
        try:
            resp = session.get(
                "https://www.wiseindex.com/Index/GetIndexComponets",
                params={"ceil_yn": 0, "dt": ymd, "sec_cd": "G45"},
                timeout=6,
            )
            if resp.status_code == 200 and resp.text.strip().startswith("{"):
                data = resp.json()
                if data.get("list"):
                    logger.info("Resolved active WiseIndex WICS date: %s", ymd)
                    return ymd
        except Exception:
            continue
    return today.strftime("%Y%m%d")


def fetch_wics_mapping(
    *,
    max_workers: int = 6,
) -> tuple[dict[str, str], dict[str, str]]:
    """Fetch WICS Level-1 sector and Level-2 industry group for all KRX stocks.

    Returns:
        (code_to_wics_sector, code_to_wics_industry_group)
    """
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": "https://www.wiseindex.com/",
        }
    )
    wics_dt = _resolve_recent_wics_date(session)

    code_to_sector: dict[str, str] = {}
    code_to_group: dict[str, str] = {}

    def _fetch_one(sec_cd: str) -> tuple[str, list[dict[str, Any]]]:
        time.sleep(0.05)
        for attempt in range(3):
            try:
                r = session.get(
                    "https://www.wiseindex.com/Index/GetIndexComponets",
                    params={"ceil_yn": 0, "dt": wics_dt, "sec_cd": sec_cd},
                    timeout=8,
                )
                if r.status_code == 200 and r.text.strip().startswith("{"):
                    return sec_cd, (r.json().get("list") or [])
            except Exception:
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
        return sec_cd, []

    all_codes = [*WICS_SECTOR_CODES, *WICS_INDUSTRY_GROUP_CODES]
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_fetch_one, sc) for sc in all_codes]
        for fut in as_completed(futures):
            sec_cd, rows = fut.result()
            is_major = len(sec_cd) == 3
            for row in rows:
                ticker = str(row.get("CMP_CD") or "").strip().zfill(6)
                if len(ticker) != 6:
                    continue
                sec_name = str(row.get("SEC_NM_KOR") or "").strip()
                idx_name = str(row.get("IDX_NM_KOR") or "").replace("WICS ", "").strip()
                if sec_name and ticker not in code_to_sector:
                    code_to_sector[ticker] = sec_name
                if is_major:
                    if idx_name:
                        code_to_sector[ticker] = idx_name
                else:
                    if idx_name:
                        code_to_group[ticker] = idx_name

    logger.info(
        "WICS mapping loaded: %d major-sector tickers, %d industry-group tickers",
        len(code_to_sector),
        len(code_to_group),
    )
    return code_to_sector, code_to_group


def fetch_naver_industry_fallback(max_workers: int = 6) -> dict[str, str]:
    """Fetch all 79 Naver official industries as 100% fallback for stocks missing WICS."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0",
            "Referer": "https://m.stock.naver.com/",
        }
    )
    try:
        resp = session.get(
            "https://m.stock.naver.com/api/stocks/industry",
            params={"page": 1, "pageSize": 100},
            timeout=10,
        )
        groups = (resp.json().get("groups") or []) if resp.status_code == 200 else []
    except Exception as exc:
        logger.warning("Naver industry fallback list failed: %s", exc)
        return {}

    code_to_ind: dict[str, str] = {}

    def _fetch_members(g_no: str, g_name: str, total_c: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        page = 1
        while True:
            time.sleep(0.05)
            try:
                r = session.get(
                    f"https://m.stock.naver.com/api/stocks/industry/{g_no}",
                    params={"page": page, "pageSize": 100},
                    timeout=8,
                )
                if r.status_code != 200 or not r.text.strip():
                    break
                stocks = r.json().get("stocks") or []
                if not stocks:
                    break
                for st in stocks:
                    c = str(st.get("itemCode") or "").strip()
                    if c:
                        out.append((c, g_name))
                if len(out) >= max(1, total_c) or len(stocks) < 100:
                    break
                page += 1
            except Exception:
                break
        return out

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [
            pool.submit(
                _fetch_members,
                str(g["no"]),
                str(g["name"]).strip(),
                int(g.get("totalCount") or 30),
            )
            for g in groups
            if g.get("no") and g.get("name")
        ]
        for fut in as_completed(futures):
            for c, ind_name in fut.result():
                code_to_ind.setdefault(c, ind_name)

    logger.info("Naver official industry fallback loaded: %d tickers", len(code_to_ind))
    return code_to_ind


def fetch_krx_fundamentals() -> dict[str, tuple[float | None, float | None, float | None]]:
    """Fetch KRX-wide PBR, PER, and Dividend Yield for the latest trading day via pykrx.

    Returns:
        {ticker_code: (pbr, per, div_yield)} — empty dict on graceful degradation.
    """
    try:
        from pykrx import stock as krx_stock  # type: ignore[import-untyped]
    except Exception:
        return {}

    today = dt.datetime.now(tz=KST).date()
    for offset in range(0, 12):
        candidate = today - dt.timedelta(days=offset)
        if candidate.weekday() >= 5:
            continue
        ymd = candidate.strftime("%Y%m%d")
        try:
            df = krx_stock.get_market_fundamental(ymd, market="ALL")
            if df is None or df.empty or "PBR" not in df.columns:
                continue
            valid_pbr = int((df["PBR"].fillna(0) > 0).sum())
            if valid_pbr < 500:
                continue

            out: dict[str, tuple[float | None, float | None, float | None]] = {}
            for code_idx, row in df.iterrows():
                code = str(code_idx).strip().zfill(6)
                raw_pbr = float(row.get("PBR") or 0.0)
                raw_per = float(row.get("PER") or 0.0)
                raw_div = float(row.get("DIV") or 0.0)
                out[code] = (
                    round(raw_pbr, 2) if raw_pbr > 0 else None,
                    round(raw_per, 2) if raw_per > 0 else None,
                    round(raw_div, 2) if raw_div > 0 else None,
                )
            logger.info(
                "KRX fundamentals loaded (%s): %d tickers (%d with valid PBR)",
                ymd,
                len(out),
                valid_pbr,
            )
            return out
        except Exception:
            continue

    logger.warning("KRX fundamentals unavailable; continuing without PBR/PER/DIV.")
    return {}


def fetch_krx_desc_profiles() -> dict[str, tuple[str, str]]:
    """Fetch KRX-DESC (`Industry` KSIC + `Products` description) via FinanceDataReader.

    Returns:
        {ticker_code: (ksic_industry, products_text)}
    """
    try:
        desc_df = fdr.StockListing("KRX-DESC")
        if desc_df is None or desc_df.empty:
            return {}
        out: dict[str, tuple[str, str]] = {}
        for row in desc_df.itertuples(index=False):
            code = str(getattr(row, "Code", "")).strip()
            if not code:
                continue
            ind = str(getattr(row, "Industry", "") or "").strip()
            prod = str(getattr(row, "Products", "") or "").strip()
            if ind.lower() == "nan":
                ind = ""
            if prod.lower() == "nan":
                prod = ""
            out[code] = (ind, prod)
        logger.info("KRX-DESC profiles loaded: %d tickers with KSIC/Products", len(out))
        return out
    except Exception as exc:
        logger.warning("KRX-DESC profile load skipped (%s); continuing.", exc)
        return {}


def collect_krx_universe(
    *,
    include_konex: bool = False,
    include_preferred: bool = False,
    include_spac: bool = False,
    include_reit: bool = False,
    skip_wics: bool = False,
) -> dict[str, UniverseRecord]:
    """Collect 100% of KRX KOSPI/KOSDAQ listed common stocks with KRX-DESC, WICS, Naver, and PBR/PER/DIV."""
    logger.info("Layer 1: Fetching complete KRX StockListing via FinanceDataReader...")
    df = fdr.StockListing("KRX")
    if df is None or df.empty:
        raise RuntimeError("FinanceDataReader StockListing('KRX') returned empty DataFrame")

    allowed_markets = {"KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"}
    if include_konex:
        allowed_markets.add("KONEX")

    wics_sector_map: dict[str, str] = {}
    wics_group_map: dict[str, str] = {}
    if not skip_wics:
        try:
            wics_sector_map, wics_group_map = fetch_wics_mapping()
        except Exception as exc:
            logger.warning("WICS collection degraded (%s); relying on Naver industry fallback", exc)

    naver_ind_map = fetch_naver_industry_fallback()
    fundamentals_map = fetch_krx_fundamentals()
    desc_map = fetch_krx_desc_profiles()

    universe: dict[str, UniverseRecord] = {}
    chg_col = "ChangesRatio" if "ChangesRatio" in df.columns else "ChagesRatio"

    for row in df.itertuples(index=False):
        code = str(getattr(row, "Code", "")).strip()
        name = str(getattr(row, "Name", "")).strip()
        raw_market = str(getattr(row, "Market", "")).strip().upper()
        if not code or not name or raw_market not in allowed_markets:
            continue

        excluded, is_pref, is_reit = _is_excluded_non_common(
            code,
            name,
            include_preferred=include_preferred,
            include_spac=include_spac,
            include_reit=include_reit,
        )
        if excluded:
            continue

        norm_market = "KOSDAQ" if raw_market.startswith("KOSDAQ") else raw_market
        w_sec = wics_sector_map.get(code, "")
        w_grp = wics_group_map.get(code, "")
        n_ind = naver_ind_map.get(code, "")
        ksic_ind, prod_txt = desc_map.get(code, ("", ""))
        pbr_v, per_v, div_v = fundamentals_map.get(code, (None, None, None))

        sources: list[str] = []
        if w_sec or w_grp:
            sources.append("WICS")
        if n_ind:
            sources.append("NAVER_INDUSTRY")
        if ksic_ind or prod_txt:
            sources.append("KRX_DESC")
        if pbr_v is not None:
            sources.append("KRX_FUNDAMENTAL")

        marcap_krw = float(getattr(row, "Marcap", 0) or 0)
        amount_krw = float(getattr(row, "Amount", 0) or 0)
        close_v = float(getattr(row, "Close", 0) or 0)
        chg_v = float(getattr(row, chg_col, 0) or 0) if hasattr(row, chg_col) else 0.0
        vol_v = int(getattr(row, "Volume", 0) or 0)

        universe[code] = UniverseRecord(
            code=code,
            name=name,
            market=norm_market,
            wics_sector=w_sec or n_ind or "미분류",
            wics_industry_group=w_grp or n_ind or w_sec or "미분류",
            naver_industry=n_ind,
            ksic_industry=ksic_ind,
            products=prod_txt,
            market_cap_100m=round(marcap_krw / 100_000_000.0, 1),
            close_price=close_v,
            change_pct=round(chg_v, 2),
            trading_value_100m=round(amount_krw / 100_000_000.0, 1),
            volume=vol_v,
            pbr=pbr_v,
            per=per_v,
            div_yield=div_v,
            is_preferred=is_pref,
            is_reit=is_reit,
            raw_sector_sources=sources,
        )

    logger.info(
        "Layer 1 complete: %d KRX common stocks collected (KOSPI=%d, KOSDAQ=%d, WICS=%d, PBR=%d, DESC=%d)",
        len(universe),
        sum(1 for r in universe.values() if r.market == "KOSPI"),
        sum(1 for r in universe.values() if r.market == "KOSDAQ"),
        sum(1 for r in universe.values() if "WICS" in r.raw_sector_sources),
        sum(1 for r in universe.values() if r.pbr is not None),
        sum(1 for r in universe.values() if r.products or r.ksic_industry),
    )
    return universe
