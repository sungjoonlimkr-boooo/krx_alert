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
  BarChart3,
  ExternalLink,
  FileText,
  Newspaper,
  Sparkles,
  TrendingUp,
  X,
} from "lucide-react";
import type { OhlcvBar, StockDetailPayload } from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxBgBadgeClass,
  krxColorClass,
} from "../lib/format";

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

  // Manage native <dialog> top-layer modal open/close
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
      height: 310,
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

    // Horizontal Pivot / Support lines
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

    // Volume histogram overlay on bottom 22% (hide right-axis badge to avoid price label overlap)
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

    // Moving average lines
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
      height: 195,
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
            ? `${m.contraction_r1_pct.toFixed(1)}% → ${(m.contraction_r2_pct ?? 0).toFixed(
                1
              )}% → ${(m.contraction_r3_pct ?? 0).toFixed(1)}%`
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
          <aside className="w-full md:w-[600px] lg:w-[660px] h-[88svh] md:h-[100svh] bg-[#111720] border-t md:border-t-0 md:border-l border-[#263547] rounded-t-2xl md:rounded-none shadow-2xl flex flex-col overflow-hidden">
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
                  {stock.sector_name && (
                    <span className="text-xs text-emerald-300 font-medium">
                      {stock.sector_name}
                    </span>
                  )}
                </div>

                <div className="flex items-baseline gap-2.5 mt-1 flex-wrap tnum">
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
                    거래대금 {formatEok(stock.trading_value_100m)}
                    {stock.market_cap_100m > 0
                      ? ` · 시총 ${formatEok(stock.market_cap_100m)}`
                      : ""}
                    {stock.foreign_hold_pct > 0
                      ? ` · 외인 ${stock.foreign_hold_pct.toFixed(1)}%`
                      : ""}
                  </span>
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
                          : "bg-emerald-500/15 text-emerald-300 border-emerald-500/35"
                      }`}
                    >
                      {tag}
                    </span>
                  ))}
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

              {/* 1. Candlestick + MA Toggles + Volume + Pivot Lines */}
              <div className="rounded-xl bg-[#0e141d] border border-[#1f2a38] p-3 space-y-2.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
                    <TrendingUp className="w-3.5 h-3.5 text-emerald-400" />
                    <span>일봉 캔들차트 ({stock.ohlcv.length}거래일) · 거래량 · 피벗선</span>
                  </div>

                  {/* MA 20 / 50 / 150 / 200 Toggles */}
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
                  <div ref={candleContainerRef} className="w-full h-[310px]" />
                ) : (
                  <div className="h-44 flex items-center justify-center text-xs text-slate-500">
                    ETF/스팩 등 비후보 종목은 일봉 차트가 생략됩니다.
                  </div>
                )}
              </div>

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
                  <div ref={flowContainerRef} className="w-full h-[195px]" />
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
