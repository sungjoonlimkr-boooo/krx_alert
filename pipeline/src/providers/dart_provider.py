"""Optional OpenDART disclosure collector with Graceful Degradation.

Activated automatically when `DART_API_KEY` is present in the environment.
If the key is absent, expired, or blocked by a network proxy, this provider
records a non-fatal warning and returns an empty list so Naver Stock
disclosures continue seamlessly.
"""

from __future__ import annotations

import datetime as dt
import logging
import os

from src.config import KST, HttpConfig
from src.schemas import DisclosureItem, MarketType, SectionWarning
from src.utils.http import PoliteHttpClient

logger = logging.getLogger(__name__)


class OpenDartProvider:
    """Supplementary corporate disclosure client using FSS OpenDART REST API."""

    provider_name = "opendart"

    def __init__(
        self,
        api_key: str | None = None,
        http_config: HttpConfig | None = None,
    ) -> None:
        raw_key = os.getenv("DART_API_KEY", "") if api_key is None else api_key
        self.api_key = raw_key.strip() or None
        self.http = PoliteHttpClient(http_config)
        self.warnings: list[SectionWarning] = []

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def fetch_today_disclosures(
        self,
        target_date: dt.date | None = None,
        *,
        page_count: int = 100,
    ) -> list[DisclosureItem]:
        """Fetch listed-company (KOSPI/KOSDAQ) disclosures filed on `target_date`."""
        if not self.api_key:
            return []

        date_obj = target_date or dt.datetime.now(tz=KST).date()
        ymd = date_obj.strftime("%Y%m%d")

        items: list[DisclosureItem] = []
        for corp_cls, market in (("Y", "KOSPI"), ("K", "KOSDAQ")):
            try:
                payload = self.http.get_json(
                    "https://opendart.fss.or.kr/api/list.json",
                    params={
                        "crtfc_key": self.api_key,
                        "bgn_de": ymd,
                        "end_de": ymd,
                        "corp_cls": corp_cls,
                        "page_no": 1,
                        "page_count": min(max(page_count, 10), 100),
                    },
                    referer="https://opendart.fss.or.kr/",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                status = str(payload.get("status") or "")
                # OpenDART "013" = 조회된 데이터가 없습니다 (normal when no filings yet)
                if status == "013":
                    continue
                if status != "000":
                    msg = str(payload.get("message") or f"OpenDART status={status}")
                    logger.warning("OpenDART returned non-000 for %s: %s", market, msg)
                    self.warnings.append(
                        SectionWarning(
                            section="narrative.opendart",
                            provider=self.provider_name,
                            message=f"OpenDART {market} query warning: {msg}",
                            fallback_used=True,
                        )
                    )
                    continue

                for row in payload.get("list") or []:
                    stock_code = str(row.get("stock_code") or "").strip()
                    rcept_no = str(row.get("rcept_no") or "").strip()
                    report_nm = " ".join(str(row.get("report_nm") or "").split())
                    corp_name = str(row.get("corp_name") or "").strip()
                    if len(stock_code) != 6 or not rcept_no or not report_nm:
                        continue

                    rcept_dt = str(row.get("rcept_dt") or ymd)
                    pub_date = (
                        f"{rcept_dt[:4]}-{rcept_dt[4:6]}-{rcept_dt[6:8]}"
                        if len(rcept_dt) == 8
                        else rcept_dt
                    )
                    typed_market: MarketType = "KOSPI" if market == "KOSPI" else "KOSDAQ"
                    items.append(
                        DisclosureItem(
                            disclosure_id=rcept_no,
                            code=stock_code,
                            name=corp_name or stock_code,
                            market=typed_market,
                            title=report_nm,
                            published_at=pub_date,
                            source="DART",
                            url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}",
                        )
                    )
            except Exception as exc:
                logger.warning(
                    "OpenDART unavailable for %s (%s); falling back to Naver disclosures.",
                    market,
                    exc,
                )
                self.warnings.append(
                    SectionWarning(
                        section="narrative.opendart",
                        provider=self.provider_name,
                        message=f"OpenDART unreachable ({type(exc).__name__}); using Naver disclosures.",
                        fallback_used=True,
                    )
                )
                break

        return items
