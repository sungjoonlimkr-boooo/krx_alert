import { useEffect, useMemo, useRef, useState } from "react";
import {
  BarChartHorizontal,
  ChevronDown,
  ChevronUp,
  LayoutGrid,
  X,
} from "lucide-react";
import type { SectorMomentumItem, ThemeFlowItem } from "../types/snapshot";
import { formatEok, formatPct, krxColorClass } from "../lib/format";

interface ThemeMoneyFlowMapProps {
  themeFlows?: ThemeFlowItem[];
  fallbackSectors?: SectorMomentumItem[];
  activeThemeFilter: string | null;
  onSelectThemeFilter: (themeName: string | null) => void;
  hasPriorSlot: boolean;
}

interface TreemapRect {
  item: ThemeFlowItem;
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * Lightweight Squarified Treemap layout (Bruls, Huizing, van Wijk) in pure TypeScript.
 * Produces balanced, readable rectangular tiles without any external chart library bloat.
 */
function layoutSquarifiedTreemap(
  items: { item: ThemeFlowItem; weight: number }[],
  width: number,
  height: number
): TreemapRect[] {
  const valid = items.filter((d) => d.weight > 0);
  if (valid.length === 0 || width <= 0 || height <= 0) return [];

  const totalWeight = valid.reduce((acc, d) => acc + d.weight, 0);
  const totalArea = width * height;
  const scaled = valid.map((d) => ({
    item: d.item,
    area: (d.weight / totalWeight) * totalArea,
  }));

  const rects: TreemapRect[] = [];
  let x = 0;
  let y = 0;
  let w = width;
  let h = height;

  function worstAspect(row: typeof scaled, sideLength: number): number {
    if (row.length === 0 || sideLength <= 0) return Infinity;
    const sum = row.reduce((s, r) => s + r.area, 0);
    let maxA = 0;
    let minA = Infinity;
    for (const r of row) {
      if (r.area > maxA) maxA = r.area;
      if (r.area < minA) minA = r.area;
    }
    const s2 = sum * sum;
    const w2 = sideLength * sideLength;
    return Math.max((w2 * maxA) / s2, s2 / (w2 * Math.max(1e-6, minA)));
  }

  function flushRow(row: typeof scaled) {
    const rowArea = row.reduce((s, r) => s + r.area, 0);
    if (rowArea <= 0) return;

    if (w >= h) {
      // Lay out column vertically along left edge of remaining box
      const colWidth = rowArea / Math.max(1, h);
      let cy = y;
      for (const r of row) {
        const rh = r.area / Math.max(1, colWidth);
        rects.push({ item: r.item, x, y: cy, w: colWidth, h: rh });
        cy += rh;
      }
      x += colWidth;
      w = Math.max(0, w - colWidth);
    } else {
      // Lay out row horizontally along top edge of remaining box
      const rowHeight = rowArea / Math.max(1, w);
      let cx = x;
      for (const r of row) {
        const rw = r.area / Math.max(1, rowHeight);
        rects.push({ item: r.item, x: cx, y, w: rw, h: rowHeight });
        cx += rw;
      }
      y += rowHeight;
      h = Math.max(0, h - rowHeight);
    }
  }

  let currentRow: typeof scaled = [];
  for (const entry of scaled) {
    const shortSide = Math.max(1, Math.min(w, h));
    if (
      currentRow.length === 0 ||
      worstAspect([...currentRow, entry], shortSide) <=
        worstAspect(currentRow, shortSide)
    ) {
      currentRow.push(entry);
    } else {
      flushRow(currentRow);
      currentRow = [entry];
    }
  }
  if (currentRow.length > 0) {
    flushRow(currentRow);
  }

  return rects;
}

function tileSurfaceColors(avgChangePct: number, isSelected: boolean) {
  const clamped = Math.min(8, Math.abs(avgChangePct)) / 8;
  if (avgChangePct >= 0) {
    return {
      bg: `rgba(240, 68, 82, ${0.12 + clamped * 0.34})`,
      border: isSelected
        ? "#10b981"
        : `rgba(240, 68, 82, ${0.28 + clamped * 0.38})`,
    };
  }
  return {
    bg: `rgba(59, 130, 246, ${0.12 + clamped * 0.34})`,
    border: isSelected
      ? "#10b981"
      : `rgba(59, 130, 246, ${0.28 + clamped * 0.38})`,
  };
}

export function ThemeMoneyFlowMap({
  themeFlows,
  fallbackSectors,
  activeThemeFilter,
  onSelectThemeFilter,
  hasPriorSlot,
}: ThemeMoneyFlowMapProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [viewMode, setViewMode] = useState<"TREEMAP" | "DELTA_BAR">(() =>
    typeof window !== "undefined" && window.innerWidth < 640
      ? "DELTA_BAR"
      : "TREEMAP"
  );
  const [sizeMetric, setSizeMetric] = useState<"TOTAL" | "DELTA">("TOTAL");

  const containerRef = useRef<HTMLDivElement | null>(null);
  const [boxWidth, setBoxWidth] = useState<number>(960);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    if (el.clientWidth > 0) setBoxWidth(el.clientWidth);
    const ro = new ResizeObserver((entries) => {
      const nextW = entries[0]?.contentRect.width;
      if (nextW && nextW > 0) setBoxWidth(nextW);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [collapsed, viewMode]);

  // Graceful fallback to `leading_sectors` when rendering legacy snapshots without `theme_flows`
  const normalizedFlows: ThemeFlowItem[] = useMemo(() => {
    if (themeFlows && themeFlows.length > 0) {
      return themeFlows;
    }
    return (fallbackSectors ?? []).map((sec) => ({
      theme_name: sec.name,
      theme_code: sec.group_id,
      theme_heat_score: sec.money_flow_score,
      stock_count: sec.total_count,
      advancing_count: sec.rising_count,
      total_trading_value: sec.total_trading_value_100m,
      slot_value_delta: sec.slot_value_delta_100m ?? sec.total_trading_value_100m,
      slot_value_delta_pct: null,
      avg_change_pct: sec.avg_change_pct,
      top_leaders: sec.leaders,
    }));
  }, [themeFlows, fallbackSectors]);

  const treemapHeight = 276;
  const treemapRects = useMemo(() => {
    const top16 = [...normalizedFlows]
      .map((item) => {
        const rawWeight =
          sizeMetric === "DELTA" && hasPriorSlot
            ? Math.max(5, item.slot_value_delta)
            : Math.max(10, item.total_trading_value);
        // Gentle square-root compression keeps mid-cap surging themes legible next to mega-cap themes
        return { item, weight: Math.pow(rawWeight, 0.72) };
      })
      .sort((a, b) => b.weight - a.weight)
      .slice(0, 16);

    return layoutSquarifiedTreemap(top16, boxWidth, treemapHeight);
  }, [normalizedFlows, sizeMetric, hasPriorSlot, boxWidth]);

  const deltaTop10 = useMemo(() => {
    return [...normalizedFlows]
      .sort((a, b) => {
        const aVal = hasPriorSlot ? a.slot_value_delta : a.total_trading_value;
        const bVal = hasPriorSlot ? b.slot_value_delta : b.total_trading_value;
        return bVal - aVal;
      })
      .slice(0, 10);
  }, [normalizedFlows, hasPriorSlot]);

  if (normalizedFlows.length === 0) return null;

  const maxDeltaVal = Math.max(
    1,
    ...deltaTop10.map((t) =>
      hasPriorSlot ? t.slot_value_delta : t.total_trading_value
    )
  );

  return (
    <section
      aria-labelledby="theme-flow-map-heading"
      className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3"
    >
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2.5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h2
                id="theme-flow-map-heading"
                className="text-sm sm:text-base font-bold text-slate-100"
              >
                테마별 자금 흐름 맵 (Theme Money Flow Map)
              </h2>
              <span className="text-[11px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-medium">
                클릭 시 해당 주도 테마로 하단 종목 즉시 필터링
              </span>
            </div>
          </div>

          <button
            type="button"
            id="btn-collapse-theme-map"
            aria-expanded={!collapsed}
            onClick={() => setCollapsed((p) => !p)}
            className="md:hidden inline-flex items-center gap-1 px-2 py-1 rounded bg-[#161e2a] border border-[#243244] text-xs text-slate-300 cursor-pointer"
          >
            {collapsed ? (
              <>
                펼치기 <ChevronDown className="w-3.5 h-3.5" />
              </>
            ) : (
              <>
                접기 <ChevronUp className="w-3.5 h-3.5" />
              </>
            )}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {activeThemeFilter && (
            <button
              type="button"
              id="active-theme-filter-chip"
              onClick={() => onSelectThemeFilter(null)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-emerald-500 text-slate-950 text-xs font-bold cursor-pointer"
            >
              <span>필터: {activeThemeFilter}</span>
              <X className="w-3.5 h-3.5" />
            </button>
          )}

          {!collapsed && viewMode === "TREEMAP" && hasPriorSlot && (
            <div className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setSizeMetric("TOTAL")}
                className={`px-2 py-1 rounded font-medium cursor-pointer ${
                  sizeMetric === "TOTAL"
                    ? "bg-slate-200 text-slate-950 font-semibold"
                    : "text-slate-300"
                }`}
              >
                면적: 누적 거래대금
              </button>
              <button
                type="button"
                onClick={() => setSizeMetric("DELTA")}
                className={`px-2 py-1 rounded font-medium cursor-pointer ${
                  sizeMetric === "DELTA"
                    ? "bg-amber-400 text-slate-950 font-semibold"
                    : "text-slate-300"
                }`}
              >
                면적: 직전구간 순증
              </button>
            </div>
          )}

          <div
            role="group"
            aria-label="테마 맵 보기 방식 전환"
            className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs"
          >
            <button
              type="button"
              id="btn-theme-view-treemap"
              onClick={() => {
                setCollapsed(false);
                setViewMode("TREEMAP");
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded font-medium cursor-pointer ${
                viewMode === "TREEMAP" && !collapsed
                  ? "bg-emerald-500 text-slate-950 font-semibold"
                  : "text-slate-300 hover:bg-[#1c2635]"
              }`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
              자금 유입 트리맵
            </button>
            <button
              type="button"
              id="btn-theme-view-deltabar"
              onClick={() => {
                setCollapsed(false);
                setViewMode("DELTA_BAR");
              }}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded font-medium cursor-pointer ${
                viewMode === "DELTA_BAR" && !collapsed
                  ? "bg-emerald-500 text-slate-950 font-semibold"
                  : "text-slate-300 hover:bg-[#1c2635]"
              }`}
            >
              <BarChartHorizontal className="w-3.5 h-3.5" />
              구간 급증 TOP 10
            </button>
          </div>

          <button
            type="button"
            aria-expanded={!collapsed}
            onClick={() => setCollapsed((p) => !p)}
            className="hidden md:inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-[#161e2a] hover:bg-[#1c2635] border border-[#243244] text-xs text-slate-300 cursor-pointer"
          >
            {collapsed ? (
              <>
                펼치기 <ChevronDown className="w-3.5 h-3.5" />
              </>
            ) : (
              <>
                접기 <ChevronUp className="w-3.5 h-3.5" />
              </>
            )}
          </button>
        </div>
      </div>

      {!collapsed && (
        <div ref={containerRef} className="w-full">
          {viewMode === "TREEMAP" ? (
            <div
              style={{ height: `${treemapHeight}px` }}
              className="relative w-full rounded-lg overflow-hidden bg-[#0c1118]"
            >
              {treemapRects.map((r) => {
                const selected = activeThemeFilter === r.item.theme_name;
                const colors = tileSurfaceColors(r.item.avg_change_pct, selected);
                const showSub = r.w >= 115 && r.h >= 58;
                const showLeader = r.w >= 150 && r.h >= 82 && r.item.top_leaders.length > 0;

                return (
                  <button
                    key={r.item.theme_name}
                    type="button"
                    onClick={() =>
                      onSelectThemeFilter(selected ? null : r.item.theme_name)
                    }
                    title={`${r.item.theme_name} | 평균 ${formatPct(
                      r.item.avg_change_pct
                    )} | 총 거래대금 ${formatEok(
                      r.item.total_trading_value
                    )} | 직전구간 +${formatEok(r.item.slot_value_delta)} | 온도 ${
                      r.item.theme_heat_score
                    }점`}
                    style={{
                      left: `${r.x + 1.5}px`,
                      top: `${r.y + 1.5}px`,
                      width: `${Math.max(0, r.w - 3)}px`,
                      height: `${Math.max(0, r.h - 3)}px`,
                      backgroundColor: colors.bg,
                      borderColor: colors.border,
                    }}
                    className={`absolute rounded-md border p-2 text-left overflow-hidden flex flex-col justify-between transition-transform hover:z-10 cursor-pointer ${
                      selected ? "ring-2 ring-emerald-400 z-10" : ""
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="font-bold text-xs text-slate-100 truncate leading-tight">
                        {r.item.theme_name}
                      </div>
                      <div
                        className={`tnum text-xs font-bold mt-0.5 ${krxColorClass(
                          r.item.avg_change_pct
                        )}`}
                      >
                        {formatPct(r.item.avg_change_pct)}
                      </div>
                    </div>

                    {showSub && (
                      <div className="space-y-0.5 min-w-0">
                        {showLeader && (
                          <div className="text-[10px] text-slate-300/90 truncate">
                            {r.item.top_leaders
                              .slice(0, 2)
                              .map((l) => l.name)
                              .join(" · ")}
                          </div>
                        )}
                        <div className="tnum text-[10px] text-slate-300/85 truncate">
                          {sizeMetric === "DELTA" && hasPriorSlot
                            ? `구간 +${formatEok(r.item.slot_value_delta)}`
                            : formatEok(r.item.total_trading_value)}
                        </div>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          ) : (
            /* Horizontal Delta Bar Chart (Top 10 surging themes) */
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {deltaTop10.map((tf, idx) => {
                const selected = activeThemeFilter === tf.theme_name;
                const metricVal = hasPriorSlot
                  ? tf.slot_value_delta
                  : tf.total_trading_value;
                const pctWidth = Math.max(
                  6,
                  Math.round((metricVal / maxDeltaVal) * 100)
                );

                return (
                  <button
                    key={tf.theme_name}
                    type="button"
                    onClick={() =>
                      onSelectThemeFilter(selected ? null : tf.theme_name)
                    }
                    className={`rounded-lg p-2.5 text-left border transition-colors cursor-pointer ${
                      selected
                        ? "bg-emerald-500/15 border-emerald-400"
                        : "bg-[#151d28] hover:bg-[#1a2433] border-[#223042]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 text-xs mb-1.5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="tnum text-[11px] text-slate-400 font-semibold">
                          #{idx + 1}
                        </span>
                        <span className="font-bold text-slate-100 truncate">
                          {tf.theme_name}
                        </span>
                        <span
                          className={`tnum font-semibold shrink-0 ${krxColorClass(
                            tf.avg_change_pct
                          )}`}
                        >
                          {formatPct(tf.avg_change_pct)}
                        </span>
                      </div>

                      <div className="tnum text-right shrink-0">
                        <span className="font-bold text-amber-300">
                          {hasPriorSlot ? "+" : ""}
                          {formatEok(metricVal)}
                        </span>
                        {tf.slot_value_delta_pct !== null && (
                          <span className="text-[10px] text-slate-400 ml-1">
                            (+{tf.slot_value_delta_pct.toFixed(0)}%)
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="h-2 w-full rounded-full bg-[#0c1118] overflow-hidden">
                      <div
                        style={{ width: `${pctWidth}%` }}
                        className={`h-full rounded-full ${
                          tf.avg_change_pct >= 0 ? "bg-[#f04452]" : "bg-[#3b82f6]"
                        }`}
                      />
                    </div>

                    <div className="flex items-center justify-between text-[10px] text-slate-400 mt-1.5">
                      <span className="truncate">
                        주도:{" "}
                        {tf.top_leaders
                          .slice(0, 3)
                          .map((l) => `${l.name}(${formatPct(l.change_pct, 1)})`)
                          .join(", ") || "-"}
                      </span>
                      <span className="tnum shrink-0 ml-2">
                        온도 {tf.theme_heat_score.toFixed(0)}점
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
