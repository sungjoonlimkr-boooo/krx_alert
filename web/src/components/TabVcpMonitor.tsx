import { useEffect, useMemo, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  createChart,
  type IChartApi,
  type Time,
} from "lightweight-charts";
import {
  ExternalLink,
  Layers,
  PanelRightOpen,
  Search,
  ShieldAlert,
} from "lucide-react";
import type {
  MarketSnapshot,
  OhlcvBar,
  StockDetailPayload,
  VcpFitGrade,
  VcpMonitorItem,
  VcpMonitorSection,
  VcpSourceKind,
  VcpStageCategory,
  VcpTrackType,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxBgBadgeClass,
} from "../lib/format";

interface TabVcpMonitorProps {
  snapshot: MarketSnapshot;
  onSelectStock: (code: string) => void;
}

type MaPreset = "STAGE2" | "CONVERGENCE";
type StageFilter = "ALL" | "CANDIDATES" | VcpStageCategory;
type SourceFilter = "ALL" | VcpSourceKind;
type TrackFilter = "ALL" | VcpTrackType;

function roundKrxTick(price: number): number {
  if (price <= 0) return 0;
  let tick = 1;
  if (price >= 500_000) tick = 1000;
  else if (price >= 200_000) tick = 500;
  else if (price >= 50_000) tick = 100;
  else if (price >= 20_000) tick = 50;
  else if (price >= 5_000) tick = 10;
  else if (price >= 2_000) tick = 5;
  return Math.round(price / tick) * tick;
}

function computeMovingAverage(
  bars: OhlcvBar[],
  period: number
): { time: Time; value: number }[] {
  if (bars.length < period) return [];
  const out: { time: Time; value: number }[] = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].close;
    if (i >= period) sum -= bars[i - period].close;
    if (i >= period - 1) {
      out.push({
        time: bars[i].time as Time,
        value: Math.round((sum / period) * 100) / 100,
      });
    }
  }
  return out;
}

function computeVolumeMa(
  bars: OhlcvBar[],
  period: number
): { time: Time; value: number }[] {
  if (bars.length < period) return [];
  const out: { time: Time; value: number }[] = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].volume;
    if (i >= period) sum -= bars[i - period].volume;
    if (i >= period - 1) {
      out.push({
        time: bars[i].time as Time,
        value: Math.round(sum / period),
      });
    }
  }
  return out;
}

const TRACK_DISPLAY_LABELS: Record<VcpTrackType, string> = {
  TRACK_1_STAGE2: "트랙1 · Stage 2 정배열",
  TRACK_2_MA_CONVERGENCE: "트랙2 · 바닥·3선 수렴",
  TRACK_3_TIGHT_FLAG: "트랙3 · 2~3일 플래그",
};

const REASON_CODE_DESCRIPTIONS: Record<string, string> = {
  CHASE_EXCEEDED: "현재가가 최악 추격가(+2%)를 초과하여 추격 매수 금지",
  STOP_TOO_WIDE: "최악 진입가 기준 손절폭이 8% 상한을 초과함",
  LOW_RR_RESISTANCE: "상단 저항선까지 손익비가 최소 2R 기준에 미달함",
  EVENT_RISK_HOLD: "7일 이내 실적·주요 이벤트 예정으로 진입 보류",
  FX_RATE_MISSING: "USD/KRW 환율 누락으로 원화 종목 통합 계산 보류",
  HEAT_LIMIT_EXCEEDED: "포트폴리오 총 리스크(Heat 6%) 한도 초과",
  SECTOR_CAP_EXCEEDED: "동일 섹터 비중 30% 상한 초과",
  POSITION_CAP_EXCEEDED: "단일 종목 비중 10% 상한 초과",
  RISK_BUDGET_INSUFFICIENT: "1R 리스크 예산 대비 주문 가능 수량이 0주",
  INVALID_STOP_LEVEL: "손절가가 진입가 이상이거나 유효하지 않은 가격",
  VCP_NOT_FORMED: "3트랙 VCP 수축·이평·거래량 패턴 조건 미달",
  BELOW_PIVOT_WATCH: "현재가가 피벗 아래에 있어 베이스 형성 대기 중",
  BELOW_PIVOT_FORMING: "현재가가 피벗 아래에서 베이스 수축 진행 중",
  VDU_DEVELOPING: "거래량 건조(VDU ≤ 0.78x)가 아직 완성되지 않음",
  TREND_BROKEN: "50일·20일 이동평균선 아래로 추세 이탈",
  OVEREXTENDED_50DMA: "50일선 대비 이격이 과열(+24% 이상) 상태",
  CROWDED_OVEREXTENDED_50DMA: "50일선 대비 단기 과열 이격 경고",
  MOMENTUM_CRASH_VOL_SPIKE: "최근 변동성 급등으로 모멘텀 급락 위험 감지",
  DATA_MISSING: "일봉 OHLCV 가격 데이터 누락",
  INSUFFICIENT_HISTORY: "모멘텀·패턴 판별에 필요한 일봉 기간 부족",
  ILLIQUID_TICKER: "평균 거래대금이 최소 유동성 기준 미달",
  NEGATIVE_TSMOM: "시계열 모멘텀(TSMOM)이 음수 구간",
  MOMENTUM_RANK_LOW: "워치리스트 횡단면 모멘텀 순위(상위 40%) 미달",
};

function computeMinerviniContractions(
  bars: OhlcvBar[],
  lookback = 90
): { count: number; depths: number[] } {
  const n = bars.length;
  if (n < 12) return { count: 0, depths: [] };
  const slice = bars.slice(-Math.min(lookback, n));
  const m = slice.length;
  const searchEnd = Math.max(6, m - 3);
  let peakIdx = 0;
  for (let i = 1; i < searchEnd; i++) {
    if (slice[i].high > slice[peakIdx].high) peakIdx = i;
  }

  const extrema: { kind: "H" | "L"; idx: number; val: number }[] = [
    { kind: "H", idx: peakIdx, val: slice[peakIdx].high },
  ];

  for (let i = peakIdx + 1; i < m; i++) {
    const r = i >= m - 4 ? 1 : 2;
    const lo = Math.max(peakIdx, i - r);
    const hi = Math.min(m, i + r + 1);
    let maxH = -Infinity;
    let minL = Infinity;
    for (let j = lo; j < hi; j++) {
      if (slice[j].high > maxH) maxH = slice[j].high;
      if (slice[j].low < minL) minL = slice[j].low;
    }
    const isPeak = slice[i].high >= maxH;
    const isTrough = slice[i].low <= minL;
    const last = extrema[extrema.length - 1];
    if (isPeak && !isTrough) {
      if (last.kind === "H") {
        if (slice[i].high >= last.val) extrema[extrema.length - 1] = { kind: "H", idx: i, val: slice[i].high };
      } else {
        extrema.push({ kind: "H", idx: i, val: slice[i].high });
      }
    } else if (isTrough && !isPeak) {
      if (last.kind === "L") {
        if (slice[i].low <= last.val) extrema[extrema.length - 1] = { kind: "L", idx: i, val: slice[i].low };
      } else {
        extrema.push({ kind: "L", idx: i, val: slice[i].low });
      }
    }
  }

  const tailLast = extrema[extrema.length - 1];
  if (tailLast.kind === "H" && tailLast.idx < m - 1) {
    let minIdx = tailLast.idx + 1;
    for (let j = tailLast.idx + 2; j < m; j++) {
      if (slice[j].low < slice[minIdx].low) minIdx = j;
    }
    extrema.push({ kind: "L", idx: minIdx, val: slice[minIdx].low });
  }

  const waves: number[] = [];
  for (let i = 0; i < extrema.length - 1; i++) {
    const a = extrema[i];
    const b = extrema[i + 1];
    if (a.kind === "H" && b.kind === "L" && a.val > 0 && a.val >= b.val) {
      const d = Math.round(((a.val - b.val) / a.val) * 1000) / 10;
      const isLastPair = i >= extrema.length - 2;
      if (d >= 1.0 || (isLastPair && d >= 0.5)) waves.push(d);
    }
  }

  if (waves.length === 0) {
    const sub = slice.slice(peakIdx);
    const maxH = Math.max(...sub.map((b) => b.high));
    const minL = Math.min(...sub.map((b) => b.low));
    const fb = maxH > 0 ? Math.round(((maxH - minL) / maxH) * 1000) / 10 : 0;
    return fb >= 0.5 ? { count: 1, depths: [fb] } : { count: 0, depths: [] };
  }

  const chain: number[] = [waves[waves.length - 1]];
  for (let i = waves.length - 2; i >= 0 && chain.length < 6; i--) {
    if (waves[i] >= chain[0] * 0.92) {
      chain.unshift(waves[i]);
    } else {
      break;
    }
  }
  while (chain.length >= 2 && chain[0] <= chain[chain.length - 1] * 1.05) {
    chain.shift();
  }
  return { count: chain.length, depths: chain };
}

/**
 * Client-side fallback derivation for historical snapshots saved before `vcp_monitor` was added.
 */
function deriveLegacyVcpSection(snapshot: MarketSnapshot): VcpMonitorSection {
  const map = new Map<
    string,
    {
      detail: StockDetailPayload;
      kinds: Set<VcpSourceKind>;
      badges: string[];
      peakTv: number;
      peakVs: number;
    }
  >();

  const upsert = (
    code: string,
    kind: VcpSourceKind,
    badge: string,
    tv: number,
    vs: number
  ) => {
    const det = snapshot.stock_details[code];
    if (!det || det.security_type !== "STOCK" || det.ohlcv.length < 30) return;
    const cur = map.get(code);
    if (!cur) {
      map.set(code, {
        detail: det,
        kinds: new Set([kind]),
        badges: [badge],
        peakTv: tv,
        peakVs: vs,
      });
    } else {
      cur.kinds.add(kind);
      if (!cur.badges.includes(badge) && cur.badges.length < 4) {
        cur.badges.push(badge);
      }
      cur.peakTv = Math.max(cur.peakTv, tv);
      cur.peakVs = Math.max(cur.peakVs, vs);
    }
  };

  for (const sec of snapshot.money_flow.leading_sectors.slice(0, 10)) {
    for (const ldr of sec.leaders) {
      upsert(ldr.code, "LEADING_SECTOR", `주도섹터:${sec.name}`, ldr.trading_value_100m, 0);
    }
  }
  for (const row of snapshot.money_flow.trading_value_top) {
    if (!row.is_etf_etn_spac) {
      upsert(row.code, "TRADING_VALUE", "거래대금TOP", row.trading_value_100m, row.volume_surge_pct);
    }
  }
  for (const row of snapshot.money_flow.volume_surge_top) {
    if (!row.is_etf_etn_spac && row.trading_value_100m >= 25) {
      upsert(
        row.code,
        "VOLUME_SURGE",
        `거래량급증(${Math.round(row.volume_surge_pct)}%)`,
        row.trading_value_100m,
        row.volume_surge_pct
      );
    }
  }
  for (const sm of snapshot.smart_money.items.slice(0, 18)) {
    if (sm.badges.includes("DUAL_BUY") || sm.badges.includes("ACCUM_STREAK")) {
      upsert(sm.code, "SMART_MONEY", "외인·기관수급", sm.trading_value_100m, 0);
    }
  }

  const items: VcpMonitorItem[] = [];
  for (const { detail, kinds, badges, peakTv, peakVs } of map.values()) {
    const bars = detail.ohlcv;
    const n = bars.length;
    const price = detail.price;
    const depth = (slice: OhlcvBar[]) => {
      const hi = Math.max(...slice.map((b) => b.high));
      const lo = Math.min(...slice.map((b) => b.low));
      return hi > 0 ? Math.round(((hi - lo) / hi) * 10000) / 100 : 0;
    };
    const c20 = depth(bars.slice(-20));
    const c10 = depth(bars.slice(-10));
    const c5 = depth(bars.slice(-5));
    const hl =
      Math.min(...bars.slice(-5).map((b) => b.low)) >
      Math.min(...bars.slice(-20, -5).map((b) => b.low));

    const vol30 =
      bars.slice(-Math.min(30, n)).reduce((s, b) => s + b.volume, 0) /
      Math.min(30, n);
    const v5 = bars.slice(-5).reduce((s, b) => s + b.volume, 0) / 5;
    const v5Pre = bars.slice(-6, -1).reduce((s, b) => s + b.volume, 0) / 5;
    const vdu = vol30 > 0 ? Math.round((Math.min(v5, v5Pre) / vol30) * 100) / 100 : null;
    const latestVolRatio =
      vol30 > 0 ? Math.round((bars[n - 1].volume / vol30) * 100) / 100 : null;

    const ma = (p: number) =>
      n >= p
        ? bars.slice(-p).reduce((s, b) => s + b.close, 0) / p
        : null;
    const ma5 = ma(5) ?? price;
    const ma10 = ma(10) ?? price;
    const ma20 = ma(20) ?? price;
    const ma50 = ma(50);
    const ma150 = ma(150);
    const maSpread =
      Math.round(
        ((Math.max(ma5, ma10, ma20) - Math.min(ma5, ma10, ma20)) /
          Math.max(1, Math.min(ma5, ma10, ma20))) *
          10000
      ) / 100;

    // Impulse + 3d pause check
    const impSlice = bars.slice(-13, -3);
    const pauseSlice = bars.slice(-3);
    const impLow = Math.min(...impSlice.map((b) => b.low));
    const impHigh = Math.max(...impSlice.map((b) => b.high));
    const impGain = impLow > 0 ? Math.round(((impHigh - impLow) / impLow) * 10000) / 100 : 0;
    const pauseRange = depth(pauseSlice);

    let track: VcpTrackType = "TRACK_1_STAGE2";
    let fit: VcpFitGrade = "형성 대기";
    const contracting = c20 + 0.4 >= c10 && c10 + 0.4 >= c5 && c5 <= c20 * 0.85;
    const vduOk = (vdu !== null && vdu <= 0.78) || (latestVolRatio !== null && latestVolRatio >= 1.4);

    if (impGain >= 6.5 && pauseRange <= 4.5 && price >= ma20) {
      track = "TRACK_3_TIGHT_FLAG";
      fit = vduOk ? "강함" : "관찰 필요";
    } else if (ma50 && ma150 && price >= ma50 * 0.985 && ma50 >= ma150 * 0.985 && (contracting || hl)) {
      track = "TRACK_1_STAGE2";
      fit = contracting && hl && vduOk ? "강함" : "관찰 필요";
    } else if (maSpread <= 6.0 && price >= Math.min(ma5, ma10, ma20) * 0.985) {
      track = "TRACK_2_MA_CONVERGENCE";
      fit = maSpread <= 5.0 && hl && vduOk ? "강함" : "관찰 필요";
    }

    const rawPivot =
      track === "TRACK_3_TIGHT_FLAG"
        ? Math.max(impHigh, ...pauseSlice.map((b) => b.high))
        : Math.max(...bars.slice(-14).map((b) => b.high));
    const rawLow =
      track === "TRACK_3_TIGHT_FLAG"
        ? Math.min(...pauseSlice.map((b) => b.low))
        : Math.min(...bars.slice(-6).map((b) => b.low));

    const pivot = Math.max(roundKrxTick(rawPivot), roundKrxTick(price * 0.96));
    const sig = Math.max(pivot, roundKrxTick(pivot * 1.001));
    const wst = roundKrxTick(pivot * 1.02);
    let stp = roundKrxTick(Math.min(rawLow, pivot) * 0.99);
    if (stp >= sig) stp = roundKrxTick(sig * 0.96);

    const rSig = Math.max(1, sig - stp);
    const rWst = Math.max(1, wst - stp);
    const riskPct = Math.round((rWst / wst) * 10000) / 100;
    const distPct = Math.round(((price - pivot) / pivot) * 10000) / 100;

    const reasons: string[] = [];
    if (price > wst) reasons.push("CHASE_EXCEEDED");
    if (riskPct > 8.0) reasons.push("STOP_TOO_WIDE");
    if (distPct < -3.8) reasons.push("BELOW_PIVOT_FORMING");
    if (!vduOk) reasons.push("VDU_DEVELOPING");

    let stage: VcpStageCategory = "FORMING";
    if (price > wst || (ma50 && price < ma50 * 0.93 && price < ma20 * 0.95)) {
      stage = "INVALIDATED";
    } else if (fit === "강함" && riskPct <= 8.0 && distPct >= -3.8) {
      stage = "ACTIONABLE";
    } else if (fit !== "형성 대기" && riskPct <= 8.0 && distPct >= -4.8) {
      stage = "REVALIDATION";
    }

    const minervini = computeMinerviniContractions(bars);

    items.push({
      code: detail.code,
      name: detail.name,
      market: detail.market,
      sector_name: detail.sector_name,
      price,
      change_pct: detail.change_pct,
      trading_value_100m: detail.trading_value_100m,
      market_cap_100m: detail.market_cap_100m,
      first_detected_date: snapshot.meta.date,
      last_signal_date: snapshot.meta.date,
      tracked_days: 1,
      is_today_signal: true,
      source_kinds: Array.from(kinds),
      source_badges: badges,
      peak_trading_value_100m: peakTv,
      peak_volume_surge_pct: peakVs,
      track,
      track_label: TRACK_DISPLAY_LABELS[track],
      fit_grade: fit,
      stage,
      vcp_score:
        (fit === "강함" ? 84 : fit === "관찰 필요" ? 72 : 56) +
        (riskPct <= 8 ? 8 : 0),
      pivot_price: pivot,
      signal_entry: sig,
      worst_entry: wst,
      stop_price: stp,
      target_2r: roundKrxTick(sig + 2 * rSig),
      target_3r: roundKrxTick(sig + 3 * rSig),
      risk_pct_worst: riskPct,
      distance_to_pivot_pct: distPct,
      contraction_20d_pct: c20,
      contraction_10d_pct: c10,
      contraction_5d_pct: c5,
      minervini_contractions: minervini.count,
      minervini_depths_pct: minervini.depths,
      higher_lows: hl,
      vdu_ratio: vdu,
      latest_vol_ratio: latestVolRatio,
      rsi_14: null,
      ma_spread_pct: maSpread,
      impulse_gain_10d_pct: impGain,
      pause_range_3d_pct: pauseRange,
      reason_codes: reasons,
      summary_note: `수축 ${c20.toFixed(1)}%→${c10.toFixed(1)}%→${c5.toFixed(1)}% · VDU ${vdu ?? "-"}x · 손절폭 ${riskPct.toFixed(1)}%`,
    });
  }

  const stageRank: Record<VcpStageCategory, number> = {
    ACTIONABLE: 4,
    REVALIDATION: 3,
    FORMING: 2,
    INVALIDATED: 1,
  };
  items.sort(
    (a, b) =>
      stageRank[b.stage] - stageRank[a.stage] ||
      b.vcp_score - a.vcp_score ||
      b.peak_trading_value_100m - a.peak_trading_value_100m
  );

  return {
    pool_size: items.length,
    today_inflow_count: items.length,
    actionable_count: items.filter((x) => x.stage === "ACTIONABLE").length,
    revalidation_count: items.filter((x) => x.stage === "REVALIDATION").length,
    forming_count: items.filter((x) => x.stage === "FORMING").length,
    items,
  };
}

function stageBadgeMeta(stage: VcpStageCategory): { label: string; cls: string } {
  switch (stage) {
    case "ACTIONABLE":
      return {
        label: "Actionable Orders",
        cls: "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40",
      };
    case "REVALIDATION":
      return {
        label: "Revalidation",
        cls: "bg-amber-500/20 text-amber-300 border border-amber-500/40",
      };
    case "FORMING":
      return {
        label: "Watchlist",
        cls: "bg-sky-500/15 text-sky-300 border border-sky-500/35",
      };
    default:
      return {
        label: "Rejected / Constrained",
        cls: "bg-rose-500/15 text-rose-300 border border-rose-500/35",
      };
  }
}

export function TabVcpMonitor({ snapshot, onSelectStock }: TabVcpMonitorProps) {
  const vcpData: VcpMonitorSection = useMemo(() => {
    if (snapshot.vcp_monitor && snapshot.vcp_monitor.items.length > 0) {
      return snapshot.vcp_monitor;
    }
    return deriveLegacyVcpSection(snapshot);
  }, [snapshot]);

  const [stageFilter, setStageFilter] = useState<StageFilter>("ALL");
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("ALL");
  const [trackFilter, setTrackFilter] = useState<TrackFilter>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [selectedCode, setSelectedCode] = useState<string>("");
  const [maPreset, setMaPreset] = useState<MaPreset>("STAGE2");
  const [zoomBars, setZoomBars] = useState<number>(120);

  // Browser-local KRW account sizing simulator (never sent to any server)
  const [equityManwon, setEquityManwon] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("krx_vcp_equity_manwon"));
      return v >= 100 ? v : 10000; // Default 1억원 (10,000만원)
    } catch {
      return 10000;
    }
  });
  const [riskPct, setRiskPct] = useState<number>(() => {
    try {
      const v = Number(localStorage.getItem("krx_vcp_risk_pct"));
      return v >= 0.1 && v <= 3.0 ? v : 0.75;
    } catch {
      return 0.75;
    }
  });

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return vcpData.items.filter((item) => {
      if (stageFilter === "CANDIDATES") {
        if (item.stage !== "ACTIONABLE" && item.stage !== "REVALIDATION") return false;
      } else if (stageFilter !== "ALL" && item.stage !== stageFilter) {
        return false;
      }
      if (sourceFilter !== "ALL" && !item.source_kinds.includes(sourceFilter)) {
        return false;
      }
      if (trackFilter !== "ALL" && item.track !== trackFilter) {
        return false;
      }
      if (q) {
        const hay = `${item.code} ${item.name} ${item.sector_name} ${item.source_badges.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [vcpData.items, stageFilter, sourceFilter, trackFilter, searchQuery]);

  useEffect(() => {
    if (
      filteredItems.length > 0 &&
      (!selectedCode || !filteredItems.some((x) => x.code === selectedCode))
    ) {
      const next = filteredItems[0];
      setSelectedCode(next.code);
      setMaPreset(next.track === "TRACK_2_MA_CONVERGENCE" ? "CONVERGENCE" : "STAGE2");
    }
  }, [filteredItems, selectedCode]);

  const activeItem = useMemo(
    () =>
      filteredItems.find((x) => x.code === selectedCode) ??
      vcpData.items.find((x) => x.code === selectedCode) ??
      null,
    [filteredItems, vcpData.items, selectedCode]
  );

  const calcOrderSizing = (item: VcpMonitorItem) => {
    const equityKrw = Math.max(1_000_000, equityManwon * 10_000);
    const riskBudgetKrw = equityKrw * (riskPct / 100);
    const maxPosKrw = equityKrw * 0.1; // 10% single-position cap
    const rWorst = item.worst_entry - item.stop_price;
    if (
      rWorst <= 0 ||
      item.worst_entry <= 0 ||
      item.stage === "INVALIDATED" ||
      item.risk_pct_worst > 8.0
    ) {
      return { qty: 0, posManwon: 0, riskManwon: 0, weightPct: 0, heatPct: 0 };
    }
    const qRisk = Math.floor(riskBudgetKrw / rWorst);
    const qPos = Math.floor(maxPosKrw / item.worst_entry);
    const qty = Math.max(0, Math.min(qRisk, qPos));
    const posKrw = qty * item.worst_entry;
    const riskKrw = qty * rWorst;
    return {
      qty,
      posManwon: Math.round(posKrw / 10_000),
      riskManwon: Math.round((riskKrw / 10_000) * 10) / 10,
      weightPct: Math.round((posKrw / equityKrw) * 1000) / 10,
      heatPct: Math.round((riskKrw / equityKrw) * 10000) / 100,
    };
  };

  const totalCandidateHeatPct = useMemo(() => {
    return vcpData.items
      .filter((x) => x.stage === "ACTIONABLE" || x.stage === "REVALIDATION")
      .reduce((acc, x) => acc + calcOrderSizing(x).heatPct, 0);
  }, [vcpData.items, equityManwon, riskPct]);

  // Interactive Lightweight Charts Candlestick + Volume + 30D Vol MA + VCP R/R PriceLines
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const container = chartContainerRef.current;
    if (!container || !activeItem) return;
    const detail = snapshot.stock_details[activeItem.code];
    const allBars = detail?.ohlcv ?? [];
    if (allBars.length === 0) return;

    const chart: IChartApi = createChart(container, {
      width: container.clientWidth || 640,
      height: 410,
      layout: {
        background: { type: ColorType.Solid, color: "#0e141d" },
        textColor: "#94a3b8",
        fontFamily: "JetBrains Mono, Pretendard, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#182230" },
        horzLines: { color: "#182230" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: "#1f2a38",
        scaleMargins: { top: 0.08, bottom: 0.25 },
      },
      timeScale: {
        borderColor: "#1f2a38",
        timeVisible: false,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#f04452",
      downColor: "#3b82f6",
      borderUpColor: "#f04452",
      borderDownColor: "#3b82f6",
      wickUpColor: "#f04452",
      wickDownColor: "#3b82f6",
      priceFormat: { type: "price", precision: 0, minMove: 1 },
    });

    const bars = allBars.slice(-zoomBars);
    candleSeries.setData(
      bars.map((b) => ({
        time: b.time as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    // VCP Horizontal Entry / Stop / Target Lines
    candleSeries.createPriceLine({
      price: activeItem.pivot_price,
      color: "#38bdf8",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: `Pivot ${formatPrice(activeItem.pivot_price)}`,
    });
    candleSeries.createPriceLine({
      price: activeItem.worst_entry,
      color: "#f59e0b",
      lineWidth: 1,
      lineStyle: LineStyle.Dotted,
      axisLabelVisible: true,
      title: `Worst(+2%)`,
    });
    candleSeries.createPriceLine({
      price: activeItem.stop_price,
      color: "#f04452",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: `Stop(-1%)`,
    });
    if (activeItem.risk_pct_worst <= 12.0) {
      candleSeries.createPriceLine({
        price: activeItem.target_2r,
        color: "#10b981",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `2R`,
      });
    }

    // Moving Averages computed on full series then sliced so warmup bars are preserved
    const maSpecs =
      maPreset === "CONVERGENCE"
        ? [
            { p: 5, color: "#38bdf8" },
            { p: 10, color: "#f59e0b" },
            { p: 20, color: "#10b981" },
            { p: 50, color: "#c084fc" },
          ]
        : [
            { p: 20, color: "#f59e0b" },
            { p: 50, color: "#10b981" },
            { p: 150, color: "#38bdf8" },
            { p: 200, color: "#cbd5e1" },
          ];

    const visibleTimes = new Set(bars.map((b) => b.time));
    for (const spec of maSpecs) {
      const fullMa = computeMovingAverage(allBars, spec.p).filter((pt) =>
        visibleTimes.has(String(pt.time))
      );
      if (fullMa.length === 0) continue;
      const line = chart.addLineSeries({
        color: spec.color,
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      line.setData(fullMa);
    }

    // Volume histogram + 30D Avg Volume line on bottom 22%
    const volSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "vol",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("vol").applyOptions({
      scaleMargins: { top: 0.78, bottom: 0 },
    });
    volSeries.setData(
      bars.map((b, idx) => {
        const prev = idx > 0 ? bars[idx - 1].close : b.open;
        const up = b.close >= prev;
        return {
          time: b.time as Time,
          value: b.volume,
          color: up ? "rgba(240, 68, 82, 0.38)" : "rgba(59, 130, 246, 0.38)",
        };
      })
    );

    const volMa30 = computeVolumeMa(allBars, 30).filter((pt) =>
      visibleTimes.has(String(pt.time))
    );
    if (volMa30.length > 0) {
      const volLine = chart.addLineSeries({
        color: "#f59e0b",
        lineWidth: 1,
        priceScaleId: "vol",
        priceLineVisible: false,
        lastValueVisible: false,
      });
      volLine.setData(volMa30);
    }

    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w && w > 0) chart.applyOptions({ width: w });
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [activeItem, snapshot.stock_details, maPreset, zoomBars]);

  const quietTrackedCount = Math.max(
    0,
    vcpData.items.length - vcpData.today_inflow_count
  );
  const activeSizing = activeItem ? calcOrderSizing(activeItem) : null;

  return (
    <div className="space-y-4">
      {/* Advisory Notice */}
      <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/30 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-emerald-200">
        <div className="flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>
            <strong>수급 주목주 롤링 VCP 트래커:</strong> 주도 섹터 · 거래대금 상위 · 거래량 급등으로 포착된 종목을 누적 추적하여 거래량 건조(VDU) 및 3트랙 VCP 타점(손절폭 ≤ 8%) 형성 여부를 감시합니다. (자동 주문 없음)
          </span>
        </div>
        <span className="tnum text-[11px] text-emerald-300/90">
          기준: {snapshot.meta.date} ({snapshot.meta.slot_label})
        </span>
      </div>

      {/* 4 Top Summary & Local KRW Risk Simulator Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
        <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-3.5">
          <div className="text-[11px] font-semibold text-slate-400">
            누적 수급 주목 풀 (Rolling Pool)
          </div>
          <div className="tnum text-xl font-bold text-slate-100 mt-1">
            {vcpData.items.length}종목
          </div>
          <div className="text-xs text-slate-400 mt-1">
            당일 수급 포착 <span className="tnum text-emerald-400 font-semibold">{vcpData.today_inflow_count}</span> · 조용한 수축 추적{" "}
            <span className="tnum text-sky-400 font-semibold">{quietTrackedCount}</span>
          </div>
        </div>

        <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-3.5">
          <div className="text-[11px] font-semibold text-slate-400">
            4단계 분류 현황 (손절폭 ≤ 8%)
          </div>
          <div className="tnum text-xl font-bold text-emerald-400 mt-1">
            Actionable {vcpData.actionable_count} · Reval {vcpData.revalidation_count}
          </div>
          <div className="text-xs text-slate-400 mt-1">
            합산 계획 Heat:{" "}
            <span
              className={`tnum font-semibold ${
                totalCandidateHeatPct > 6.0 ? "text-rose-400" : "text-emerald-300"
              }`}
            >
              {totalCandidateHeatPct.toFixed(2)}%
            </span>{" "}
            (한도 6.00%)
          </div>
        </div>

        <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-3.5">
          <div className="text-[11px] font-semibold text-slate-400">
            Watchlist · Rejected / Constrained
          </div>
          <div className="tnum text-xl font-bold text-sky-400 mt-1">
            Watchlist {vcpData.forming_count} · Rejected{" "}
            {Math.max(
              0,
              vcpData.items.length -
                vcpData.actionable_count -
                vcpData.revalidation_count -
                vcpData.forming_count
            )}
          </div>
          <div className="text-xs text-slate-400 mt-1">
            수급 포착 후 변동폭 수축·거래량 건조(VDU) 대기 및 제약 이탈 종목
          </div>
        </div>

        <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-3.5">
          <div className="flex items-center justify-between text-[11px] font-semibold text-slate-400">
            <span>KRW 계좌 사이징 시뮬레이터</span>
            <span className="text-[10px] text-slate-500">브라우저 로컬 전용</span>
          </div>
          <div className="grid grid-cols-2 gap-2 mt-1.5">
            <label className="block">
              <span className="text-[10px] text-slate-400">운용 자본 (만원)</span>
              <input
                type="number"
                min={100}
                step={500}
                value={equityManwon}
                onChange={(e) => {
                  const v = Math.max(100, Number(e.target.value) || 10000);
                  setEquityManwon(v);
                  try {
                    localStorage.setItem("krx_vcp_equity_manwon", String(v));
                  } catch {}
                }}
                className="tnum mt-0.5 w-full rounded bg-[#161e2a] border border-[#2b3a4d] px-2 py-1 text-xs text-slate-100"
              />
            </label>
            <label className="block">
              <span className="text-[10px] text-slate-400">1회 리스크 (%)</span>
              <input
                type="number"
                min={0.2}
                max={2.5}
                step={0.05}
                value={riskPct}
                onChange={(e) => {
                  const v = Math.min(3.0, Math.max(0.1, Number(e.target.value) || 0.75));
                  setRiskPct(v);
                  try {
                    localStorage.setItem("krx_vcp_risk_pct", String(v));
                  } catch {}
                }}
                className="tnum mt-0.5 w-full rounded bg-[#161e2a] border border-[#2b3a4d] px-2 py-1 text-xs text-slate-100"
              />
            </label>
          </div>
        </div>
      </div>

      {/* Filter Controls */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "ALL", label: `전체 (${vcpData.items.length})` },
                {
                  id: "CANDIDATES",
                  label: `주문·재검증 후보 (${vcpData.actionable_count + vcpData.revalidation_count})`,
                },
                { id: "ACTIONABLE", label: `Actionable Orders (${vcpData.actionable_count})` },
                { id: "REVALIDATION", label: `Revalidation (${vcpData.revalidation_count})` },
                { id: "FORMING", label: `Watchlist (${vcpData.forming_count})` },
                { id: "INVALIDATED", label: "Rejected / Constrained" },
              ] as const
            ).map((btn) => (
              <button
                key={btn.id}
                type="button"
                onClick={() => setStageFilter(btn.id)}
                className={`px-2.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                  stageFilter === btn.id
                    ? "bg-emerald-500 text-slate-950"
                    : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
                }`}
              >
                {btn.label}
              </button>
            ))}
          </div>

          <div className="relative min-w-[210px]">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="종목명 · 코드 · 섹터 · 배지 검색"
              className="w-full rounded-lg bg-[#161e2a] border border-[#243244] pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[#1a2330]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 mr-1">수급 출처:</span>
            {(
              [
                { id: "ALL", label: "전체 수급원" },
                { id: "LEADING_SECTOR", label: "주도 섹터" },
                { id: "TRADING_VALUE", label: "거래대금 TOP" },
                { id: "VOLUME_SURGE", label: "거래량·대금 급등" },
                { id: "SMART_MONEY", label: "스마트머니·컨플루언스" },
              ] as const
            ).map((btn) => (
              <button
                key={btn.id}
                type="button"
                onClick={() => setSourceFilter(btn.id)}
                className={`px-2.5 py-1 rounded text-[11px] font-semibold cursor-pointer ${
                  sourceFilter === btn.id
                    ? "bg-sky-500/25 text-sky-300 border border-sky-400/50"
                    : "bg-[#161e2a] text-slate-400 border border-[#243244] hover:text-slate-200"
                }`}
              >
                {btn.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 mr-1">VCP 트랙:</span>
            {(
              [
                { id: "ALL", label: "전 트랙" },
                { id: "TRACK_1_STAGE2", label: "트랙1 · Stage 2" },
                { id: "TRACK_2_MA_CONVERGENCE", label: "트랙2 · 바닥·3선 수렴" },
                { id: "TRACK_3_TIGHT_FLAG", label: "트랙3 · 2~3일 플래그" },
              ] as const
            ).map((btn) => (
              <button
                key={btn.id}
                type="button"
                onClick={() => setTrackFilter(btn.id)}
                className={`px-2.5 py-1 rounded text-[11px] font-semibold cursor-pointer ${
                  trackFilter === btn.id
                    ? "bg-amber-500/25 text-amber-300 border border-amber-400/50"
                    : "bg-[#161e2a] text-slate-400 border border-[#243244] hover:text-slate-200"
                }`}
              >
                {btn.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Split Master-Detail Interactive Candlestick Chart & Order Worksheet */}
      {activeItem && activeSizing && (() => {
        const activeDetail = snapshot.stock_details[activeItem.code];
        const activeMinervini =
          activeItem.minervini_contractions && activeItem.minervini_contractions > 0
            ? {
                count: activeItem.minervini_contractions,
                depths: activeItem.minervini_depths_pct ?? [],
              }
            : activeDetail?.ohlcv?.length
              ? computeMinerviniContractions(activeDetail.ohlcv)
              : { count: 0, depths: [] };

        return (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Left 7 cols: Interactive TradingView Lightweight Chart */}
          <div className="lg:col-span-7 rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-base font-bold text-slate-100">
                    {activeItem.name}
                  </span>
                  <span className="tnum text-xs text-slate-400">
                    {activeItem.code} · {activeItem.market}
                  </span>
                  <span
                    className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                      stageBadgeMeta(activeItem.stage).cls
                    }`}
                  >
                    {stageBadgeMeta(activeItem.stage).label}
                  </span>
                  {activeMinervini.count > 0 && (
                    <span
                      title={`미네르비니 VCP 수축 ${activeMinervini.count}T${
                        activeMinervini.depths.length
                          ? ` (${activeMinervini.depths.map((d) => `-${d}%`).join(" → ")})`
                          : ""
                      }`}
                      className="tnum text-[11px] font-bold px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-400/40"
                    >
                      수축 {activeMinervini.count}T
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-400 mt-1">
                  {TRACK_DISPLAY_LABELS[activeItem.track]} ({activeItem.fit_grade}) —{" "}
                  {activeItem.summary_note}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <div className="inline-flex rounded-lg bg-[#161e2a] border border-[#243244] p-0.5">
                  <button
                    type="button"
                    onClick={() => setMaPreset("STAGE2")}
                    className={`px-2 py-1 rounded text-[11px] font-semibold cursor-pointer ${
                      maPreset === "STAGE2"
                        ? "bg-emerald-500 text-slate-950"
                        : "text-slate-300"
                    }`}
                  >
                    MA 20/50/150/200
                  </button>
                  <button
                    type="button"
                    onClick={() => setMaPreset("CONVERGENCE")}
                    className={`px-2 py-1 rounded text-[11px] font-semibold cursor-pointer ${
                      maPreset === "CONVERGENCE"
                        ? "bg-emerald-500 text-slate-950"
                        : "text-slate-300"
                    }`}
                  >
                    수렴 5/10/20/50
                  </button>
                </div>

                <div className="inline-flex rounded-lg bg-[#161e2a] border border-[#243244] p-0.5">
                  {[
                    { label: "3M", bars: 65 },
                    { label: "6M", bars: 120 },
                    { label: "ALL", bars: 200 },
                  ].map((z) => (
                    <button
                      key={z.label}
                      type="button"
                      onClick={() => setZoomBars(z.bars)}
                      className={`tnum px-2 py-1 rounded text-[11px] font-semibold cursor-pointer ${
                        zoomBars === z.bars
                          ? "bg-sky-500 text-slate-950"
                          : "text-slate-300"
                      }`}
                    >
                      {z.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div
              ref={chartContainerRef}
              className="w-full h-[410px] rounded-lg overflow-hidden border border-[#1a2330]"
            />

            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
              <div className="flex flex-wrap items-center gap-3">
                {maPreset === "STAGE2" ? (
                  <>
                    <span><span className="text-amber-400">●</span> MA20</span>
                    <span><span className="text-emerald-400">●</span> MA50</span>
                    <span><span className="text-sky-400">●</span> MA150</span>
                    <span><span className="text-slate-300">●</span> MA200</span>
                  </>
                ) : (
                  <>
                    <span><span className="text-sky-400">●</span> MA5</span>
                    <span><span className="text-amber-400">●</span> MA10</span>
                    <span><span className="text-emerald-400">●</span> MA20</span>
                    <span><span className="text-purple-400">●</span> MA50</span>
                  </>
                )}
                <span><span className="text-amber-400">—</span> 하단 거래량 30일 평균</span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => onSelectStock(activeItem.code)}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-[#161e2a] border border-[#2b3a4d] text-slate-200 hover:border-emerald-400 cursor-pointer"
                >
                  <PanelRightOpen className="w-3.5 h-3.5 text-emerald-400" />
                  <span>수급·공시 드로어</span>
                </button>
                <a
                  href={`https://finance.naver.com/item/fchart.naver?code=${activeItem.code}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-[#161e2a] border border-[#2b3a4d] text-slate-200 hover:border-emerald-400"
                >
                  <span>네이버 차트</span>
                  <ExternalLink className="w-3 h-3" />
                </a>
              </div>
            </div>
          </div>

          {/* Right 5 cols: Money-Flow Origin & KRX Tick-Rounded Order Worksheet */}
          <div className="lg:col-span-5 rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-[#1f2a38] pb-2.5">
              <div>
                <h3 className="text-sm font-bold text-slate-100">
                  수급 유래 &amp; KRX 호가단위 타점 설계표
                </h3>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  최초 수급 포착: <span className="tnum text-slate-200">{activeItem.first_detected_date}</span> · 추적{" "}
                  <span className="tnum text-emerald-400">{activeItem.tracked_days}일차</span> · 피크 거래대금{" "}
                  <span className="tnum text-slate-200">{formatEok(activeItem.peak_trading_value_100m)}</span>
                </p>
              </div>
              <span className="tnum text-xs font-bold px-2 py-1 rounded bg-[#161e2a] text-emerald-400 border border-[#243244]">
                VCP {activeItem.vcp_score.toFixed(0)}점
              </span>
            </div>

            {/* Trigger Badges */}
            <div className="flex flex-wrap gap-1.5">
              {activeItem.source_badges.map((b) => (
                <span
                  key={b}
                  className="text-[11px] font-semibold px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                >
                  {b}
                </span>
              ))}
              {activeItem.sector_name && (
                <span className="text-[11px] px-2 py-0.5 rounded bg-[#161e2a] text-slate-300 border border-[#243244]">
                  업종: {activeItem.sector_name}
                </span>
              )}
            </div>

            {/* 6-Cell Order Grid */}
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">현재가 / 피벗가</div>
                <div className="tnum text-sm font-bold text-slate-100 mt-0.5">
                  {formatPrice(activeItem.price)}원{" "}
                  <span className="text-xs text-sky-400">
                    / {formatPrice(activeItem.pivot_price)}
                  </span>
                </div>
              </div>

              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">
                  진입가(+0.1%) / 최악추격(+2%)
                </div>
                <div className="tnum text-sm font-bold text-sky-300 mt-0.5">
                  {formatPrice(activeItem.signal_entry)}{" "}
                  <span className="text-xs text-amber-300">
                    / {formatPrice(activeItem.worst_entry)}
                  </span>
                </div>
              </div>

              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">
                  손절가(-1%) / 최악 손절폭
                </div>
                <div
                  className={`tnum text-sm font-bold mt-0.5 ${
                    activeItem.risk_pct_worst <= 8.0
                      ? "text-emerald-300"
                      : "text-rose-400"
                  }`}
                >
                  {formatPrice(activeItem.stop_price)}원 ({activeItem.risk_pct_worst.toFixed(2)}%)
                </div>
              </div>

              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">2R / 3R 목표가</div>
                <div className="tnum text-sm font-bold text-emerald-400 mt-0.5">
                  {formatPrice(activeItem.target_2r)}{" "}
                  <span className="text-xs text-purple-300">
                    / {formatPrice(activeItem.target_3r)}
                  </span>
                </div>
              </div>

              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">
                  권장 수량 / 포지션 규모(상한 10%)
                </div>
                <div className="tnum text-sm font-bold text-slate-100 mt-0.5">
                  {activeSizing.qty.toLocaleString()}주{" "}
                  <span className="text-xs text-slate-400">
                    ({activeSizing.posManwon.toLocaleString()}만원 · {activeSizing.weightPct}%)
                  </span>
                </div>
              </div>

              <div className="rounded-lg bg-[#161e2a] border border-[#243244] p-2.5">
                <div className="text-[10px] text-slate-400">
                  1R 리스크 / Heat 기여
                </div>
                <div className="tnum text-sm font-bold text-amber-300 mt-0.5">
                  {activeSizing.riskManwon.toLocaleString()}만원{" "}
                  <span className="text-xs text-emerald-300">
                    (Heat {activeSizing.heatPct.toFixed(2)}%)
                  </span>
                </div>
              </div>
            </div>

            {/* Quantitative Diagnostics */}
            <div className="space-y-1.5 text-xs text-slate-300 border-t border-[#1f2a38] pt-2.5">
              {activeMinervini.count > 0 && (
                <div>
                  <span className="text-slate-400 font-semibold">미네르비니 수축 횟수:</span>{" "}
                  <span className="tnum inline-block text-[11px] font-bold px-1.5 py-0.2 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-400/40 mr-1">
                    {activeMinervini.count}T
                  </span>
                  {activeMinervini.depths.length > 0 && (
                    <span className="tnum text-slate-300">
                      ({activeMinervini.depths.map((d) => `-${d}%`).join(" → ")})
                    </span>
                  )}
                </div>
              )}
              <div>
                <span className="text-slate-400 font-semibold">수축 깊이 (20→10→5D):</span>{" "}
                <span className="tnum">
                  {activeItem.contraction_20d_pct?.toFixed(1) ?? "-"}% →{" "}
                  {activeItem.contraction_10d_pct?.toFixed(1) ?? "-"}% →{" "}
                  {activeItem.contraction_5d_pct?.toFixed(1) ?? "-"}%
                </span>{" "}
                · 저점상승(HL):{" "}
                <span className="font-semibold text-emerald-300">
                  {activeItem.higher_lows ? "충족" : "미충족"}
                </span>
              </div>
              <div>
                <span className="text-slate-400 font-semibold">거래량 건조(VDU) &amp; 이평 수렴:</span>{" "}
                <span className="tnum">
                  5D/30D {activeItem.vdu_ratio !== null ? `${activeItem.vdu_ratio}x` : "-"} (당일{" "}
                  {activeItem.latest_vol_ratio !== null ? `${activeItem.latest_vol_ratio}x` : "-"})
                </span>{" "}
                · 5/10/20 이격{" "}
                <span className="tnum">{activeItem.ma_spread_pct?.toFixed(1) ?? "-"}%</span>
              </div>
              {activeItem.reason_codes.length > 0 && (
                <div>
                  <div>
                    <span className="text-slate-400 font-semibold">체크/제약 코드:</span>{" "}
                    <span className="tnum text-amber-300">
                      {activeItem.reason_codes.join(", ")}
                    </span>
                  </div>
                  <div className="mt-1 space-y-0.5 text-[11px] font-normal text-slate-400 leading-relaxed">
                    {activeItem.reason_codes.map((code) => (
                      <div key={code}>
                        {code}: {REASON_CODE_DESCRIPTIONS[code] ?? "추가 정량 제약 조건 확인 필요"}
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <div className="text-[11px] text-slate-400 pt-1">
                <strong>청산 가이드:</strong> 최악추격가({formatPrice(activeItem.worst_entry)}원) 초과 갭상승 시 추격 금지 · 진입 후 손절가 이탈 시 즉시 1R 컷 · 2R~3R 구간 1/2 분할익절 후 잔량 10/20일선 트레일링.
              </div>
            </div>
          </div>
        </div>
        );
      })()}

      {/* Full Responsive Table */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] overflow-hidden">
        <div className="px-4 py-3 border-b border-[#1f2a38] flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="w-4 h-4 text-emerald-400" />
            <h3 className="text-sm font-bold text-slate-100">
              수급 주목 종목 VCP 3-Track 모니터링 리스트 ({filteredItems.length}건)
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            행 클릭: 상단 캔들·타점 차트 전환 / 우측 버튼: 수급·공시 상세 드로어
          </span>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-label="수급주 VCP 모니터링 테이블"
          className="table-region max-h-[540px]"
        >
          <table className="text-xs">
            <thead className="bg-[#161e2a] text-slate-400 border-b border-[#1f2a38]">
              <tr>
                <th scope="col" className="text-left px-3 py-2.5 font-semibold">
                  종목 (추적일)
                </th>
                <th scope="col" className="text-left px-3 py-2.5 font-semibold">
                  수급 포착 배경
                </th>
                <th scope="col" className="text-left px-3 py-2.5 font-semibold">
                  트랙 · 수축(T) · 부합도
                </th>
                <th scope="col" className="text-left px-3 py-2.5 font-semibold">
                  4단계 분류
                </th>
                <th scope="col" className="text-right px-3 py-2.5 font-semibold">
                  현재가 (등락)
                </th>
                <th scope="col" className="text-right px-3 py-2.5 font-semibold">
                  피벗 (괴리%)
                </th>
                <th scope="col" className="text-right px-3 py-2.5 font-semibold">
                  손절가 (폭%)
                </th>
                <th scope="col" className="text-right px-3 py-2.5 font-semibold">
                  2R / 3R 목표
                </th>
                <th scope="col" className="text-right px-3 py-2.5 font-semibold">
                  권장수량 (1R)
                </th>
                <th scope="col" className="text-left px-3 py-2.5 font-semibold">
                  체크 / 제약 코드
                </th>
                <th scope="col" className="text-center px-3 py-2.5 font-semibold">
                  상세
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a2330]">
              {filteredItems.length === 0 ? (
                <tr>
                  <td
                    colSpan={11}
                    className="text-center py-10 text-slate-400"
                  >
                    선택한 필터 조건에 해당하는 주목 종목이 없습니다.
                  </td>
                </tr>
              ) : (
                filteredItems.map((item) => {
                  const selected = activeItem?.code === item.code;
                  const sizing = calcOrderSizing(item);
                  const stg = stageBadgeMeta(item.stage);
                  const rowDetail = snapshot.stock_details[item.code];
                  const rowMinervini =
                    item.minervini_contractions && item.minervini_contractions > 0
                      ? {
                          count: item.minervini_contractions,
                          depths: item.minervini_depths_pct ?? [],
                        }
                      : rowDetail?.ohlcv?.length
                        ? computeMinerviniContractions(rowDetail.ohlcv)
                        : { count: 0, depths: [] };

                  return (
                    <tr
                      key={item.code}
                      onClick={() => {
                        setSelectedCode(item.code);
                        setMaPreset(
                          item.track === "TRACK_2_MA_CONVERGENCE"
                            ? "CONVERGENCE"
                            : "STAGE2"
                        );
                      }}
                      className={`cursor-pointer transition-colors ${
                        selected
                          ? "bg-emerald-500/10"
                          : "hover:bg-[#161e2a]/80"
                      }`}
                    >
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <div className="font-bold text-slate-100">
                          {item.name}
                        </div>
                        <div className="tnum text-[11px] text-slate-400">
                          {item.code} · {item.market} ·{" "}
                          <span className="text-emerald-400">
                            {item.is_today_signal
                              ? "당일수급"
                              : `D+${item.tracked_days - 1} 수축감시`}
                          </span>
                        </div>
                      </td>

                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap gap-1 max-w-[210px]">
                          {item.source_badges.slice(0, 3).map((b) => (
                            <span
                              key={b}
                              className="text-[10px] px-1.5 py-0.5 rounded bg-[#182230] text-slate-200 border border-[#263549] whitespace-nowrap"
                            >
                              {b}
                            </span>
                          ))}
                        </div>
                      </td>

                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <div className="flex items-center gap-1.5 text-slate-200 font-medium">
                          <span>{TRACK_DISPLAY_LABELS[item.track]}</span>
                          {rowMinervini.count > 0 && (
                            <span
                              title={`미네르비니 VCP 수축 ${rowMinervini.count}T${
                                rowMinervini.depths.length
                                  ? ` (${rowMinervini.depths.map((d) => `-${d}%`).join(" → ")})`
                                  : ""
                              }`}
                              className="tnum text-[10px] font-bold px-1.5 py-0.2 rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-400/40"
                            >
                              {rowMinervini.count}T
                            </span>
                          )}
                        </div>
                        <div
                          className={`text-[11px] font-semibold ${
                            item.fit_grade === "강함"
                              ? "text-emerald-400"
                              : item.fit_grade === "관찰 필요"
                                ? "text-amber-300"
                                : "text-slate-400"
                          }`}
                        >
                          부합도: {item.fit_grade} ({item.vcp_score.toFixed(0)}점) · VDU{" "}
                          {item.vdu_ratio !== null ? `${item.vdu_ratio}x` : "-"}
                        </div>
                      </td>

                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span
                          className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${stg.cls}`}
                        >
                          {stg.label}
                        </span>
                      </td>

                      <td className="px-3 py-2.5 text-right whitespace-nowrap tnum">
                        <div className="font-semibold text-slate-100">
                          {formatPrice(item.price)}
                        </div>
                        <span
                          className={`inline-block text-[10px] px-1.5 py-0.2 rounded ${krxBgBadgeClass(
                            item.change_pct
                          )}`}
                        >
                          {formatPct(item.change_pct)}
                        </span>
                      </td>

                      <td className="px-3 py-2.5 text-right whitespace-nowrap tnum">
                        <div className="text-sky-300 font-semibold">
                          {formatPrice(item.pivot_price)}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          {item.distance_to_pivot_pct > 0 ? "+" : ""}
                          {item.distance_to_pivot_pct.toFixed(1)}%
                        </div>
                      </td>

                      <td className="px-3 py-2.5 text-right whitespace-nowrap tnum">
                        <div className="text-slate-200">
                          {formatPrice(item.stop_price)}
                        </div>
                        <div
                          className={`text-[11px] font-semibold ${
                            item.risk_pct_worst <= 8.0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }`}
                        >
                          {item.risk_pct_worst.toFixed(1)}%
                        </div>
                      </td>

                      <td className="px-3 py-2.5 text-right whitespace-nowrap tnum">
                        <div className="text-emerald-300">
                          {formatPrice(item.target_2r)}
                        </div>
                        <div className="text-[11px] text-purple-300">
                          {formatPrice(item.target_3r)}
                        </div>
                      </td>

                      <td className="px-3 py-2.5 text-right whitespace-nowrap tnum">
                        {sizing.qty > 0 ? (
                          <>
                            <div className="font-semibold text-slate-100">
                              {sizing.qty.toLocaleString()}주
                            </div>
                            <div className="text-[11px] text-amber-300">
                              1R {sizing.riskManwon}만 ({sizing.heatPct.toFixed(2)}%)
                            </div>
                          </>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>

                      <td className="px-3 py-2.5 max-w-[260px]">
                        {item.reason_codes.length > 0 ? (
                          <div>
                            <div className="tnum text-[11px] text-slate-300">
                              {item.reason_codes.join(", ")}
                            </div>
                            <div className="text-[11px] font-normal text-slate-400 leading-snug mt-0.5 whitespace-normal">
                              {item.reason_codes
                                .map((c) => REASON_CODE_DESCRIPTIONS[c] ?? c)
                                .join(" · ")}
                            </div>
                          </div>
                        ) : (
                          <span className="text-[11px] text-slate-400">
                            모든 정량 게이트 통과
                          </span>
                        )}
                      </td>

                      <td className="px-3 py-2.5 text-center whitespace-nowrap">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectStock(item.code);
                          }}
                          className="px-2 py-1 rounded bg-[#161e2a] border border-[#2b3a4d] text-[11px] text-slate-200 hover:border-emerald-400 cursor-pointer"
                        >
                          드로어
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
