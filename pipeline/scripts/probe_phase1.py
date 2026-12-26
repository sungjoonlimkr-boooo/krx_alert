"""Interactive CLI probe to inspect live Phase 1 data collection output."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.providers import NaverDataProvider, OpenDartProvider
from src.utils.calendar_krx import is_krx_trading_day


def main() -> None:
    t0 = time.perf_counter()
    provider = NaverDataProvider()

    is_open, cal_reason = is_krx_trading_day(http_client=provider.http, live_probe=True)
    print(f"[1] KRX Trading Day Check : is_open={is_open} ({cal_reason})")

    pulse, status = provider.fetch_market_pulse(is_market_close=False)
    print(
        f"[2] Market Pulse ({status}) : "
        f"KOSPI {pulse.kospi.price:,.2f} ({pulse.kospi.change_pct:+.2f}%, "
        f"상승 {pulse.kospi.breadth.rising}/하락 {pulse.kospi.breadth.falling}, "
        f"외인 {pulse.kospi.investor_flow.foreign_100m:+,.0f}억 / 기관 {pulse.kospi.investor_flow.institution_100m:+,.0f}억) | "
        f"KOSDAQ {pulse.kosdaq.price:,.2f} ({pulse.kosdaq.change_pct:+.2f}%) | "
        f"USD/KRW {pulse.usd_krw.rate if pulse.usd_krw else 0:,.2f}"
    )

    kospi_tv = [
        s
        for s in provider.fetch_money_flow_rankings("KOSPI", "TRADING_VALUE", limit=15)
        if not s.is_etf_etn_spac
    ][:5]
    print(
        "[3] KOSPI 거래대금 TOP 5 (ETF/스팩 제외): "
        + ", ".join(f"{s.name}({s.trading_value_100m:,.0f}억, {s.change_pct:+.2f}%)" for s in kospi_tv)
    )

    kosdaq_vs = [
        s
        for s in provider.fetch_money_flow_rankings("KOSDAQ", "VOLUME_SURGE", limit=15)
        if not s.is_etf_etn_spac
    ][:5]
    print(
        "[4] KOSDAQ 거래량급증 TOP 5 (ETF/스팩 제외): "
        + ", ".join(f"{s.name}(전일대비 {s.volume_surge_pct:,.0f}%, {s.change_pct:+.2f}%)" for s in kosdaq_vs)
    )

    industries = provider.fetch_sector_groups("INDUSTRY", limit=5)
    themes = provider.fetch_sector_groups("THEME", limit=5)
    print(
        "[5] 강세 업종 TOP 3: "
        + ", ".join(f"{g.name}({g.avg_change_pct:+.2f}%, 상승 {g.rising_count}/{g.total_count})" for g in industries[:3])
    )
    print(
        "[6] 강세 테마 TOP 3: "
        + ", ".join(f"{g.name}({g.avg_change_pct:+.2f}%, 상승 {g.rising_count}/{g.total_count})" for g in themes[:3])
    )

    foreign_top = [
        s
        for s in provider.fetch_investor_top_stocks("KOSPI", "FOREIGN", limit=15)
        if not s.is_etf_etn_spac
    ][:5]
    inst_top = [
        s
        for s in provider.fetch_investor_top_stocks("KOSPI", "INSTITUTION", limit=15)
        if not s.is_etf_etn_spac
    ][:5]
    print("[7] KOSPI 외인 순매수 상위: " + ", ".join(f"{s.name}({s.change_pct:+.2f}%)" for s in foreign_top))
    print("[8] KOSPI 기관 순매수 상위: " + ", ".join(f"{s.name}({s.change_pct:+.2f}%)" for s in inst_top))

    ohlcv = provider.fetch_daily_ohlcv("005930", count=250)
    trend = provider.fetch_stock_investor_trend("005930", days=20)
    discs = provider.fetch_stock_disclosures("005930", stock_name="삼성전자", limit=3)
    news = provider.fetch_stock_news("005930", stock_name="삼성전자", limit=3)
    print(
        f"[9] 삼성전자(005930) 상세 수집: 일봉 {len(ohlcv)}캔들 ({ohlcv.iloc[0]['date']} ~ {ohlcv.iloc[-1]['date']}), "
        f"수급시계열 {len(trend)}일, 공시 {len(discs)}건, 뉴스 {len(news)}건"
    )

    dart = OpenDartProvider()
    if dart.is_configured:
        dart_items = dart.fetch_today_disclosures(page_count=10)
        print(
            f"[10] OpenDART 연동 점검: 수집 {len(dart_items)}건, 경고 {len(dart.warnings)}건 "
            + (f"({dart.warnings[0].message})" if dart.warnings else "(정상)")
        )

    elapsed = time.perf_counter() - t0
    print(f"\nPhase 1 Live Probe Completed in {elapsed:.2f}s (provider warnings: {len(provider.warnings)})")


if __name__ == "__main__":
    main()
