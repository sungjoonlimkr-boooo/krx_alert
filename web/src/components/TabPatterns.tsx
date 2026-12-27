import { useMemo, useState } from "react";
import { RotateCcw, SlidersHorizontal, Crosshair } from "lucide-react";
import type {
  PatternKind,
  PatternMetrics,
  PatternSection,
  PatternStockItem,
  StockDetailPayload,
} from "../types/snapshot";
import {
  formatEok,
  formatPct,
  formatPrice,
  krxBgBadgeClass,
  matchesThemeFilter,
} from "../lib/format";
import {
  IntradayValueSparkbar,
  RvolGaugeBar,
  ThemeHierarchyBadge,
} from "./MicroFlowVisuals";

interface TabPatternsProps {
  patterns: PatternSection;
  activeThemeFilter: string | null;
  stockDetails: Record<string, StockDetailPayload>;
  onSelectStock: (code: string) => void;
}

const DEFAULT_VCP = {
  maxDist52wAbs: 25,
  maxTight10d: 16,
  maxVolDryup: 85,
};

const DEFAULT_BREAKOUT = {
  minVolSurge20d: 150,
  minClosePosPct: 70,
  minTradingValEok: 50,
};

const DEFAULT_BASE = {
  minDrawdown52wAbs: 30,
  maxMaConvPct: 14,
  minAccumSpikes: 1,
};

function buildUniverseItem(
  detail: StockDetailPayload,
  kind: PatternKind,
  m: PatternMetrics
): PatternStockItem {
  let score = 60;
  let summary = "";

  if (kind === "VCP") {
    const r1 = m.contraction_r1_pct ?? 0;
    const r2 = m.contraction_r2_pct ?? 0;
    const r3 = m.contraction_r3_pct ?? 0;
    const dry = m.vol_dryup_ratio_10d_50d ?? 100;
    score = Math.min(
      98,
      Math.max(45, 85 - (m.tight_10d_range_pct ?? 15) * 1.4 - Math.max(0, dry - 60) * 0.4)
    );
    summary = `변동폭 ${r1.toFixed(1)}%→${r2.toFixed(1)}%→${r3.toFixed(1)}% · 10일폭 ${(
      m.tight_10d_range_pct ?? 0
    ).toFixed(1)}% · 거래량건조 ${dry.toFixed(0)}%`;
  } else if (kind === "BREAKOUT") {
    const winLabel = m.breakout_window_days
      ? m.breakout_window_days >= 250
        ? "52주 신고가 돌파"
        : `${m.breakout_window_days}일 고점 돌파`
      : "단기 저항 돌파 시도";
    score = Math.min(
      99,
      Math.max(
        45,
        50 +
          Math.min(25, m.vol_surge_ratio_20d / 15) +
          m.close_position_ratio * 20
      )
    );
    summary = `${winLabel} · 20일 거래량비 ${m.vol_surge_ratio_20d.toFixed(
      0
    )}% · 종가위치 ${(m.close_position_ratio * 100).toFixed(0)}%`;
  } else {
    score = Math.min(
      95,
      Math.max(
        45,
        62 + m.accum_spike_days_20d * 8 - (m.ma_convergence_pct ?? 10) * 1.2
      )
    );
    summary = `52주고점비 ${m.dist_from_52w_high_pct.toFixed(1)}% · 이평수렴 ${(
      m.ma_convergence_pct ?? 0
    ).toFixed(1)}% · 매집봉 ${m.accum_spike_days_20d}회`;
  }

  return {
    code: detail.code,
    name: detail.name,
    market: detail.market,
    pattern_type: kind,
    score: Math.round(score * 10) / 10,
    price: detail.price,
    change_pct: detail.change_pct,
    trading_value_100m: detail.trading_value_100m,
    market_cap_100m: detail.market_cap_100m,
    sector_name: detail.sector_name,
    official_sector: detail.official_sector,
    primary_theme: detail.primary_theme,
    theme_source: detail.theme_source,
    driver_tag: detail.driver_tag,
    driver_evidence: detail.driver_evidence,
    value_slots: detail.value_slots,
    value_deltas: detail.value_deltas,
    volume_deltas: detail.volume_deltas,
    value_accel_ratio: detail.value_accel_ratio,
    rvol_20d: detail.rvol_20d,
    rvol_projected: detail.rvol_projected,
    summary,
    metrics: m,
  };
}

export function TabPatterns({
  patterns,
  activeThemeFilter,
  stockDetails,
  onSelectStock,
}: TabPatternsProps) {
  const [activeKind, setActiveKind] = useState<PatternKind>("BREAKOUT");
  const [scanWholeUniverse, setScanWholeUniverse] = useState<boolean>(false);

  const [vcpCfg, setVcpCfg] = useState(DEFAULT_VCP);
  const [boCfg, setBoCfg] = useState(DEFAULT_BREAKOUT);
  const [baseCfg, setBaseCfg] = useState(DEFAULT_BASE);

  const displayedItems = useMemo(() => {
    const basePool: PatternStockItem[] = [];

    if (!scanWholeUniverse) {
      const src =
        activeKind === "VCP"
          ? patterns.vcp_candidates
          : activeKind === "BREAKOUT"
            ? patterns.breakout_candidates
            : patterns.base_candidates;
      basePool.push(...src);
    } else {
      for (const detail of Object.values(stockDetails)) {
        const m = detail.pattern_metrics;
        if (!m || detail.security_type !== "STOCK") continue;

        if (activeKind === "VCP") {
          const trendOk =
            m.ma50 !== null &&
            m.ma150 !== null &&
            detail.price >= m.ma50 * 0.98 &&
            m.ma50 >= m.ma150 * 0.98;
          const contractOk =
            (m.contraction_r1_pct ?? 99) > (m.contraction_r3_pct ?? 99);
          if (trendOk && contractOk) {
            basePool.push(buildUniverseItem(detail, "VCP", m));
          }
        } else if (activeKind === "BREAKOUT") {
          if (detail.change_pct > 0 && (m.distance_to_pivot_pct ?? -99) >= -1.5) {
            basePool.push(buildUniverseItem(detail, "BREAKOUT", m));
          }
        } else {
          if (m.dist_from_52w_high_pct <= -15) {
            basePool.push(buildUniverseItem(detail, "BASE", m));
          }
        }
      }
    }

    return basePool
      .filter((item) => {
        if (!matchesThemeFilter(item, activeThemeFilter, stockDetails)) return false;
        const m = item.metrics;
        if (activeKind === "VCP") {
          if (m.dist_from_52w_high_pct < -vcpCfg.maxDist52wAbs) return false;
          if ((m.tight_10d_range_pct ?? 99) > vcpCfg.maxTight10d) return false;
          if ((m.vol_dryup_ratio_10d_50d ?? 100) > vcpCfg.maxVolDryup) return false;
          return true;
        }
        if (activeKind === "BREAKOUT") {
          if (m.vol_surge_ratio_20d < boCfg.minVolSurge20d) return false;
          if (m.close_position_ratio * 100 < boCfg.minClosePosPct) return false;
          if (item.trading_value_100m < boCfg.minTradingValEok) return false;
          return true;
        }
        if (m.dist_from_52w_high_pct > -baseCfg.minDrawdown52wAbs) return false;
        if ((m.ma_convergence_pct ?? 99) > baseCfg.maxMaConvPct) return false;
        if (m.accum_spike_days_20d < baseCfg.minAccumSpikes) return false;
        return true;
      })
      .sort((a, b) => b.score - a.score);
  }, [
    activeKind,
    scanWholeUniverse,
    activeThemeFilter,
    patterns,
    stockDetails,
    vcpCfg,
    boCfg,
    baseCfg,
  ]);

  const resetSliders = () => {
    setVcpCfg(DEFAULT_VCP);
    setBoCfg(DEFAULT_BREAKOUT);
    setBaseCfg(DEFAULT_BASE);
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                {
                  kind: "BREAKOUT" as const,
                  title: "돌파 (Breakout)",
                  count: patterns.breakout_candidates.length,
                },
                {
                  kind: "VCP" as const,
                  title: "변동성 수축 (VCP)",
                  count: patterns.vcp_candidates.length,
                },
                {
                  kind: "BASE" as const,
                  title: "바닥 형성 (Stage 1 Base)",
                  count: patterns.base_candidates.length,
                },
              ] as const
            ).map((tab) => {
              const active = activeKind === tab.kind;
              return (
                <button
                  key={tab.kind}
                  type="button"
                  onClick={() => setActiveKind(tab.kind)}
                  className={`px-3.5 py-2 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                    active
                      ? "bg-emerald-500 text-slate-950"
                      : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
                  }`}
                >
                  {tab.title}{" "}
                  <span className="tnum opacity-80 ml-1">({tab.count})</span>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={scanWholeUniverse}
                onChange={(e) => setScanWholeUniverse(e.target.checked)}
                className="w-4 h-4 rounded"
              />
              <span>180종목 전체 원시지표 실시간 탐색</span>
            </label>

            <button
              type="button"
              onClick={resetSliders}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-[#161e2a] hover:bg-[#1e2939] border border-[#263548] text-xs text-slate-300 cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              슬라이더 초기화
            </button>
          </div>
        </div>

        {patterns.scan_mode === "INTRADAY_BREAKOUT" && activeKind !== "BREAKOUT" && !scanWholeUniverse && (
          <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs text-amber-200 flex items-center justify-between gap-2 flex-wrap">
            <span>
              장중 회차(10:00~14:00)는 <strong>돌파(Breakout) 1차 스캔</strong>만 기본 수행되며, VCP·바닥 정밀 스캔은 16:00 장마감 일봉에서 확정됩니다.
            </span>
            <button
              type="button"
              onClick={() => setScanWholeUniverse(true)}
              className="px-2.5 py-1 rounded bg-amber-500 text-slate-950 font-semibold cursor-pointer"
            >
              장중 원시지표로 즉시 탐색하기
            </button>
          </div>
        )}

        <div className="rounded-lg bg-[#151d28] border border-[#223042] p-3.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300 mb-3">
            <SlidersHorizontal className="w-3.5 h-3.5 text-emerald-400" />
            <span>정량 기준 실시간 슬라이더 재조정</span>
          </div>

          {activeKind === "VCP" && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>52주 고점 대비 최대 이격</span>
                  <strong className="tnum text-emerald-300">-{vcpCfg.maxDist52wAbs}% 이내</strong>
                </div>
                <input
                  type="range"
                  min={5}
                  max={40}
                  step={1}
                  value={vcpCfg.maxDist52wAbs}
                  onChange={(e) =>
                    setVcpCfg((p) => ({ ...p, maxDist52wAbs: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>최근 10일 고저 변동폭 상한</span>
                  <strong className="tnum text-emerald-300">{vcpCfg.maxTight10d}% 이하</strong>
                </div>
                <input
                  type="range"
                  min={5}
                  max={28}
                  step={1}
                  value={vcpCfg.maxTight10d}
                  onChange={(e) =>
                    setVcpCfg((p) => ({ ...p, maxTight10d: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>거래량 건조 (50일 평균 대비)</span>
                  <strong className="tnum text-emerald-300">{vcpCfg.maxVolDryup}% 이하</strong>
                </div>
                <input
                  type="range"
                  min={40}
                  max={120}
                  step={5}
                  value={vcpCfg.maxVolDryup}
                  onChange={(e) =>
                    setVcpCfg((p) => ({ ...p, maxVolDryup: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
            </div>
          )}

          {activeKind === "BREAKOUT" && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>20일 평균 대비 거래량 급증</span>
                  <strong className="tnum text-emerald-300">{boCfg.minVolSurge20d}% 이상</strong>
                </div>
                <input
                  type="range"
                  min={100}
                  max={500}
                  step={10}
                  value={boCfg.minVolSurge20d}
                  onChange={(e) =>
                    setBoCfg((p) => ({ ...p, minVolSurge20d: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>윗꼬리 필터 (당일 종가 위치)</span>
                  <strong className="tnum text-emerald-300">
                    상위 {100 - boCfg.minClosePosPct}% ({boCfg.minClosePosPct}%+)
                  </strong>
                </div>
                <input
                  type="range"
                  min={40}
                  max={95}
                  step={5}
                  value={boCfg.minClosePosPct}
                  onChange={(e) =>
                    setBoCfg((p) => ({ ...p, minClosePosPct: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>최소 거래대금 기준</span>
                  <strong className="tnum text-emerald-300">{boCfg.minTradingValEok}억원 이상</strong>
                </div>
                <input
                  type="range"
                  min={10}
                  max={1000}
                  step={10}
                  value={boCfg.minTradingValEok}
                  onChange={(e) =>
                    setBoCfg((p) => ({ ...p, minTradingValEok: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
            </div>
          )}

          {activeKind === "BASE" && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>52주 고점 대비 최소 조정폭</span>
                  <strong className="tnum text-emerald-300">-{baseCfg.minDrawdown52wAbs}% 이하</strong>
                </div>
                <input
                  type="range"
                  min={15}
                  max={60}
                  step={5}
                  value={baseCfg.minDrawdown52wAbs}
                  onChange={(e) =>
                    setBaseCfg((p) => ({ ...p, minDrawdown52wAbs: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>중장기 이평(20/60/120) 수렴폭</span>
                  <strong className="tnum text-emerald-300">{baseCfg.maxMaConvPct}% 이하</strong>
                </div>
                <input
                  type="range"
                  min={3}
                  max={25}
                  step={1}
                  value={baseCfg.maxMaConvPct}
                  onChange={(e) =>
                    setBaseCfg((p) => ({ ...p, maxMaConvPct: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="space-y-1.5 block">
                <div className="flex justify-between text-slate-300">
                  <span>최근 20일 매집봉(거래량 200%+ 양봉)</span>
                  <strong className="tnum text-emerald-300">{baseCfg.minAccumSpikes}회 이상</strong>
                </div>
                <input
                  type="range"
                  min={0}
                  max={5}
                  step={1}
                  value={baseCfg.minAccumSpikes}
                  onChange={(e) =>
                    setBaseCfg((p) => ({ ...p, minAccumSpikes: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
            </div>
          )}
        </div>
      </div>

      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] overflow-hidden">
        <div className="px-4 py-3 border-b border-[#1f2a38] flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Crosshair className="w-4 h-4 text-emerald-400" />
            <h3 id="pattern-results-heading" className="text-sm font-bold text-slate-100">
              패턴 스캔 결과 ({displayedItems.length}종목)
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            행 클릭 시 캔들차트 · 4구간 거래대금 콤보 · 20일 거래대금 히스토그램 표시
          </span>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby="pattern-results-heading"
          className="table-region max-h-[560px]"
        >
          <table className="text-xs text-left">
            <thead className="bg-[#151d28] text-slate-400 border-b border-[#223042]">
              <tr>
                <th scope="col" className="py-2.5 pl-4 pr-2 font-medium">
                  종목 · 주도테마/재료
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  패턴 점수
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  현재가 · 등락률
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  피벗 저항선
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  거래대금 · 4구간
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium text-right">
                  RVOL(20일)
                </th>
                <th
                  scope="col"
                  className="py-2.5 pl-2 pr-4 font-medium hidden lg:table-cell"
                >
                  세부 정량 지표 요약
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a2432]">
              {displayedItems.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-slate-400">
                    현재 슬라이더/테마 조건을 충족하는 종목이 없습니다.
                  </td>
                </tr>
              ) : (
                displayedItems.map((item) => (
                  <tr
                    key={`${item.pattern_type}-${item.code}`}
                    onClick={() => onSelectStock(item.code)}
                    className="hover:bg-[#182230] transition-colors cursor-pointer"
                  >
                    <td className="py-3 pl-4 pr-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-slate-100">{item.name}</span>
                        <span className="text-[10px] px-1 rounded bg-slate-800 text-slate-400 tnum">
                          {item.code} · {item.market}
                        </span>
                      </div>
                      <div className="mt-1">
                        <ThemeHierarchyBadge
                          item={item}
                          fallbackSector={item.sector_name}
                        />
                      </div>
                    </td>
                    <td className="py-3 px-2 text-right tnum">
                      <span className="inline-block px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 font-bold">
                        {item.score.toFixed(1)}
                      </span>
                    </td>
                    <td className="py-3 px-2 text-right tnum whitespace-nowrap">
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
                    <td className="py-3 px-2 text-right tnum whitespace-nowrap">
                      <div className="text-amber-300 font-semibold">
                        {item.metrics.pivot_price
                          ? `${formatPrice(item.metrics.pivot_price)}원`
                          : "-"}
                      </div>
                      {item.metrics.distance_to_pivot_pct !== null && (
                        <div className="text-[11px] text-slate-400">
                          피벗비 {formatPct(item.metrics.distance_to_pivot_pct, 1)}
                        </div>
                      )}
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap">
                      <div className="tnum font-semibold text-slate-200">
                        {formatEok(item.trading_value_100m)}
                      </div>
                      <div className="mt-1 flex justify-end">
                        <IntradayValueSparkbar
                          valueDeltas={item.value_deltas}
                          accelRatio={item.value_accel_ratio}
                        />
                      </div>
                    </td>
                    <td className="py-3 px-2 text-right whitespace-nowrap">
                      <RvolGaugeBar
                        rvol={item.rvol_20d}
                        projectedRvol={item.rvol_projected}
                      />
                    </td>
                    <td className="py-3 pl-2 pr-4 text-slate-300 hidden lg:table-cell max-w-md">
                      {item.summary}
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
