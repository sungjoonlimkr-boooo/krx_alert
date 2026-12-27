import { useState } from "react";
import { Building2, Info } from "lucide-react";
import type {
  InvestorFlowPoint,
  MarketType,
  SmartMoneyBadge,
  SmartMoneySection,
  StockDetailPayload,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  formatSignedEok,
  krxBgBadgeClass,
  krxColorClass,
  matchesThemeFilter,
  SMART_MONEY_BADGE_META,
} from "../lib/format";
import { DeltaBadge } from "./DeltaBadge";
import {
  IntradayValueSparkbar,
  RvolGaugeBar,
  ThemeHierarchyBadge,
} from "./MicroFlowVisuals";

interface TabSmartMoneyProps {
  data: SmartMoneySection;
  activeThemeFilter: string | null;
  stockDetails: Record<string, StockDetailPayload>;
  onSelectStock: (code: string) => void;
}

function MiniFlowBars({ points }: { points: InvestorFlowPoint[] }) {
  const recent = points.slice(-10);
  if (recent.length === 0) {
    return <span className="text-[11px] text-slate-500">-</span>;
  }
  const maxAbs = Math.max(
    1,
    ...recent.map((p) => Math.abs(p.foreign_net_qty + p.inst_net_qty))
  );

  return (
    <div
      className="inline-flex items-center gap-0.5 h-6"
      title="최근 10거래일 (외인+기관) 일별 순매수 추이"
    >
      {recent.map((pt) => {
        const net = pt.foreign_net_qty + pt.inst_net_qty;
        const heightPct = Math.max(20, Math.round((Math.abs(net) / maxAbs) * 100));
        return (
          <span
            key={pt.date}
            style={{ height: `${heightPct}%` }}
            className={`w-1.5 rounded-xs ${
              net > 0 ? "bg-[#f04452]" : net < 0 ? "bg-[#3b82f6]" : "bg-slate-600"
            }`}
          />
        );
      })}
    </div>
  );
}

export function TabSmartMoney({
  data,
  activeThemeFilter,
  stockDetails,
  onSelectStock,
}: TabSmartMoneyProps) {
  const [badgeFilter, setBadgeFilter] = useState<"ALL" | SmartMoneyBadge>("ALL");
  const [marketFilter, setMarketFilter] = useState<"ALL" | MarketType>("ALL");
  const [sortBy, setSortBy] = useState<"SCORE" | "AMOUNT" | "INTENSITY">("SCORE");

  const filtered = data.items
    .filter((item) => {
      if (!matchesThemeFilter(item, activeThemeFilter, stockDetails)) return false;
      if (marketFilter !== "ALL" && item.market !== marketFilter) return false;
      if (badgeFilter !== "ALL" && !item.badges.includes(badgeFilter)) return false;
      return true;
    })
    .sort((a, b) => {
      if (sortBy === "AMOUNT") return b.combined_net_buy_100m - a.combined_net_buy_100m;
      if (sortBy === "INTENSITY") return b.intensity_pct_of_mcap - a.intensity_pct_of_mcap;
      return b.smart_money_score - a.smart_money_score;
    });

  return (
    <div className="space-y-4">
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <Building2 className="w-4 h-4 text-sky-400" />
            <h3 id="smart-money-table-heading" className="text-sm sm:text-base font-bold text-slate-100">
              기관 · 외국인 스마트머니 포착 ({filtered.length}종목)
            </h3>
            <span
              className={`text-[11px] px-2 py-0.5 rounded border font-medium ${
                data.is_provisional
                  ? "bg-amber-500/15 text-amber-300 border-amber-500/35"
                  : "bg-emerald-500/15 text-emerald-300 border-emerald-500/35"
              }`}
            >
              {data.is_provisional ? "장중 잠정치 + 일별 누적 결합" : "장마감 확정 수급"}
            </span>
          </div>

          <div className="inline-flex items-center gap-1.5 text-[11px] text-slate-400">
            <Info className="w-3.5 h-3.5 text-slate-400 shrink-0" />
            <span>종목 클릭 시 4구간 자금 가속 및 20일 누적 수급 차트 확인</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setBadgeFilter("ALL")}
              className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer ${
                badgeFilter === "ALL"
                  ? "bg-emerald-500 text-slate-950 font-semibold"
                  : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
              }`}
            >
              전체 시그널
            </button>
            {(Object.keys(SMART_MONEY_BADGE_META) as SmartMoneyBadge[]).map((bKey) => {
              const meta = SMART_MONEY_BADGE_META[bKey];
              const active = badgeFilter === bKey;
              const count = data.items.filter((i) => i.badges.includes(bKey)).length;
              return (
                <button
                  key={bKey}
                  type="button"
                  title={meta.desc}
                  onClick={() => setBadgeFilter(bKey)}
                  className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer transition-colors ${
                    active
                      ? "bg-emerald-500 text-slate-950 font-semibold"
                      : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
                  }`}
                >
                  {meta.label} <span className="tnum opacity-75">({count})</span>
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs">
              {(["ALL", "KOSPI", "KOSDAQ"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMarketFilter(m)}
                  className={`px-2 py-1 rounded font-medium cursor-pointer ${
                    marketFilter === m
                      ? "bg-emerald-500 text-slate-950 font-semibold"
                      : "text-slate-300"
                  }`}
                >
                  {m === "ALL" ? "전체" : m}
                </button>
              ))}
            </div>

            <select
              aria-label="스마트머니 정렬 기준"
              value={sortBy}
              onChange={(e) =>
                setSortBy(e.target.value as "SCORE" | "AMOUNT" | "INTENSITY")
              }
              className="rounded-md bg-[#161e2a] border border-[#243244] px-2.5 py-1.5 text-xs text-slate-200 cursor-pointer"
            >
              <option value="SCORE">시그널 점수순</option>
              <option value="AMOUNT">합산 순매수 금액순</option>
              <option value="INTENSITY">시총대비 강도순</option>
            </select>
          </div>
        </div>
      </div>

      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] overflow-hidden">
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="smart-money-table-heading"
          className="table-region max-h-[620px]"
        >
          <table className="text-xs text-left">
            <thead className="bg-[#151d28] text-slate-400 border-b border-[#223042]">
              <tr>
                <th scope="col" className="py-2.5 pl-4 pr-2 font-medium">
                  종목 · 주도테마/재료
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium">
                  수급 시그널 배지
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  현재가 · 등락률
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  외인 · 기관 순매수
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  합산 · 시총강도
                </th>
                <th
                  scope="col"
                  className="py-2.5 px-2 font-medium text-right hidden lg:table-cell"
                >
                  4구간 · RVOL
                </th>
                <th
                  scope="col"
                  className="py-2.5 px-2 font-medium text-center hidden md:table-cell"
                >
                  10일 수급
                </th>
                <th
                  scope="col"
                  className="py-2.5 pl-2 pr-4 font-medium text-right hidden sm:table-cell"
                >
                  회차 변화
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a2432]">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center text-slate-500">
                    선택한 수급 배지/테마 조건에 해당하는 종목이 없습니다.
                  </td>
                </tr>
              ) : (
                filtered.map((item) => (
                  <tr
                    key={item.code}
                    onClick={() => onSelectStock(item.code)}
                    className="hover:bg-[#182230] transition-colors cursor-pointer"
                  >
                    <td className="py-3 pl-4 pr-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-slate-100">{item.name}</span>
                        <span className="text-[10px] px-1 rounded bg-slate-800 text-slate-400 tnum">
                          {item.code} · {item.market}
                        </span>
                        {item.market_cap_100m > 0 && (
                          <span className="tnum text-[10px] text-slate-500">
                            시총 {formatEok(item.market_cap_100m)}
                          </span>
                        )}
                      </div>
                      <div className="mt-1">
                        <ThemeHierarchyBadge
                          item={item}
                          fallbackSector={item.sector_name}
                        />
                      </div>
                    </td>
                    <td className="py-3 px-2">
                      <div className="flex flex-wrap gap-1">
                        {item.badges.map((b) => (
                          <span
                            key={b}
                            title={SMART_MONEY_BADGE_META[b].desc}
                            className={`text-[11px] px-2 py-0.5 rounded font-semibold whitespace-nowrap ${SMART_MONEY_BADGE_META[b].className}`}
                          >
                            {SMART_MONEY_BADGE_META[b].label}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap tnum">
                      <div className="font-semibold text-slate-100">
                        {formatPrice(item.price)}원
                      </div>
                      <span
                        className={`inline-block mt-0.5 px-1.5 py-0.2 rounded text-[11px] font-semibold ${krxBgBadgeClass(
                          item.change_pct
                        )}`}
                      >
                        {formatPct(item.change_pct)}
                      </span>
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap tnum">
                      <div className="text-[11px]">
                        <span className="text-slate-400 mr-1">외</span>
                        <strong className={krxColorClass(item.foreign_net_buy_100m)}>
                          {formatSignedEok(item.foreign_net_buy_100m)}
                        </strong>
                        {item.foreign_streak_days > 0 && (
                          <span className="text-slate-500 ml-1">
                            ({item.foreign_streak_days}일)
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] mt-0.5">
                        <span className="text-slate-400 mr-1">기</span>
                        <strong className={krxColorClass(item.inst_net_buy_100m)}>
                          {formatSignedEok(item.inst_net_buy_100m)}
                        </strong>
                        {item.inst_streak_days > 0 && (
                          <span className="text-slate-500 ml-1">
                            ({item.inst_streak_days}일)
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap tnum">
                      <div className={`font-bold ${krxColorClass(item.combined_net_buy_100m)}`}>
                        {formatSignedEok(item.combined_net_buy_100m)}
                      </div>
                      <div className="text-[11px] text-amber-300 font-medium">
                        시총비 {item.intensity_pct_of_mcap.toFixed(2)}%
                      </div>
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap hidden lg:table-cell">
                      <div className="inline-flex items-center gap-2">
                        <IntradayValueSparkbar
                          valueDeltas={item.value_deltas}
                          accelRatio={item.value_accel_ratio}
                        />
                        <RvolGaugeBar
                          rvol={item.rvol_20d}
                          projectedRvol={item.rvol_projected}
                        />
                      </div>
                    </td>
                    <td className="py-3 px-2 text-center hidden md:table-cell">
                      <MiniFlowBars points={item.history_20d} />
                    </td>
                    <td className="py-3 pl-2 pr-4 text-right hidden sm:table-cell whitespace-nowrap">
                      <DeltaBadge delta={item.delta} />
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
