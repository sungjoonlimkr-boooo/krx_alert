"""Korean Stock Market (KRX) trading day & holiday verification.

Prevents unnecessary snapshot overwrites on:
1. Weekends (Saturday / Sunday)
2. Fixed statutory public holidays & KRX year-end market closure (Dec 31)
3. Lunar holidays (설날/추석/부처님오신날), substitute holidays (대체공휴일),
   and temporary closures (임시휴장일) via live KRX/Naver KOSPI trading date verification.
"""

from __future__ import annotations

import datetime as dt
import logging
import re

from src.config import KST
from src.utils.http import PoliteHttpClient

logger = logging.getLogger(__name__)

# Fixed-date Korean statutory holidays + KRX annual year-end closing day (12-31)
FIXED_KRX_HOLIDAYS_MMDD: dict[tuple[int, int], str] = {
    (1, 1): "신정 (New Year's Day)",
    (3, 1): "삼일절 (Independence Movement Day)",
    (5, 1): "근로자의 날 (Labor Day — KRX Closed)",
    (5, 5): "어린이날 (Children's Day)",
    (6, 6): "현충일 (Memorial Day)",
    (8, 15): "광복절 (Liberation Day)",
    (10, 3): "개천절 (National Foundation Day)",
    (10, 9): "한글날 (Hangul Day)",
    (12, 25): "성탄절 (Christmas Day)",
    (12, 31): "연말 휴장일 (KRX Year-End Closing Day)",
}

FCHART_ITEM_RE = re.compile(r'<item\s+data="(\d{8})\|')


def check_static_krx_holiday(target_date: dt.date) -> tuple[bool, str | None]:
    """Fast offline check for weekends and fixed-date KRX holidays.

    Returns:
        (is_holiday, reason)
    """
    if target_date.weekday() >= 5:
        day_name = "Saturday" if target_date.weekday() == 5 else "Sunday"
        return True, f"Weekend ({day_name})"

    reason = FIXED_KRX_HOLIDAYS_MMDD.get((target_date.month, target_date.day))
    if reason is not None:
        return True, reason

    return False, None


def is_krx_trading_day(
    target_date: dt.date | None = None,
    *,
    http_client: PoliteHttpClient | None = None,
    live_probe: bool = True,
) -> tuple[bool, str]:
    """Determine whether `target_date` is an active KRX trading day.

    When `live_probe=True` and KST time is after 09:05 on `target_date` (or `target_date`
    is in the past), this queries Naver's KOSPI daily chart (`fchart`) to confirm that
    a KOSPI daily bar actually exists for `target_date`. This reliably catches Lunar
    holidays, substitute holidays, and ad-hoc temporary closures without external keys.

    Returns:
        (is_trading_day, reason_or_status)
    """
    now_kst = dt.datetime.now(tz=KST)
    date_to_check = target_date or now_kst.date()

    is_holiday, static_reason = check_static_krx_holiday(date_to_check)
    if is_holiday:
        return False, static_reason or "Static holiday"

    if not live_probe:
        return True, "Weekday (offline check)"

    # Only probe live bar existence if checking a past date, or today after 09:05 KST
    if date_to_check > now_kst.date():
        return True, "Future weekday"
    if date_to_check == now_kst.date() and (now_kst.hour, now_kst.minute) < (9, 5):
        return True, "Pre-market weekday (before 09:05 KST)"

    client = http_client or PoliteHttpClient()
    ymd = date_to_check.strftime("%Y%m%d")

    try:
        xml_text = client.get_text(
            "https://fchart.stock.naver.com/sise.nhn",
            params={"symbol": "KOSPI", "timeframe": "day", "count": 10, "requestType": 0},
            referer="https://finance.naver.com/",
            encoding_hint="euc-kr",
        )
        recent_dates = FCHART_ITEM_RE.findall(xml_text)
        if recent_dates:
            if ymd in recent_dates:
                return True, f"Verified active KRX trading bar ({ymd})"
            # If checking today or a date within the last 10 calendar days and bar is absent -> holiday!
            oldest_bar = dt.datetime.strptime(recent_dates[0], "%Y%m%d").date()
            if date_to_check >= oldest_bar:
                return (
                    False,
                    f"Market closed / holiday (no KOSPI session bar for {ymd}; latest={recent_dates[-1]})",
                )
    except Exception as exc:
        logger.warning("Live holiday probe failed (%s); falling back to static calendar.", exc)

    return True, "Weekday (fallback after probe warning)"
