import { useState } from "react";
import { Compass, Sparkles, ChevronRight } from "lucide-react";
import type {
  ConfluenceItem,
  ConfluencePillar,
  StockDetailPayload,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxColorClass,
  matchesThemeFilter,
  PILLAR_META,
} from "../lib/format";
import { DeltaBadge } from "./DeltaBadge";
import {
  IntradayValueSparkbar,
  RvolGaugeBar,
  ThemeHierarchyBadge,
} from "./MicroFlowVisuals";

interface ConfluenceRadarProps {
  items: ConfluenceItem[];
  isMarketClose: boolean;
  activeThemeFilter: string | null;
  stockDetails: Record<string, StockDetailPayload>;
  onSelectStock: (code: string) => void;
}

const FILTER_PILLARS: { key: "ALL" | "HIGH" | ConfluencePillar; label: string }[] = [
  { key: "ALL", label: "전체 포착" },
  { key: "HIGH", label: "3축 이상 집중" },
  { key: "MONEY_FLOW", label: "자금유입" },
  { key: "SECTOR", label: "주도섹터" },
  { key: "SMART_MONEY", label: "스마트머니" },
  { key: "PATTERN", label: "기술패턴" },
  { key: "CATALYST", label: "공시·내러티브" },
];

export function ConfluenceRadar({
  items,
  isMarketClose,
  activeThemeFilter,
  stockDetails,
  onSelectStock,
}: ConfluenceRadarProps) {
  const [filterKey, setFilterKey] = useState<"ALL" | "HIGH" | ConfluencePillar>("ALL");
  const [expanded, setExpanded] = useState(false);

  const filtered = items.filter((item) => {
    if (!matchesThemeFilter(item, activeThemeFilter, stockDetails)) return false;
    if (filterKey === "ALL") return true;
    if (filterKey === "HIGH") return item.pillar_count >= 3;
    return item.matched_pillars.includes(filterKey);
  });

  const visibleItems = expanded ? filtered : filtered.slice(0, 8);

  return (
    <section
      aria-labelledby="confluence-radar-heading"
      className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3.5"
    >
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2.5">
        <div className="flex items-start sm:items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-amber-500/15 border border-amber-500/35 flex items-center justify-center shrink-0">
            <Compass className="w-4 h-4 text-amber-400" />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h2
                id="confluence-radar-heading"
                className="text-sm sm:text-base font-bold text-slate-100"
              >
                통합 시그널 레이더 — 오늘의 핵심 포착
              </h2>
              <span className="text-[11px] px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 font-medium">
                {isMarketClose ? "익일 관심종목 리포트" : "장중 실시간 교집합"} · {filtered.length}종목
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-0.5">
              자금유입 · 주도테마 · 외인/기관 수급 · 차트패턴 · 호재공시/내러티브 5대 축 중{" "}
              <strong className="text-slate-200">2개 이상 동시 충족</strong> 종목
            </p>
          </div>
        </div>

        {/* Pillar quick filter chips */}
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
          {FILTER_PILLARS.map((fp) => {
            const active = filterKey === fp.key;
            return (
              <button
                key={fp.key}
                type="button"
                onClick={() => setFilterKey(fp.key)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
                  active
                    ? "bg-emerald-500 text-slate-950 font-semibold"
                    : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
                }`}
              >
                {fp.label}
              </button>
            );
          })}
        </div>
      </div>

      {visibleItems.length === 0 ? (
        <div className="py-8 text-center text-xs text-slate-400">
          선택한 조건을 동시에 충족하는 종목이 없습니다.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2.5">
          {visibleItems.map((item) => (
            <div
              key={item.code}
              role="button"
              tabIndex={0}
              onClick={() => onSelectStock(item.code)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelectStock(item.code);
                }
              }}
              className="group text-left rounded-lg bg-[#151d28] hover:bg-[#1a2433] border border-[#222f40] hover:border-emerald-500/45 p-3 transition-all flex flex-col justify-between gap-2.5 cursor-pointer"
            >
              <div className="space-y-2 w-full">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 space-y-1">
                    <div className="flex items-center gap-1.5">
                      <span className="font-bold text-sm text-slate-100 truncate group-hover:text-emerald-300 transition-colors">
                        {item.name}
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 tnum shrink-0">
                        {item.code} · {item.market}
                      </span>
                    </div>
                    <ThemeHierarchyBadge
                      item={item}
                      fallbackSector={item.sector_name}
                    />
                  </div>

                  {/* Confluence Score Badge */}
                  <div className="text-right shrink-0">
                    <div className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-xs font-bold tnum">
                      {item.confluence_score.toFixed(0)}점
                      <span className="text-[10px] font-medium text-emerald-400/90">
                        ({item.pillar_count}축)
                      </span>
                    </div>
                  </div>
                </div>

                {/* Price + Trading Value */}
                <div className="flex items-baseline justify-between gap-2 pt-0.5">
                  <div className="flex items-baseline gap-1.5 tnum">
                    <span className="text-sm font-bold text-slate-100">
                      {formatPrice(item.price)}원
                    </span>
                    <span className={`text-xs font-semibold ${krxColorClass(item.change_pct)}`}>
                      {formatPct(item.change_pct)}
                    </span>
                  </div>
                  <span className="tnum text-[11px] text-slate-400">
                    대금 {formatEok(item.trading_value_100m)}
                  </span>
                </div>

                {/* Inline Micro-Charts: 4-Slot Value Sparkbar + 20d RVOL Gauge */}
                <div className="rounded bg-[#0f151e] border border-[#1d2837] px-2.5 py-1.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] text-slate-400">구간자금</span>
                    <IntradayValueSparkbar
                      valueDeltas={item.value_deltas}
                      accelRatio={item.value_accel_ratio}
                    />
                  </div>
                  <RvolGaugeBar
                    rvol={item.rvol_20d}
                    projectedRvol={item.rvol_projected}
                  />
                </div>

                {/* Matched Pillar Chips */}
                <div className="flex flex-wrap gap-1">
                  {item.matched_pillars.map((p) => (
                    <span
                      key={p}
                      className={`text-[10px] px-1.5 py-0.5 rounded font-medium ${PILLAR_META[p].className}`}
                    >
                      {PILLAR_META[p].shortLabel}
                    </span>
                  ))}
                </div>

                <p className="text-[11px] text-slate-300/90 leading-relaxed line-clamp-2">
                  {item.rationale}
                </p>

                {item.summary_3line && item.summary_3line.length > 0 && (
                  <div className="rounded bg-[#0f151e] border border-[#223042] p-2 space-y-0.5 text-[11px] text-slate-300">
                    <div className="flex items-center gap-1 text-[10px] text-amber-300 font-semibold mb-0.5">
                      <Sparkles className="w-3 h-3" />
                      AI 종합 브리핑
                    </div>
                    {item.summary_3line.map((line, i) => (
                      <p key={i} className="leading-snug">
                        • {line}
                      </p>
                    ))}
                  </div>
                )}
              </div>

              <div className="pt-2 border-t border-[#1e2a39] flex items-center justify-between w-full">
                <DeltaBadge delta={item.delta} showRank />
                <span className="inline-flex items-center text-[11px] text-slate-400 group-hover:text-emerald-300">
                  차트·수급
                  <ChevronRight className="w-3.5 h-3.5" />
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      {filtered.length > 8 && (
        <div className="flex justify-center pt-1">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="text-xs px-3.5 py-1.5 rounded-md bg-[#161e2a] hover:bg-[#1d2736] border border-[#263548] text-slate-300 font-medium cursor-pointer"
          >
            {expanded ? "상위 8종목만 접기" : `포착 종목 전체 보기 (+${filtered.length - 8}종목)`}
          </button>
        </div>
      )}
    </section>
  );
}
