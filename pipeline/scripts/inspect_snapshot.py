"""CLI inspector summarizing generated `latest.json` & `manifest.json` outputs."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import DEFAULT_OUTPUT_DIR
from src.schemas import MarketSnapshot, SnapshotManifest


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT_DIR
    latest_path = out_dir / "latest.json"
    manifest_path = out_dir / "manifest.json"

    snap = MarketSnapshot.model_validate_json(latest_path.read_text(encoding="utf-8"))
    manifest = SnapshotManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    size_kb = latest_path.stat().st_size / 1024.0

    print(
        f"=== KRX Pulse Snapshot Verified ({latest_path.name}: {size_kb:,.1f} KB) ===\n"
        f"Date / Slot   : {snap.meta.date} [{snap.meta.slot_label}] "
        f"(prev_slot={snap.meta.previous_slot}, close={snap.meta.is_market_close}, status={snap.meta.market_status})\n"
        f"Universe / Sec: {snap.meta.universe_size} stocks scanned in {snap.meta.elapsed_sec:.2f}s "
        f"(warnings={len(snap.meta.warnings)})\n"
        f"Manifest      : {len(manifest.dates)} trading day(s), slots="
        + ", ".join(f"{d.date}:[{','.join(s.slot for s in d.slots)}]" for d in manifest.dates)
    )

    kp = snap.market_pulse.kospi
    kq = snap.market_pulse.kosdaq
    fx = snap.market_pulse.usd_krw
    print(
        f"\n[1] Market Pulse\n"
        f"  - KOSPI  : {kp.price:,.2f} ({kp.change_pct:+.2f}%) | 상승 {kp.breadth.rising} / 하락 {kp.breadth.falling} "
        f"| 외인 {kp.investor_flow.foreign_100m:+,.0f}억 · 기관 {kp.investor_flow.institution_100m:+,.0f}억\n"
        f"  - KOSDAQ : {kq.price:,.2f} ({kq.change_pct:+.2f}%) | 상승 {kq.breadth.rising} / 하락 {kq.breadth.falling} "
        f"| 외인 {kq.investor_flow.foreign_100m:+,.0f}억 · 기관 {kq.investor_flow.institution_100m:+,.0f}억\n"
        f"  - USD/KRW: {fx.rate if fx else 0:,.2f} ({fx.change_pct if fx else 0:+.2f}%)"
    )

    print(f"\n[2] Confluence Radar (2개 이상 조건 동시 충족: 총 {len(snap.confluence_radar)}종목)")
    for c in snap.confluence_radar[:6]:
        delta_tag = f"streak={c.delta.streak_slots}" if c.delta else ""
        print(
            f"  - [{c.confluence_score:4.1f}점 | {c.pillar_count}축] {c.name}({c.code}, {c.change_pct:+.2f}%) "
            f"{c.matched_pillars} ({delta_tag})\n      => {c.rationale}"
        )

    print(
        f"\n[3] Money Flow & Leading Sectors "
        f"(거래대금 {len(snap.money_flow.trading_value_top)}개, "
        f"거래량급증 {len(snap.money_flow.volume_surge_top)}개, "
        f"주도섹터 {len(snap.money_flow.leading_sectors)}개)"
    )
    for sec in snap.money_flow.leading_sectors[:5]:
        leaders = ", ".join(f"{l.name}({l.change_pct:+.1f}%)" for l in sec.leaders)
        print(
            f"  - [{sec.money_flow_score:4.1f}점 | {sec.group_type}] {sec.name} "
            f"(평균 {sec.avg_change_pct:+.2f}%, 상승비율 {sec.breadth_ratio * 100:.0f}%, "
            f"거래대금 {sec.total_trading_value_100m:,.0f}억) -> 대장주: {leaders}"
        )

    print(
        f"\n[4] Smart Money (provisional={snap.smart_money.is_provisional}, 포착 {len(snap.smart_money.items)}종목)"
    )
    for sm in snap.smart_money.items[:5]:
        print(
            f"  - [{sm.smart_money_score:4.1f}점] {sm.name}({sm.code}) badges={sm.badges} "
            f"| 합산 {sm.combined_net_buy_100m:+,.1f}억 (시총대비 {sm.intensity_pct_of_mcap:.2f}%, "
            f"외인연속 {sm.foreign_streak_days}일/기관연속 {sm.inst_streak_days}일)"
        )

    p = snap.patterns
    print(
        f"\n[5] Technical Patterns (mode={p.scan_mode} | "
        f"VCP={len(p.vcp_candidates)}, Breakout={len(p.breakout_candidates)}, Base={len(p.base_candidates)})"
    )
    for label, lst in (
        ("VCP", p.vcp_candidates[:2]),
        ("BREAKOUT", p.breakout_candidates[:2]),
        ("BASE", p.base_candidates[:2]),
    ):
        for item in lst:
            print(f"  - [{label} {item.score:4.1f}점] {item.name}({item.code}, {item.change_pct:+.2f}%): {item.summary}")

    n = snap.narrative
    print(
        f"\n[6] Narrative & Catalyst (공시 {len(n.disclosures)}건, 핵심 내러티브 TOP {len(n.narratives)})"
    )
    for nar in n.narratives:
        print(f"  - #{nar.rank} {nar.title} ({nar.article_count}건): {nar.summary}")
    tagged_discs = [d for d in n.disclosures if d.tags][:4]
    for d in tagged_discs:
        print(f"  - [공시/{d.sentiment}] {d.name}: {d.title} -> {d.tags} ({d.published_at})")

    sample_detail = next((v for v in snap.stock_details.values() if len(v.ohlcv) >= 100), None)
    print(
        f"\n[7] Detail Drawer Dictionary: {len(snap.stock_details)} tickers indexed"
        + (
            f" (sample {sample_detail.name}: {len(sample_detail.ohlcv)} OHLCV bars, "
            f"{len(sample_detail.investor_20d)} investor pts, tags={sample_detail.signal_tags})"
            if sample_detail
            else ""
        )
    )


if __name__ == "__main__":
    main()
