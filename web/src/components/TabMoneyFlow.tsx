import { useState } from "react";
import { Filter, Layers } from "lucide-react";
import type {
  MarketType,
  MoneyFlowSection,
  RankedStockItem,
  SectorMomentumItem,
  StockDetailPayload,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxBgBadgeClass,
  krxColorClass,
  matchesThemeFilter,
} from "../lib/format";
import { DeltaBadge } from "./DeltaBadge";
import {
  IntradayValueSparkbar,
  RvolGaugeBar,
  ThemeHierarchyBadge,
} from "./MicroFlowVisuals";

interface TabMoneyFlowProps {
  data: MoneyFlowSection;
  activeThemeFilter: string | null;
  stockDetails: Record<string, StockDetailPayload>;
  onSelectStock: (code: string) => void;
}

function SectorHeatmapCard({
  sector,
  onSelectStock,
}: {
  sector: SectorMomentumItem;
  onSelectStock: (code: string) => void;
}) {
  const isUp = sector.avg_change_pct >= 0;
  const intensity = Math.min(1, Math.abs(sector.avg_change_pct) / 7);
  const surfaceStyle = isUp
    ? {
        backgroundColor: `rgba(240, 68, 82, ${0.05 + intensity * 0.13})`,
        borderColor: `rgba(240, 68, 82, ${0.22 + intensity * 0.25})`,
      }
    : {
        backgroundColor: `rgba(59, 130, 246, ${0.05 + intensity * 0.13})`,
        borderColor: `rgba(59, 130, 246, ${0.22 + intensity * 0.25})`,
      };

  const breadthPct = Math.round(sector.breadth_ratio * 100);

  return (
    <div
      style={surfaceStyle}
      className="rounded-lg border p-3 flex flex-col justify-between gap-2.5 transition-colors"
    >
      <div className="space-y-1.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-900/75 text-slate-300 border border-slate-700/70">
                {sector.group_type === "INDUSTRY" ? "업종" : "테마"}
              </span>
              <h4 className="font-bold text-sm text-slate-100 truncate">
                {sector.name}
              </h4>
            </div>
          </div>
          <span
            className={`tnum text-sm font-bold shrink-0 ${krxColorClass(
              sector.avg_change_pct
            )}`}
          >
            {formatPct(sector.avg_change_pct)}
          </span>
        </div>

        <div className="flex items-center justify-between text-[11px] text-slate-300 tnum">
          <span>
            유입강도{" "}
            <strong className="text-emerald-300">
              {sector.money_flow_score.toFixed(1)}
            </strong>
            점
          </span>
          <span>거래대금 {formatEok(sector.total_trading_value_100m)}</span>
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between text-[10px] text-slate-400 tnum">
            <span>
              상승종목 {sector.rising_count}/{sector.total_count} ({breadthPct}%)
            </span>
            <DeltaBadge delta={sector.delta} />
          </div>
          <div className="h-1 w-full rounded-full bg-slate-900/80 overflow-hidden">
            <div
              style={{ width: `${breadthPct}%` }}
              className="h-full bg-emerald-400"
            />
          </div>
        </div>
      </div>

      {sector.leaders.length > 0 && (
        <div className="pt-2 border-t border-slate-800/80 flex flex-wrap gap-1.5">
          {sector.leaders.map((ld) => (
            <button
              key={ld.code}
              type="button"
              onClick={() => onSelectStock(ld.code)}
              className="inline-flex items-center gap-1 rounded px-2 py-1 bg-slate-950/75 hover:bg-slate-900 border border-slate-700/80 hover:border-emerald-500/50 text-[11px] transition-colors cursor-pointer"
            >
              <span className="font-medium text-slate-200">{ld.name}</span>
              <span className={`tnum font-semibold ${krxColorClass(ld.change_pct)}`}>
                {formatPct(ld.change_pct, 1)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function MoneyFlowTable({
  captionId,
  title,
  subtitle,
  rows,
  mode,
  onSelectStock,
}: {
  captionId: string;
  title: string;
  subtitle: string;
  rows: RankedStockItem[];
  mode: "VALUE" | "SURGE";
  onSelectStock: (code: string) => void;
}) {
  return (
    <div className="rounded-xl bg-[#111720] border border-[#1f2a38] overflow-hidden">
      <div className="px-4 py-3 border-b border-[#1f2a38] flex items-center justify-between gap-2">
        <div>
          <h3 id={captionId} className="text-sm font-bold text-slate-100">
            {title}
          </h3>
          <p className="text-[11px] text-slate-400">{subtitle}</p>
        </div>
        <span className="tnum text-xs text-slate-400">{rows.length}종목</span>
      </div>

      <div
        tabIndex={0}
        role="region"
        aria-labelledby={captionId}
        className="table-region max-h-[620px]"
      >
        <table className="text-xs text-left">
          <thead className="bg-[#151d28] text-slate-400 border-b border-[#223042]">
            <tr>
              <th scope="col" className="py-2.5 pl-3 pr-1.5 font-medium w-8">
                #
              </th>
              <th scope="col" className="py-2.5 px-2 font-medium">
                종목 · 주도테마/재료
              </th>
              <th scope="col" className="py-2.5 px-2 font-medium text-right">
                현재가 · 등락률
              </th>
              <th scope="col" className="py-2.5 px-2 font-medium text-right">
                {mode === "VALUE" ? "거래대금 · 4구간" : "전일비 · 대금"}
              </th>
              <th
                scope="col"
                className="py-2.5 px-2 font-medium text-right hidden sm:table-cell"
              >
                RVOL(20일)
              </th>
              <th scope="col" className="py-2.5 pl-2 pr-3 font-medium text-right">
                회차 변화
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1a2432]">
            {rows.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-8 text-center text-slate-500">
                  필터 조건에 해당하는 종목이 없습니다.
                </td>
              </tr>
            ) : (
              rows.map((row, idx) => (
                <tr
                  key={row.code}
                  onClick={() => onSelectStock(row.code)}
                  className="hover:bg-[#182230] transition-colors cursor-pointer"
                >
                  <td className="py-2.5 pl-3 pr-1.5 tnum text-slate-500 font-medium">
                    {idx + 1}
                  </td>
                  <td className="py-2.5 px-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="font-semibold text-slate-100">{row.name}</span>
                      <span className="text-[10px] px-1 py-0.2 rounded bg-slate-800 text-slate-400 tnum">
                        {row.code} · {row.market === "KOSPI" ? "코스피" : "코스닥"}
                      </span>
                      {row.is_etf_etn_spac && (
                        <span className="text-[10px] px-1 rounded bg-slate-700/70 text-slate-300">
                          {row.security_type}
                        </span>
                      )}
                    </div>
                    <div className="mt-1">
                      <ThemeHierarchyBadge
                        item={row}
                        fallbackSector={row.sector_name}
                      />
                    </div>
                  </td>
                  <td className="py-2.5 px-2 text-right tnum whitespace-nowrap">
                    <div className="font-medium text-slate-100">
                      {formatPrice(row.price)}
                    </div>
                    <span
                      className={`inline-block mt-0.5 px-1.5 py-0.5 rounded text-[11px] font-semibold ${krxBgBadgeClass(
                        row.change_pct
                      )}`}
                    >
                      {formatPct(row.change_pct)}
                    </span>
                  </td>
                  <td className="py-2.5 px-2 text-right whitespace-nowrap">
                    <div className="tnum font-semibold text-slate-100">
                      {mode === "VALUE" ? (
                        formatEok(row.trading_value_100m)
                      ) : (
                        <span className="text-amber-300">
                          {Math.round(row.volume_surge_pct).toLocaleString()}%
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex justify-end items-center gap-1.5">
                      {mode === "SURGE" && (
                        <span className="tnum text-[11px] text-slate-400">
                          {formatEok(row.trading_value_100m)}
                        </span>
                      )}
                      <IntradayValueSparkbar
                        valueDeltas={row.value_deltas}
                        accelRatio={row.value_accel_ratio}
                      />
                    </div>
                  </td>
                  <td className="py-2.5 px-2 text-right whitespace-nowrap hidden sm:table-cell">
                    <RvolGaugeBar
                      rvol={row.rvol_20d}
                      projectedRvol={row.rvol_projected}
                    />
                  </td>
                  <td className="py-2.5 pl-2 pr-3 text-right whitespace-nowrap">
                    <DeltaBadge delta={row.delta} />
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TabMoneyFlow({
  data,
  activeThemeFilter,
  stockDetails,
  onSelectStock,
}: TabMoneyFlowProps) {
  const [marketFilter, setMarketFilter] = useState<"ALL" | MarketType>("ALL");
  const [minTradingValEok, setMinTradingValEok] = useState<number>(0);
  const [excludeEtfSpac, setExcludeEtfSpac] = useState<boolean>(true);

  const applyFilters = (items: RankedStockItem[]) =>
    items
      .filter((item) => {
        if (!matchesThemeFilter(item, activeThemeFilter, stockDetails)) return false;
        if (marketFilter !== "ALL" && item.market !== marketFilter) return false;
        if (excludeEtfSpac && item.is_etf_etn_spac) return false;
        if (minTradingValEok > 0 && item.trading_value_100m < minTradingValEok) return false;
        return true;
      })
      .slice(0, 30);

  const filteredValueTop = applyFilters(data.trading_value_top);
  const filteredSurgeTop = applyFilters(data.volume_surge_top);
  const topSectors = data.leading_sectors.slice(0, 10);

  return (
    <div className="space-y-4">
      {/* 1. Client Filter Toolbar */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] px-4 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-xs font-semibold text-slate-300 mr-1">
            <Filter className="w-3.5 h-3.5 text-emerald-400" />
            시장 · 거래대금 필터
          </span>

          <div className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs">
            {(["ALL", "KOSPI", "KOSDAQ"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMarketFilter(m)}
                className={`px-2.5 py-1 rounded font-medium cursor-pointer ${
                  marketFilter === m
                    ? "bg-emerald-500 text-slate-950 font-semibold"
                    : "text-slate-300 hover:bg-[#1c2635]"
                }`}
              >
                {m === "ALL" ? "전체" : m}
              </button>
            ))}
          </div>

          <div className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs">
            {[
              { val: 0, label: "대금 전체" },
              { val: 100, label: "100억+" },
              { val: 300, label: "300억+" },
              { val: 500, label: "500억+" },
            ].map((opt) => (
              <button
                key={opt.val}
                type="button"
                onClick={() => setMinTradingValEok(opt.val)}
                className={`tnum px-2.5 py-1 rounded font-medium cursor-pointer ${
                  minTradingValEok === opt.val
                    ? "bg-amber-500 text-slate-950 font-semibold"
                    : "text-slate-300 hover:bg-[#1c2635]"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-xs text-slate-200 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={excludeEtfSpac}
            onChange={(e) => setExcludeEtfSpac(e.target.checked)}
            className="w-4 h-4 rounded"
          />
          <span>ETF · ETN · 스팩 제외</span>
        </label>
      </div>

      {/* 2. Side-by-Side Responsive Tables: Trading Value TOP 30 & Volume Surge TOP 30 */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <MoneyFlowTable
          captionId="table-trading-value-top"
          title="거래대금 상위 TOP 30"
          subtitle="4구간 자금 가속 스파크바 · 20일 상대 거래강도(RVOL) 통합"
          rows={filteredValueTop}
          mode="VALUE"
          onSelectStock={onSelectStock}
        />
        <MoneyFlowTable
          captionId="table-volume-surge-top"
          title="거래량 급증 TOP 30"
          subtitle="전일 거래량 대비 폭발적 수급 유입 종목"
          rows={filteredSurgeTop}
          mode="SURGE"
          onSelectStock={onSelectStock}
        />
      </div>

      {/* 3. Leading Industry & Theme Momentum Cards TOP 10 */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="w-4 h-4 text-emerald-400" />
            <h3 className="text-sm sm:text-base font-bold text-slate-100">
              업종 · 테마 모멘텀 브레스 카드 TOP 10
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            평균 등락률(40%) + 상승종목 비율(25%) + 거래대금 합계(35%) 정규화
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-2.5">
          {topSectors.map((sec) => (
            <SectorHeatmapCard
              key={`${sec.group_type}-${sec.group_id}`}
              sector={sec}
              onSelectStock={onSelectStock}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
