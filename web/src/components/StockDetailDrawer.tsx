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
  Activity,
  BarChart3,
  ExternalLink,
  FileText,
  Layers,
  Newspaper,
  Sparkles,
  TrendingUp,
  X,
  Zap,
} from "lucide-react";
import type {
  DailyVolHistoryPoint,
  OhlcvBar,
  StockDetailPayload,
  ThemeSource,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxBgBadgeClass,
  krxColorClass,
} from "../lib/format";
import { RvolGaugeBar } from "./MicroFlowVisuals";

interface StockDetailDrawerProps {
  stock: StockDetailPayload | null;
  onClose: () => void;
}

type MaPeriod = 20 | 50 | 150 | 200;

const MA_COLORS: Record<MaPeriod, string> = {
  20: "#f59e0b",
  50: "#10b981",
  150: "#38bdf8",
  200: "#cbd5e1",
};

const THEME_SOURCE_LABEL: Record<ThemeSource, string> = {
  custom_override: "사용자 지정 테마 (custom_themes.json)",
  narrative_override: "뉴스·공시 급등 재료 자동 추출 (Driver Override)",
  active_theme: "당일 최고 온도 주도 테마 동적 매핑",
  official_sector: "KRX/네이버 공식 업종 기본 분류",
};

const SLOT_X_LABELS = ["10:00", "12:00", "14:00", "16:00"] as const;

function computeMovingAverage(
  bars: OhlcvBar[],
  period: number
): { time: Time; value: number }[] {
  if (bars.length < period) return [];
  const out: { time: Time; value: number }[] = [];
  let windowSum = 0;
  for (let i = 0; i < bars.length; i++) {
    windowSum += bars[i].close;
    if (i >= period) {
      windowSum -= bars[i - period].close;
    }
    if (i >= period - 1) {
      out.push({
        time: bars[i].time as Time,
        value: Math.round((windowSum / period) * 100) / 100,
      });
    }
  }
  return out;
}

/**
 * 3-3-1. Intraday 4-Slot Value Delta (Bar, Left Y) vs Return % (Line, Right Y) Combo SVG Chart
 */
function IntradayValueReturnComboChart({
  valueDeltas,
  slotChangePcts,
  accelRatio,
}: {
  valueDeltas?: (number | null)[];
  slotChangePcts?: (number | null)[];
  accelRatio?: number | null;
}) {
  const deltas: (number | null)[] = [0, 1, 2, 3].map((i) =>
    valueDeltas && typeof valueDeltas[i] === "number"
      ? (valueDeltas[i] as number)
      : null
  );
  const pcts: (number | null)[] = [0, 1, 2, 3].map((i) =>
    slotChangePcts && typeof slotChangePcts[i] === "number"
      ? (slotChangePcts[i] as number)
      : null
  );

  const observedDeltas = deltas.filter((v): v is number => v !== null);
  if (observedDeltas.length === 0) {
    return null;
  }

  const width = 520;
  const height = 184;
  const padLeft = 46;
  const padRight = 46;
  const padTop = 30;
  const padBottom = 28;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const maxDelta = Math.max(10, ...observedDeltas) * 1.15;
  const observedPcts = pcts.filter((v): v is number => v !== null);
  const minPct = observedPcts.length > 0 ? Math.min(0, ...observedPcts) - 1 : -2;
  const maxPct = observedPcts.length > 0 ? Math.max(2, ...observedPcts) + 1 : 5;
  const pctSpan = Math.max(1, maxPct - minPct);

  const colW = plotW / 4;
  const barW = 38;

  const linePoints: { x: number; y: number; val: number }[] = [];
  pcts.forEach((p, idx) => {
    if (p !== null) {
      const cx = padLeft + colW * idx + colW / 2;
      const cy = padTop + plotH - ((p - minPct) / pctSpan) * plotH;
      linePoints.push({ x: cx, y: cy, val: p });
    }
  });

  const polylineStr = linePoints.map((pt) => `${pt.x},${pt.y}`).join(" ");
  let prevDelta: number | null = null;

  return (
    <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
          <Activity className="w-3.5 h-3.5 text-amber-400" />
          <span>장중 4구간 순증 거래대금(억) vs 등락률(%) 콤보</span>
        </div>
        <div className="flex items-center gap-3 text-[11px]">
          <span className="inline-flex items-center gap-1 text-amber-300">
            <span className="w-2.5 h-2.5 rounded-xs bg-amber-400 inline-block" /> 구간 순증대금(좌)
          </span>
          <span className="inline-flex items-center gap-1 text-slate-200">
            <span className="w-2.5 h-0.5 bg-slate-100 inline-block" /> 등락률(우)
          </span>
          {typeof accelRatio === "number" && (
            <span
              className={`tnum px-1.5 py-0.5 rounded text-[10px] font-bold ${
                accelRatio >= 1.5
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "bg-slate-800 text-slate-300"
              }`}
            >
              가속비 {accelRatio.toFixed(2)}x
            </span>
          )}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-44 select-none"
        role="img"
        aria-label="장중 4구간 거래대금 증분 및 주가 등락률 차트"
      >
        {/* Horizontal grid lines */}
        {[0, 0.5, 1].map((frac) => {
          const gy = padTop + plotH - frac * plotH;
          const leftLabel = Math.round(maxDelta * frac);
          const rightLabel = (minPct + pctSpan * frac).toFixed(1);
          return (
            <g key={frac}>
              <line
                x1={padLeft}
                y1={gy}
                x2={width - padRight}
                y2={gy}
                stroke="#1a2433"
                strokeDasharray={frac === 0 ? undefined : "3 3"}
              />
              <text
                x={padLeft - 6}
                y={gy + 3}
                textAnchor="end"
                fill="#64748b"
                fontSize="10"
                fontFamily="JetBrains Mono, monospace"
              >
                {leftLabel}억
              </text>
              <text
                x={width - padRight + 6}
                y={gy + 3}
                textAnchor="start"
                fill="#94a3b8"
                fontSize="10"
                fontFamily="JetBrains Mono, monospace"
              >
                {Number(rightLabel) > 0 ? `+${rightLabel}%` : `${rightLabel}%`}
              </text>
            </g>
          );
        })}

        {/* 4 Slot Bars */}
        {deltas.map((dVal, idx) => {
          const cx = padLeft + colW * idx + colW / 2;
          const bx = cx - barW / 2;

          let barFill = "#10b981";
          if (dVal !== null && prevDelta !== null && prevDelta >= 2) {
            const ratio = dVal / prevDelta;
            if (ratio >= 1.3) {
              barFill = ratio >= 1.7 ? "#f04452" : "#f59e0b";
            } else if (ratio < 0.8) {
              barFill = "#334155";
            }
          }
          if (dVal !== null) prevDelta = dVal;

          const bh =
            dVal !== null ? Math.max(3, (dVal / maxDelta) * plotH) : 2;
          const by = padTop + plotH - bh;

          return (
            <g key={SLOT_X_LABELS[idx]}>
              <rect
                x={bx}
                y={by}
                width={barW}
                height={bh}
                rx={3}
                fill={dVal !== null ? barFill : "#1e293b"}
                fillOpacity={dVal !== null ? 0.85 : 0.45}
              />
              {dVal !== null && (
                <text
                  x={cx}
                  y={15}
                  textAnchor="middle"
                  fill="#cbd5e1"
                  fontSize="10"
                  fontFamily="JetBrains Mono, monospace"
                >
                  +{Math.round(dVal).toLocaleString()}억
                </text>
              )}
              <text
                x={cx}
                y={height - 8}
                textAnchor="middle"
                fill="#94a3b8"
                fontSize="11"
                fontFamily="JetBrains Mono, monospace"
              >
                {SLOT_X_LABELS[idx]}
              </text>
            </g>
          );
        })}

        {/* Price Return % Polyline + Points */}
        {linePoints.length >= 2 && (
          <polyline
            fill="none"
            stroke="#f8fafc"
            strokeWidth="2"
            points={polylineStr}
          />
        )}
        {linePoints.map((pt, i) => (
          <g key={i}>
            <circle
              cx={pt.x}
              cy={pt.y}
              r={4}
              fill={pt.val >= 0 ? "#f04452" : "#3b82f6"}
              stroke="#f8fafc"
              strokeWidth="1.5"
            />
          </g>
        ))}
      </svg>
    </div>
  );
}

/**
 * 3-3-2. 20-Trading-Day Trading Value / Volume Histogram + 20-Day Moving Average Reference Line
 * Highlights >= 2.0x surge days brightly.
 */
function Daily20VolumeValueHistogram({
  history,
  fallbackOhlcv,
}: {
  history?: DailyVolHistoryPoint[];
  fallbackOhlcv: OhlcvBar[];
}) {
  const [metric, setMetric] = useState<"VALUE" | "VOLUME">("VALUE");
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const series: DailyVolHistoryPoint[] = useMemo(() => {
    if (history && history.length > 0) return history.slice(-20);
    // Graceful fallback for older snapshots without `daily_vol_history`
    const recent = fallbackOhlcv.slice(-20);
    return recent.map((b, i) => {
      const prevC = i > 0 ? recent[i - 1].close : b.open;
      const chg = prevC > 0 ? ((b.close - prevC) / prevC) * 100 : 0;
      return {
        date: b.time,
        close_chg_pct: Math.round(chg * 100) / 100,
        volume: b.volume,
        trading_value: Math.round(((b.close * b.volume) / 100_000_000) * 10) / 10,
      };
    });
  }, [history, fallbackOhlcv]);

  if (series.length < 3) return null;

  const values = series.map((d) =>
    metric === "VALUE" ? d.trading_value : d.volume
  );
  const avg20 =
    values.reduce((acc, v) => acc + v, 0) / Math.max(1, values.length);
  const maxVal = Math.max(avg20 * 1.25, ...values, 1);

  const width = 520;
  const height = 156;
  const padL = 12;
  const padR = 12;
  const padT = 18;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const step = plotW / series.length;
  const barW = Math.max(6, step - 5);
  const avgY = padT + plotH - (avg20 / maxVal) * plotH;

  const activePoint =
    hoverIdx !== null && series[hoverIdx]
      ? series[hoverIdx]
      : series[series.length - 1];
  const activeVal =
    metric === "VALUE" ? activePoint.trading_value : activePoint.volume;
  const activeMult = avg20 > 0 ? activeVal / avg20 : 1;

  return (
    <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
          <BarChart3 className="w-3.5 h-3.5 text-emerald-400" />
          <span>최근 20거래일 {metric === "VALUE" ? "거래대금" : "거래량"} & 20일 평균선</span>
        </div>

        <div className="inline-flex rounded bg-[#161e2a] border border-[#243244] p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => setMetric("VALUE")}
            className={`px-2 py-0.5 rounded font-semibold cursor-pointer ${
              metric === "VALUE"
                ? "bg-emerald-500 text-slate-950"
                : "text-slate-300"
            }`}
          >
            거래대금(억)
          </button>
          <button
            type="button"
            onClick={() => setMetric("VOLUME")}
            className={`px-2 py-0.5 rounded font-semibold cursor-pointer ${
              metric === "VOLUME"
                ? "bg-emerald-500 text-slate-950"
                : "text-slate-300"
            }`}
          >
            거래량(주)
          </button>
        </div>
      </div>

      {/* Hover / Latest bar readout + 20d Average Legend */}
      <div className="flex items-center justify-between text-[11px] text-slate-300 tnum bg-[#131b26] rounded px-2.5 py-1 flex-wrap gap-2">
        <span>
          {activePoint.date} ({formatPct(activePoint.close_chg_pct)}) ·{" "}
          <span className="text-amber-300/90">
            20일 평균{" "}
            {metric === "VALUE"
              ? formatEok(avg20)
              : `${Math.round(avg20 / 1000).toLocaleString()}K주`}
          </span>
        </span>
        <span>
          {metric === "VALUE"
            ? formatEok(activePoint.trading_value)
            : `${activePoint.volume.toLocaleString()}주`}{" "}
          <strong
            className={
              activeMult >= 2.0 ? "text-amber-300" : "text-slate-400"
            }
          >
            (평균비 {activeMult.toFixed(2)}x)
          </strong>
        </span>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-36 select-none"
        onMouseLeave={() => setHoverIdx(null)}
        role="img"
        aria-label="최근 20거래일 거래대금 및 거래량 히스토그램"
      >
        {series.map((pt, i) => {
          const val = values[i];
          const mult = avg20 > 0 ? val / avg20 : 1;
          const isSurge2x = mult >= 2.0;
          const bh = Math.max(2, (val / maxVal) * plotH);
          const bx = padL + i * step + (step - barW) / 2;
          const by = padT + plotH - bh;

          let fill = pt.close_chg_pct >= 0 ? "rgba(240, 68, 82, 0.45)" : "rgba(59, 130, 246, 0.45)";
          if (isSurge2x) {
            fill = pt.close_chg_pct >= 0 ? "#f04452" : "#f59e0b";
          }

          return (
            <g
              key={pt.date}
              onMouseEnter={() => setHoverIdx(i)}
              className="cursor-pointer"
            >
              <rect
                x={bx}
                y={by}
                width={barW}
                height={bh}
                rx={2}
                fill={fill}
                stroke={hoverIdx === i ? "#f8fafc" : "none"}
                strokeWidth={1}
              />
              {(i === 0 || i === Math.floor(series.length / 2) || i === series.length - 1) && (
                <text
                  x={bx + barW / 2}
                  y={height - 5}
                  textAnchor="middle"
                  fill="#64748b"
                  fontSize="9.5"
                  fontFamily="JetBrains Mono, monospace"
                >
                  {pt.date.slice(5)}
                </text>
              )}
            </g>
          );
        })}

        {/* 20-Day Average Dashed Horizontal Line */}
        <line
          x1={padL}
          y1={avgY}
          x2={width - padR}
          y2={avgY}
          stroke="#f59e0b"
          strokeWidth="1.2"
          strokeDasharray="4 3"
        />
      </svg>
    </div>
  );
}

export function StockDetailDrawer({ stock, onClose }: StockDetailDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const candleContainerRef = useRef<HTMLDivElement | null>(null);
  const flowContainerRef = useRef<HTMLDivElement | null>(null);

  const [enabledMas, setEnabledMas] = useState<Record<MaPeriod, boolean>>({
    20: true,
    50: true,
    150: true,
    200: false,
  });

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (stock) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [stock]);

  // 1. TradingView Lightweight Charts: Candlestick + MA 20/50/150/200 + Volume + Pivot/Support PriceLines
  useEffect(() => {
    const container = candleContainerRef.current;
    if (!stock || !container || stock.ohlcv.length === 0) return;

    const chart: IChartApi = createChart(container, {
      width: container.clientWidth || 520,
      height: 300,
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
      crosshair: {
        mode: CrosshairMode.Normal,
      },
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
      priceFormat: {
        type: "price",
        precision: 0,
        minMove: 1,
      },
    });

    candleSeries.setData(
      stock.ohlcv.map((b) => ({
        time: b.time as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    for (const pl of stock.price_lines) {
      candleSeries.createPriceLine({
        price: pl.price,
        color: pl.kind === "SUPPORT" ? "#38bdf8" : "#f59e0b",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: pl.label,
      });
    }

    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "vol",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("vol").applyOptions({
      scaleMargins: { top: 0.78, bottom: 0 },
    });
    volumeSeries.setData(
      stock.ohlcv.map((b, idx) => {
        const prevClose = idx > 0 ? stock.ohlcv[idx - 1].close : b.open;
        const up = b.close >= prevClose;
        return {
          time: b.time as Time,
          value: b.volume,
          color: up ? "rgba(240, 68, 82, 0.38)" : "rgba(59, 130, 246, 0.38)",
        };
      })
    );

    for (const period of [20, 50, 150, 200] as MaPeriod[]) {
      if (!enabledMas[period]) continue;
      const maData = computeMovingAverage(stock.ohlcv, period);
      if (maData.length === 0) continue;
      const maSeries = chart.addLineSeries({
        color: MA_COLORS[period],
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      maSeries.setData(maData);
    }

    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width && width > 0) {
        chart.applyOptions({ width });
      }
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [stock, enabledMas]);

  // 2. Dual-Axis 20-Day Price vs Foreign & Institutional Cumulative Net-Buy Chart
  useEffect(() => {
    const container = flowContainerRef.current;
    if (!stock || !container || stock.investor_20d.length < 2) return;

    const chart: IChartApi = createChart(container, {
      width: container.clientWidth || 520,
      height: 185,
      layout: {
        background: { type: ColorType.Solid, color: "#0e141d" },
        textColor: "#94a3b8",
        fontFamily: "JetBrains Mono, Pretendard, monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "#182230" },
        horzLines: { color: "#182230" },
      },
      rightPriceScale: {
        visible: true,
        borderColor: "#1f2a38",
      },
      leftPriceScale: {
        visible: true,
        borderColor: "#1f2a38",
      },
      timeScale: {
        borderColor: "#1f2a38",
      },
    });

    const priceLine = chart.addLineSeries({
      color: "#e2e8f0",
      lineWidth: 2,
      priceScaleId: "right",
      lastValueVisible: true,
      priceLineVisible: false,
      priceFormat: {
        type: "price",
        precision: 0,
        minMove: 1,
      },
    });
    priceLine.setData(
      stock.investor_20d.map((pt) => ({
        time: pt.date as Time,
        value: pt.close,
      }))
    );

    const foreignLine = chart.addLineSeries({
      color: "#f04452",
      lineWidth: 2,
      priceScaleId: "left",
      lastValueVisible: false,
      priceLineVisible: false,
      priceFormat: { type: "volume" },
    });
    foreignLine.setData(
      stock.investor_20d.map((pt) => ({
        time: pt.date as Time,
        value: pt.cum_foreign_qty,
      }))
    );

    const instLine = chart.addLineSeries({
      color: "#10b981",
      lineWidth: 2,
      priceScaleId: "left",
      lastValueVisible: false,
      priceLineVisible: false,
      priceFormat: { type: "volume" },
    });
    instLine.setData(
      stock.investor_20d.map((pt) => ({
        time: pt.date as Time,
        value: pt.cum_inst_qty,
      }))
    );

    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width && width > 0) {
        chart.applyOptions({ width });
      }
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [stock]);

  const metricRows = useMemo(() => {
    const m = stock?.pattern_metrics;
    if (!m) return [];
    return [
      {
        label: "52주 고점 대비",
        value: formatPct(m.dist_from_52w_high_pct, 1),
      },
      {
        label: "피벗 저항가",
        value: m.pivot_price ? `${formatPrice(m.pivot_price)}원` : "-",
      },
      {
        label: "VCP 3구간 변동폭",
        value:
          m.contraction_r1_pct !== null
            ? `${m.contraction_r1_pct.toFixed(1)}% → ${(
                m.contraction_r2_pct ?? 0
              ).toFixed(1)}% → ${(m.contraction_r3_pct ?? 0).toFixed(1)}%`
            : "-",
      },
      {
        label: "최근 10일 변동폭",
        value:
          m.tight_10d_range_pct !== null ? `${m.tight_10d_range_pct.toFixed(1)}%` : "-",
      },
      {
        label: "거래량 건조율(10d/50d)",
        value:
          m.vol_dryup_ratio_10d_50d !== null
            ? `${m.vol_dryup_ratio_10d_50d.toFixed(0)}%`
            : "-",
      },
      {
        label: "20일 대비 거래량 배수",
        value: `${m.vol_surge_ratio_20d.toFixed(0)}%`,
      },
      {
        label: "당일 종가 위치(윗꼬리)",
        value: `${(m.close_position_ratio * 100).toFixed(0)}%`,
      },
      {
        label: "20일내 매집봉(200%+)",
        value: `${m.accum_spike_days_20d}회`,
      },
    ];
  }, [stock]);

  return (
    <dialog
      ref={dialogRef}
      id="stock-detail-drawer"
      aria-label={stock ? `${stock.name} 종목 상세 드로어` : "종목 상세 드로어"}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) {
          onClose();
        }
      }}
      className="detail-drawer"
    >
      {stock && (
        <div
          onClick={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
          className="w-full h-full flex items-end md:items-stretch md:justify-end"
        >
          <aside className="w-full md:w-[620px] lg:w-[680px] h-[90svh] md:h-[100svh] bg-[#111720] border-t md:border-t-0 md:border-l border-[#263547] rounded-t-2xl md:rounded-none shadow-2xl flex flex-col overflow-hidden">
            {/* Sticky Drawer Header */}
            <div className="px-4 sm:px-5 py-3.5 border-b border-[#1f2a38] bg-[#0e141d] flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <h2 className="text-base sm:text-lg font-bold text-slate-100 truncate">
                    {stock.name}
                  </h2>
                  <span className="tnum text-xs px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                    {stock.code} · {stock.market}
                  </span>
                  {(stock.driver_tag || stock.primary_theme || stock.sector_name) && (
                    <span className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 font-semibold">
                      {stock.driver_tag && <Zap className="w-3 h-3 text-amber-300" />}
                      {stock.driver_tag || stock.primary_theme || stock.sector_name}
                    </span>
                  )}
                  {stock.official_sector &&
                    stock.official_sector !== (stock.driver_tag || stock.primary_theme) && (
                      <span className="text-[11px] text-slate-400">
                        업종: {stock.official_sector}
                      </span>
                    )}
                </div>

                <div className="flex items-center justify-between gap-3 mt-1.5 flex-wrap">
                  <div className="flex items-baseline gap-2.5 flex-wrap tnum">
                    <span className={`text-xl font-bold ${krxColorClass(stock.change_pct)}`}>
                      {formatPrice(stock.price)}원
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded text-xs font-semibold ${krxBgBadgeClass(
                        stock.change_pct
                      )}`}
                    >
                      {formatPct(stock.change_pct)}
                    </span>
                    <span className="text-xs text-slate-400">
                      대금 {formatEok(stock.trading_value_100m)}
                      {stock.market_cap_100m > 0
                        ? ` · 시총 ${formatEok(stock.market_cap_100m)}`
                        : ""}
                    </span>
                  </div>

                  <RvolGaugeBar
                    rvol={stock.rvol_20d}
                    projectedRvol={stock.rvol_projected}
                  />
                </div>
              </div>

              <button
                type="button"
                id="drawer-close-btn"
                autoFocus
                onClick={onClose}
                aria-label="상세 드로어 닫기"
                className="p-2 rounded-lg bg-[#161e2a] hover:bg-[#222f42] border border-[#28374b] text-slate-300 cursor-pointer shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Scrollable Drawer Body */}
            <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4">
              {/* Signal Tags */}
              {stock.signal_tags.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {stock.signal_tags.map((tag) => (
                    <span
                      key={tag}
                      className={`text-[11px] px-2 py-0.5 rounded font-semibold border ${
                        tag.startsWith("주의:")
                          ? "bg-amber-500/15 text-amber-300 border-amber-500/35"
                          : tag.startsWith("재료:")
                            ? "bg-amber-500/20 text-amber-200 border-amber-500/40"
                            : "bg-emerald-500/15 text-emerald-300 border-emerald-500/35"
                      }`}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              )}

              {/* 3-3-3. Theme Attribution Transparency Panel */}
              {(stock.theme_source ||
                stock.driver_tag ||
                (stock.belonging_themes && stock.belonging_themes.length > 0)) && (
                <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2.5">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
                      <Layers className="w-3.5 h-3.5 text-emerald-400" />
                      <span>테마 귀속 투명성 & 급등 재료 분석</span>
                    </div>
                    {stock.theme_source && (
                      <span className="text-[11px] text-slate-400">
                        분류 기준: {THEME_SOURCE_LABEL[stock.theme_source]}
                      </span>
                    )}
                  </div>

                  {stock.driver_tag && stock.driver_evidence && (
                    <div className="rounded-lg bg-amber-500/10 border border-amber-500/35 px-3 py-2 text-xs space-y-0.5">
                      <div className="font-bold text-amber-300 flex items-center gap-1">
                        <Zap className="w-3.5 h-3.5" />
                        포착된 실전 급등 재료: {stock.driver_tag}
                      </div>
                      <div className="text-slate-300 text-[11px]">
                        근거: {stock.driver_evidence}
                      </div>
                    </div>
                  )}

                  {stock.belonging_themes && stock.belonging_themes.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {stock.belonging_themes.map((bt) => (
                        <span
                          key={bt.theme_name}
                          className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] border ${
                            bt.is_selected
                              ? "bg-emerald-500/20 border-emerald-400 text-emerald-200 font-bold"
                              : bt.is_noise
                                ? "bg-slate-900/60 border-slate-800 text-slate-500"
                                : "bg-[#141c27] border-[#223042] text-slate-300"
                          }`}
                        >
                          <span>{bt.theme_name}</span>
                          <span className="tnum text-[10px] opacity-85">
                            온도 {bt.theme_heat_score.toFixed(0)}점 (
                            {formatPct(bt.avg_change_pct, 1)})
                          </span>
                          {bt.is_noise && (
                            <span className="text-[9px] px-1 rounded bg-slate-800 text-slate-400">
                              감점
                            </span>
                          )}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[11px] text-slate-400">
                      등록된 개별 네이버 테마가 없어 공식 업종(
                      {stock.official_sector || stock.sector_name || "기타"})으로 분류되었습니다.
                    </p>
                  )}
                </div>
              )}

              {/* Optional Gemini AI 3-Line Briefing */}
              {stock.ai_briefing && stock.ai_briefing.length > 0 && (
                <div className="rounded-lg bg-[#151e2b] border border-amber-500/30 p-3 space-y-1 text-xs text-slate-200">
                  <div className="flex items-center gap-1.5 text-amber-300 font-semibold">
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>장마감 AI 3줄 브리핑</span>
                  </div>
                  {stock.ai_briefing.map((line, i) => (
                    <p key={i} className="leading-relaxed">
                      • {line}
                    </p>
                  ))}
                </div>
              )}

              {/* 3-3-1. Intraday 4-Slot Value Delta vs Price Return % Combo Chart */}
              <IntradayValueReturnComboChart
                valueDeltas={stock.value_deltas}
                slotChangePcts={stock.slot_change_pcts}
                accelRatio={stock.value_accel_ratio}
              />

              {/* 1. Candlestick + MA Toggles + Volume + Pivot Lines */}
              <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3 space-y-2.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
                    <TrendingUp className="w-3.5 h-3.5 text-emerald-400" />
                    <span>일봉 캔들차트 ({stock.ohlcv.length}거래일) · 거래량 · 피벗선</span>
                  </div>

                  <div className="flex items-center gap-1">
                    {([20, 50, 150, 200] as MaPeriod[]).map((p) => {
                      const on = enabledMas[p];
                      return (
                        <button
                          key={p}
                          type="button"
                          onClick={() =>
                            setEnabledMas((prev) => ({ ...prev, [p]: !prev[p] }))
                          }
                          style={
                            on
                              ? {
                                  borderColor: MA_COLORS[p],
                                  color: MA_COLORS[p],
                                }
                              : undefined
                          }
                          className={`tnum text-[11px] px-2 py-0.5 rounded border font-semibold cursor-pointer ${
                            on
                              ? "bg-slate-900"
                              : "bg-slate-900/40 border-slate-800 text-slate-500"
                          }`}
                        >
                          MA{p}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {stock.ohlcv.length > 0 ? (
                  <div ref={candleContainerRef} className="w-full h-[300px]" />
                ) : (
                  <div className="h-44 flex items-center justify-center text-xs text-slate-500">
                    ETF/스팩 등 비후보 종목은 일봉 차트가 생략됩니다.
                  </div>
                )}
              </div>

              {/* 3-3-2. 20-Day Trading Value / Volume Histogram + 20d Average Line */}
              <Daily20VolumeValueHistogram
                history={stock.daily_vol_history}
                fallbackOhlcv={stock.ohlcv}
              />

              {/* 2. Recent 20-Day Close Price vs Foreign/Inst Cumulative Net-Buy Chart */}
              {stock.investor_20d.length >= 2 && (
                <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
                      <BarChart3 className="w-3.5 h-3.5 text-sky-400" />
                      <span>최근 20거래일 주가 vs 외인 · 기관 누적 순매수(주)</span>
                    </div>
                    <div className="flex items-center gap-3 text-[11px]">
                      <span className="inline-flex items-center gap-1 text-slate-200">
                        <span className="w-2.5 h-0.5 bg-slate-200 inline-block" /> 주가(우)
                      </span>
                      <span className="inline-flex items-center gap-1 text-[#ff7a85]">
                        <span className="w-2.5 h-0.5 bg-[#f04452] inline-block" /> 외국인 누적(좌)
                      </span>
                      <span className="inline-flex items-center gap-1 text-emerald-300">
                        <span className="w-2.5 h-0.5 bg-emerald-400 inline-block" /> 기관 누적(좌)
                      </span>
                    </div>
                  </div>
                  <div ref={flowContainerRef} className="w-full h-[185px]" />
                </div>
              )}

              {/* 3. Quantitative Pattern & Valuation Metrics Grid */}
              {metricRows.length > 0 && (
                <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2.5">
                  <h3 className="text-xs font-bold text-slate-200">
                    정량 기술적 지표 요약
                  </h3>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    {metricRows.map((m) => (
                      <div
                        key={m.label}
                        className="rounded-lg bg-[#141c27] border border-[#1f2b3b] px-2.5 py-2"
                      >
                        <div className="text-[10px] text-slate-400">{m.label}</div>
                        <div className="tnum text-xs font-bold text-slate-100 mt-0.5">
                          {m.value}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* 4. Latest Disclosures & News Headlines */}
              <div className="grid grid-cols-1 gap-3">
                <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-200">
                      <FileText className="w-3.5 h-3.5 text-emerald-400" />
                      최신 공시 ({stock.disclosures.length})
                    </h3>
                    <a
                      href={`https://m.stock.naver.com/domestic/stock/${stock.code}/total`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-emerald-300 hover:underline"
                    >
                      네이버 증권 종목홈
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>

                  {stock.disclosures.length === 0 ? (
                    <p className="text-xs text-slate-500 py-2">최근 수집된 공시가 없습니다.</p>
                  ) : (
                    <ul className="divide-y divide-[#1a2432]">
                      {stock.disclosures.map((d) => (
                        <li key={d.disclosure_id} className="py-2 first:pt-0 last:pb-0">
                          <a
                            href={d.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="flex items-start justify-between gap-2 text-xs text-slate-200 hover:text-emerald-300"
                          >
                            <div className="space-y-0.5">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                {d.tags.map((t) => (
                                  <span
                                    key={t}
                                    className={`text-[10px] px-1.5 py-0.2 rounded font-semibold ${
                                      d.sentiment === "CAUTION"
                                        ? "bg-amber-500/20 text-amber-300"
                                        : "bg-[#f04452]/20 text-[#ff7a85]"
                                    }`}
                                  >
                                    {t}
                                  </span>
                                ))}
                                <span>{d.title}</span>
                              </div>
                              <div className="tnum text-[11px] text-slate-500">
                                {d.published_at.replace("T", " ").slice(0, 16)} · {d.source}
                              </div>
                            </div>
                            <ExternalLink className="w-3.5 h-3.5 shrink-0 mt-0.5 text-slate-500" />
                          </a>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3.5 space-y-2">
                  <h3 className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-200">
                    <Newspaper className="w-3.5 h-3.5 text-amber-400" />
                    최신 뉴스 헤드라인 ({stock.news.length})
                  </h3>

                  {stock.news.length === 0 ? (
                    <p className="text-xs text-slate-500 py-2">최근 수집된 뉴스가 없습니다.</p>
                  ) : (
                    <ul className="divide-y divide-[#1a2432]">
                      {stock.news.map((n) => (
                        <li key={n.article_id} className="py-2 first:pt-0 last:pb-0">
                          <a
                            href={n.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="flex items-start justify-between gap-2 text-xs text-slate-200 hover:text-emerald-300"
                          >
                            <div>
                              <div className="leading-snug">{n.title}</div>
                              <div className="tnum text-[11px] text-slate-500 mt-0.5">
                                {n.press} · {n.published_at}
                              </div>
                            </div>
                            <ExternalLink className="w-3.5 h-3.5 shrink-0 mt-0.5 text-slate-500" />
                          </a>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </div>
          </aside>
        </div>
      )}
    </dialog>
  );
}
