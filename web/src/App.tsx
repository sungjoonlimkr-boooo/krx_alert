import { useCallback, useEffect, useState } from "react";
import {
  BarChart2,
  Building2,
  Crosshair,
  Layers,
  Newspaper,
  RefreshCw,
} from "lucide-react";
import type {
  MarketSnapshot,
  SlotCode,
  SnapshotManifest,
} from "./types/snapshot";
import {
  fetchLatestSnapshot,
  fetchManifest,
  fetchSlotSnapshot,
} from "./lib/dataClient";
import { MarketPulseHeader } from "./components/MarketPulseHeader";
import { ThemeMoneyFlowMap } from "./components/ThemeMoneyFlowMap";
import { ConfluenceRadar } from "./components/ConfluenceRadar";
import { TabMoneyFlow } from "./components/TabMoneyFlow";
import { TabSmartMoney } from "./components/TabSmartMoney";
import { TabPatterns } from "./components/TabPatterns";
import { TabNarrative } from "./components/TabNarrative";
import { TabVcpMonitor } from "./components/TabVcpMonitor";
import { StockDetailDrawer } from "./components/StockDetailDrawer";

type ActiveTabId =
  | "money_flow"
  | "smart_money"
  | "patterns"
  | "narrative"
  | "vcp_monitor";

export function App() {
  const [manifest, setManifest] = useState<SnapshotManifest | null>(null);
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null);
  const [selectedDate, setSelectedDate] = useState<string>("");
  const [selectedSlot, setSelectedSlot] = useState<SlotCode>("1600");
  const [activeTab, setActiveTab] = useState<ActiveTabId>(() =>
    window.location.hash === "#vcp" ? "vcp_monitor" : "money_flow"
  );
  const [selectedStockCode, setSelectedStockCode] = useState<string | null>(null);
  const [activeThemeFilter, setActiveThemeFilter] = useState<string | null>(null);

  const [loading, setLoading] = useState<boolean>(true);
  const [switchingSlot, setSwitchingSlot] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      setLoading(true);
      setErrorMsg(null);
      try {
        const [mf, latest] = await Promise.all([
          fetchManifest(),
          fetchLatestSnapshot(),
        ]);
        if (cancelled) return;
        setManifest(mf);
        setSnapshot(latest);
        setSelectedDate(latest.meta.date);
        setSelectedSlot(latest.meta.slot);
      } catch (err) {
        if (!cancelled) {
          setErrorMsg(
            err instanceof Error ? err.message : "스냅샷 데이터를 불러오지 못했습니다."
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSelectDateAndSlot = useCallback(
    async (date: string, slot: SlotCode) => {
      setErrorMsg(null);
      if (snapshot && date === snapshot.meta.date && slot === snapshot.meta.slot) {
        return;
      }
      setSwitchingSlot(true);
      try {
        const nextSnap = await fetchSlotSnapshot(date, slot);
        setSnapshot(nextSnap);
        if (date !== selectedDate) {
          setActiveThemeFilter(null);
        }
        setSelectedDate(nextSnap.meta.date);
        setSelectedSlot(nextSnap.meta.slot);
      } catch (err) {
        setErrorMsg(
          err instanceof Error ? err.message : "선택한 회차 스냅샷 로드에 실패했습니다."
        );
      } finally {
        setSwitchingSlot(false);
      }
    },
    [snapshot, selectedDate]
  );

  const handleOpenStock = useCallback((code: string) => {
    setSelectedStockCode(code);
  }, []);

  const handleCloseDrawer = useCallback(() => {
    setSelectedStockCode(null);
  }, []);

  if (loading) {
    return (
      <div className="min-h-screen bg-[#0b0f14] flex flex-col items-center justify-center gap-3 text-slate-300">
        <RefreshCw className="w-6 h-6 text-emerald-400 animate-spin" />
        <p className="text-sm font-medium">KRX 스냅샷 데이터를 불러오는 중...</p>
      </div>
    );
  }

  if (!snapshot) {
    return (
      <div className="min-h-screen bg-[#0b0f14] flex flex-col items-center justify-center p-6 text-center gap-3">
        <p className="text-sm text-rose-300 font-semibold">
          {errorMsg ?? "표시할 스냅샷이 없습니다."}
        </p>
        <p className="text-xs text-slate-400">
          <code>pipeline/.venv/bin/python -m src.builder --slot 1600</code> 실행 후 새로고침하세요.
        </p>
      </div>
    );
  }

  const totalPatternCount =
    snapshot.patterns.vcp_candidates.length +
    snapshot.patterns.breakout_candidates.length +
    snapshot.patterns.base_candidates.length;

  const tabs: {
    id: ActiveTabId;
    label: string;
    badgeCount: number;
    icon: typeof BarChart2;
  }[] = [
    {
      id: "money_flow",
      label: "자금 유입 · 주도 섹터",
      badgeCount: snapshot.theme_flows?.length || snapshot.money_flow.leading_sectors.length,
      icon: BarChart2,
    },
    {
      id: "smart_money",
      label: "기관 · 외국인 스마트머니",
      badgeCount: snapshot.smart_money.items.length,
      icon: Building2,
    },
    {
      id: "patterns",
      label: "기술적 패턴 스캐너",
      badgeCount: totalPatternCount,
      icon: Crosshair,
    },
    {
      id: "narrative",
      label: "내러티브 · 호재 공시",
      badgeCount: snapshot.narrative.disclosures.filter((d) => d.tags.length > 0).length,
      icon: Newspaper,
    },
    {
      id: "vcp_monitor",
      label: "수급주 VCP 트래커",
      badgeCount:
        snapshot.vcp_monitor?.items.length ??
        Object.values(snapshot.stock_details).filter((d) => d.security_type === "STOCK").length,
      icon: Layers,
    },
  ];

  const activeStockDetail = selectedStockCode
    ? snapshot.stock_details[selectedStockCode] ?? null
    : null;

  return (
    <div className="min-h-screen bg-[#0b0f14] text-slate-100 flex flex-col">
      <MarketPulseHeader
        snapshot={snapshot}
        manifest={manifest}
        selectedDate={selectedDate}
        selectedSlot={selectedSlot}
        isSwitchingSlot={switchingSlot}
        onSelectDateAndSlot={handleSelectDateAndSlot}
        onOpenStock={handleOpenStock}
      />

      <main className="flex-1 max-w-[1480px] w-full mx-auto px-3 sm:px-5 py-4 space-y-4">
        {errorMsg && (
          <div className="rounded-lg bg-rose-500/15 border border-rose-500/35 px-3.5 py-2 text-xs text-rose-200">
            {errorMsg}
          </div>
        )}

        {/* 3-1. Top Collapsible Theme Money Flow Map (Treemap + Delta Bar Chart + Click-to-Filter) */}
        <ThemeMoneyFlowMap
          themeFlows={snapshot.theme_flows}
          fallbackSectors={snapshot.money_flow.leading_sectors}
          activeThemeFilter={activeThemeFilter}
          onSelectThemeFilter={setActiveThemeFilter}
          hasPriorSlot={snapshot.meta.previous_slot !== null}
        />

        {/* Top Summary: Confluence Signal Radar */}
        <ConfluenceRadar
          items={snapshot.confluence_radar}
          isMarketClose={snapshot.meta.is_market_close}
          activeThemeFilter={activeThemeFilter}
          stockDetails={snapshot.stock_details}
          onSelectStock={handleOpenStock}
        />

        {/* Single-Row Accessible Tab Bar */}
        <div className="border-b border-[#1f2a38] bg-[#0e141d] rounded-t-xl px-2">
          <div
            role="tablist"
            aria-label="트레이딩 시그널 분석 탭"
            className="terminal-tablist gap-1"
          >
            {tabs.map((tab) => {
              const Icon = tab.icon;
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  id={`tab-${tab.id}`}
                  role="tab"
                  type="button"
                  aria-selected={selected}
                  onClick={(e) => {
                    setActiveTab(tab.id);
                    history.replaceState(
                      null,
                      "",
                      tab.id === "vcp_monitor" ? "#vcp" : window.location.pathname
                    );
                    e.currentTarget.scrollIntoView({
                      block: "nearest",
                      inline: "nearest",
                    });
                  }}
                  className="terminal-tab inline-flex items-center gap-2 px-4 py-3 text-xs sm:text-sm font-semibold text-slate-300 hover:text-slate-100 transition-colors cursor-pointer"
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span>{tab.label}</span>
                  <span className="tnum text-[11px] px-1.5 py-0.5 rounded bg-[#182230] text-slate-300">
                    {tab.badgeCount}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Active Tab Panel */}
        <div role="tabpanel" aria-labelledby={`tab-${activeTab}`}>
          {activeTab === "money_flow" && (
            <TabMoneyFlow
              data={snapshot.money_flow}
              activeThemeFilter={activeThemeFilter}
              stockDetails={snapshot.stock_details}
              onSelectStock={handleOpenStock}
            />
          )}
          {activeTab === "smart_money" && (
            <TabSmartMoney
              data={snapshot.smart_money}
              activeThemeFilter={activeThemeFilter}
              stockDetails={snapshot.stock_details}
              onSelectStock={handleOpenStock}
            />
          )}
          {activeTab === "patterns" && (
            <TabPatterns
              patterns={snapshot.patterns}
              activeThemeFilter={activeThemeFilter}
              stockDetails={snapshot.stock_details}
              onSelectStock={handleOpenStock}
            />
          )}
          {activeTab === "narrative" && (
            <TabNarrative
              data={snapshot.narrative}
              onSelectStock={handleOpenStock}
            />
          )}
          {activeTab === "vcp_monitor" && (
            <TabVcpMonitor
              snapshot={snapshot}
              onSelectStock={handleOpenStock}
            />
          )}
        </div>
      </main>

      <footer className="border-t border-[#19222e] py-4 px-4 text-center text-[11px] text-slate-500">
        KRX Pulse · 정적 JSON 기반 서버비 0원 Jamstack 아키텍처 · 투자 판단의 최종 책임은 투자자 본인에게 있습니다.
      </footer>

      {/* Slide-over Detail Drawer */}
      <StockDetailDrawer stock={activeStockDetail} onClose={handleCloseDrawer} />
    </div>
  );
}
