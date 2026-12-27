"""Master Theme & Official Sector Dictionary Builder (`data/meta/theme_dictionary.json`).

Crawls all Naver Stock industries (`/sise/sise_group.naver?type=upjong` -> mobile JSON API)
and themes (`/sise/theme.naver` -> mobile JSON API) with polite randomized delays,
User-Agent/Referer headers, and exponential-backoff retries.

Output JSON structure (`data/meta/theme_dictionary.json`):
{
  "generated_at": "2026-12-26T16:30:00+09:00",
  "industry_count": 79,
  "theme_count": 264,
  "ticker_count": 2650,
  "tickers": {
    "005930": {
      "name": "삼성전자",
      "official_sector": "반도체와반도체장비",
      "official_sector_code": "278",
      "themes": ["HBM(고대역폭메모리)", "AI반도체", ...]
    }
  },
  "themes": {
    "HBM(고대역폭메모리)": {
      "code": "540",
      "tickers": ["005930", "000660", ...]
    }
  },
  "industries": {
    "반도체와반도체장비": {
      "code": "278",
      "tickers": ["005930", "000660", ...]
    }
  }
}
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from src.config import KST, REPO_ROOT, HttpConfig
from src.utils.filters import parse_int
from src.utils.http import PoliteHttpClient

logger = logging.getLogger(__name__)

DEFAULT_THEME_DICT_PATH = REPO_ROOT / "data" / "meta" / "theme_dictionary.json"
DEFAULT_MAX_AGE_DAYS = 7


def _fetch_all_groups(
    http: PoliteHttpClient,
    slug: str,
) -> list[dict[str, Any]]:
    """Fetch all paginated groups for `industry` or `theme`."""
    groups: list[dict[str, Any]] = []
    page = 1
    page_size = 100

    while True:
        resp = http.request(
            f"https://m.stock.naver.com/api/stocks/{slug}",
            params={"page": page, "pageSize": page_size},
            referer="https://finance.naver.com/sise/theme.naver"
            if slug == "theme"
            else "https://finance.naver.com/sise/sise_group.naver?type=upjong",
        )
        text = resp.text.strip()
        if not text:
            break
        payload = resp.json()
        batch = payload.get("groups") or []
        if not batch:
            break
        groups.extend(batch)
        total_count = parse_int(payload.get("totalCount"), 0)
        if total_count > 0 and len(groups) >= total_count:
            break
        if len(batch) < page_size:
            break
        page += 1

    return groups


def _fetch_group_members(
    http: PoliteHttpClient,
    slug: str,
    group_no: str,
    expected_total: int,
) -> list[tuple[str, str]]:
    """Fetch all `(ticker, stock_name)` members inside an industry or theme."""
    members: list[tuple[str, str]] = []
    page = 1
    page_size = 100

    while True:
        resp = http.request(
            f"https://m.stock.naver.com/api/stocks/{slug}/{group_no}",
            params={"page": page, "pageSize": page_size},
            referer="https://m.stock.naver.com/",
        )
        text = resp.text.strip()
        if not text:
            break
        payload = resp.json()
        stocks = payload.get("stocks") or []
        if not stocks:
            break
        for s in stocks:
            code = str(s.get("itemCode") or "").strip()
            name = str(s.get("stockName") or "").strip()
            if code:
                members.append((code, name))
        total_c = parse_int(payload.get("totalCount"), expected_total)
        if len(members) >= max(1, total_c) or len(stocks) < page_size:
            break
        page += 1

    return members


def is_theme_dictionary_fresh(
    dict_path: Path = DEFAULT_THEME_DICT_PATH,
    *,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> bool:
    """Return True if `theme_dictionary.json` exists and is younger than `max_age_days`."""
    if not dict_path.is_file():
        return False
    try:
        payload = json.loads(dict_path.read_text(encoding="utf-8"))
        gen_str = str(payload.get("generated_at") or "")
        if not gen_str or not payload.get("tickers") or not payload.get("themes"):
            return False
        gen_dt = dt.datetime.fromisoformat(gen_str)
        if gen_dt.tzinfo is None:
            gen_dt = gen_dt.replace(tzinfo=KST)
        age = dt.datetime.now(tz=KST) - gen_dt
        return age.total_seconds() < max_age_days * 86400
    except Exception:
        return False


def build_theme_dictionary(
    output_path: Path = DEFAULT_THEME_DICT_PATH,
    *,
    force: bool = False,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    max_workers: int = 6,
    http_config: HttpConfig | None = None,
) -> dict[str, Any]:
    """Build or load cached `theme_dictionary.json`."""
    if not force and is_theme_dictionary_fresh(output_path, max_age_days=max_age_days):
        logger.info("Theme dictionary is fresh (< %d days): %s", max_age_days, output_path)
        return json.loads(output_path.read_text(encoding="utf-8"))

    cfg = http_config or HttpConfig(min_interval_sec=0.08, jitter_sec=0.05)
    http = PoliteHttpClient(cfg)

    logger.info("Crawling full Naver industry & theme master lists...")
    raw_industries = _fetch_all_groups(http, "industry")
    raw_themes = _fetch_all_groups(http, "theme")
    logger.info(
        "Fetched %d industries and %d themes; collecting constituent tickers...",
        len(raw_industries),
        len(raw_themes),
    )

    tickers_map: dict[str, dict[str, Any]] = {}
    industries_map: dict[str, dict[str, Any]] = {}
    themes_map: dict[str, dict[str, Any]] = {}

    # 1. Fetch all industry constituents in parallel
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        ind_futures = {
            pool.submit(
                _fetch_group_members,
                http,
                "industry",
                str(g.get("no")),
                parse_int(g.get("totalCount"), 30),
            ): g
            for g in raw_industries
            if g.get("no") and g.get("name")
        }
        for fut in as_completed(ind_futures):
            grp = ind_futures[fut]
            g_no = str(grp["no"]).strip()
            g_name = str(grp["name"]).strip()
            try:
                members = fut.result()
            except Exception as exc:
                logger.warning("Industry %s (%s) constituent crawl warning: %s", g_name, g_no, exc)
                members = []

            industries_map[g_name] = {
                "code": g_no,
                "tickers": [code for code, _ in members],
            }
            for code, s_name in members:
                entry = tickers_map.setdefault(
                    code,
                    {
                        "name": s_name,
                        "official_sector": g_name,
                        "official_sector_code": g_no,
                        "themes": [],
                    },
                )
                if not entry.get("official_sector"):
                    entry["official_sector"] = g_name
                    entry["official_sector_code"] = g_no

    # 2. Fetch all theme constituents in parallel
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        thm_futures = {
            pool.submit(
                _fetch_group_members,
                http,
                "theme",
                str(g.get("no")),
                parse_int(g.get("totalCount"), 30),
            ): g
            for g in raw_themes
            if g.get("no") and g.get("name")
        }
        for fut in as_completed(thm_futures):
            grp = thm_futures[fut]
            g_no = str(grp["no"]).strip()
            g_name = str(grp["name"]).strip()
            try:
                members = fut.result()
            except Exception as exc:
                logger.warning("Theme %s (%s) constituent crawl warning: %s", g_name, g_no, exc)
                members = []

            themes_map[g_name] = {
                "code": g_no,
                "tickers": [code for code, _ in members],
            }
            for code, s_name in members:
                entry = tickers_map.setdefault(
                    code,
                    {
                        "name": s_name,
                        "official_sector": "",
                        "official_sector_code": "",
                        "themes": [],
                    },
                )
                if g_name not in entry["themes"]:
                    entry["themes"].append(g_name)

    result: dict[str, Any] = {
        "generated_at": dt.datetime.now(tz=KST).isoformat(timespec="seconds"),
        "industry_count": len(industries_map),
        "theme_count": len(themes_map),
        "ticker_count": len(tickers_map),
        "tickers": tickers_map,
        "themes": themes_map,
        "industries": industries_map,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(output_path)

    logger.info(
        "Saved master theme dictionary -> %s (%d tickers, %d themes, %d industries)",
        output_path,
        len(tickers_map),
        len(themes_map),
        len(industries_map),
    )
    return result


def load_theme_dictionary(
    dict_path: Path = DEFAULT_THEME_DICT_PATH,
    *,
    auto_build_if_stale: bool = True,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> dict[str, Any]:
    """Load `theme_dictionary.json`, building/refreshing only if missing or older than 7 days."""
    if dict_path.is_file():
        if not auto_build_if_stale or is_theme_dictionary_fresh(
            dict_path, max_age_days=max_age_days
        ):
            try:
                return json.loads(dict_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning("Corrupt theme dictionary (%s); rebuilding...", exc)

    if auto_build_if_stale:
        try:
            return build_theme_dictionary(dict_path, force=True, max_age_days=max_age_days)
        except Exception as exc:
            logger.warning("Auto-build of theme dictionary degraded (%s)", exc)
            if dict_path.is_file():
                return json.loads(dict_path.read_text(encoding="utf-8"))

    return {"tickers": {}, "themes": {}, "industries": {}}


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Build or refresh data/meta/theme_dictionary.json"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force full rebuild even if existing dictionary is < 7 days old",
    )
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help="Maximum cache age in days before automatic refresh (default: 7)",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_THEME_DICT_PATH),
        help="Output path for theme_dictionary.json",
    )
    args = parser.parse_args()
    data = build_theme_dictionary(
        Path(args.output).resolve(),
        force=args.force,
        max_age_days=args.max_age_days,
    )
    print(
        f"Theme dictionary ready: {data.get('ticker_count', 0)} tickers, "
        f"{data.get('theme_count', 0)} themes, {data.get('industry_count', 0)} industries."
    )


if __name__ == "__main__":
    main()
