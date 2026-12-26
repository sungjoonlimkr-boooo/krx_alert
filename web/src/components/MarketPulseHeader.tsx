import { useState } from "react";
import {
  Activity,
  AlertTriangle,
  Calendar,
  Clock,
  DollarSign,
  Search,
} from "lucide-react";
import type {
  IndexPulse,
  MarketSnapshot,
  SlotCode,
  SnapshotManifest,
  StockDetailPayload,
} from "../types/snapshot";
import {
  formatPct,
  formatPrice,
  formatSignedEok,
  krxColorClass,
} from "../lib/format";

const ALL_SLOTS: { code: SlotCode; label: string }[] = [
  { code: "1000", label: "10:00" },
  { code: "1200", label: "12:00" },
  { code: "1400", label: "14:00" },
  { code: "1600", label: "16:00" },
];

interface MarketPulseHeaderProps {
  snapshot: MarketSnapshot;
  manifest: SnapshotManifest | null;
  selectedDate: string;
  selectedSlot: SlotCode;
  isSwitchingSlot: boolean;
  onSelectDateAndSlot: (date: string, slot: SlotCode) => void;
  onOpenStock: (code: string) => void;
}

function IndexCard({ pulse }: { pulse: IndexPulse }) {
  const b = pulse.breadth;
  const adv = b.upper_limit + b.rising;
  const dec = b.falling + b.lower_limit;
  const total = Math.max(1, adv + b.steady + dec);
  const advPct = (adv / total) * 100;
  const steadyPct = (b.steady / total) * 100;
  const decPct = Math.max(0, 100 - advPct - steadyPct);

  const flow = pulse.investor_flow;

  return (
    <div className="rounded-lg bg-[#111720] border border-[#1f2a38] p-3.5 flex flex-col justify-between gap-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold tracking-wider text-slate-300 uppercase">
            {pulse.code}
          </span>
          <span className="text-[11px] text-slate-400">{pulse.name}</span>
        </div>
        <div className="flex items-baseline gap-2">
          <span className={`tnum text-lg font-bold ${krxColorClass(pulse.change)}`}>
            {formatPrice(pulse.price)}
          </span>
          <span className={`tnum text-xs font-semibold ${krxColorClass(pulse.change_pct)}`}>
            {pulse.change > 0 ? "▲" : pulse.change < 0 ? "▼" : ""}{" "}
            {Math.abs(pulse.change).toFixed(2)} ({formatPct(pulse.change_pct)})
          </span>
        </div>
      </div>

      {/* Market Breadth Ratio Bar */}
      <div className="space-y-1">
        <div className="flex items-center justify-between text-[11px] text-slate-400 tnum">
          <span className="text-[#ff7a85]">
            상승 {adv.toLocaleString()}
            {b.upper_limit > 0 ? ` (상한 ${b.upper_limit})` : ""}
          </span>
          <span>보합 {b.steady.toLocaleString()}</span>
          <span className="text-[#60a5fa]">
            하락 {dec.toLocaleString()}
            {b.lower_limit > 0 ? ` (하한 ${b.lower_limit})` : ""}
          </span>
        </div>
        <div
          className="h-1.5 w-full rounded-full overflow-hidden flex bg-slate-800"
          role="img"
          aria-label={`${pulse.code} 상승 ${adv}종목, 보합 ${b.steady}종목, 하락 ${dec}종목`}
        >
          <div
            style={{ width: `${advPct}%` }}
            className="bg-[#f04452] transition-all duration-300"
          />
          <div
            style={{ width: `${steadyPct}%` }}
            className="bg-slate-500 transition-all duration-300"
          />
          <div
            style={{ width: `${decPct}%` }}
            className="bg-[#3b82f6] transition-all duration-300"
          />
        </div>
      </div>

      {/* Investor Net Buy Row */}
      <div className="pt-1.5 border-t border-[#1c2634] flex items-center justify-between text-[11px] gap-1 flex-wrap">
        <span className="text-slate-400">
          수급{flow.is_provisional ? "(잠정)" : "(확정)"}
        </span>
        <div className="flex items-center gap-2.5 tnum">
          <span>
            <span className="text-slate-400 mr-1">외인</span>
            <strong className={krxColorClass(flow.foreign_100m)}>
              {formatSignedEok(flow.foreign_100m)}
            </strong>
          </span>
          <span>
            <span className="text-slate-400 mr-1">기관</span>
            <strong className={krxColorClass(flow.institution_100m)}>
              {formatSignedEok(flow.institution_100m)}
            </strong>
          </span>
          <span>
            <span className="text-slate-400 mr-1">개인</span>
            <strong className={krxColorClass(flow.individual_100m)}>
              {formatSignedEok(flow.individual_100m)}
            </strong>
          </span>
        </div>
      </div>
    </div>
  );
}

export function MarketPulseHeader({
  snapshot,
  manifest,
  selectedDate,
  selectedSlot,
  isSwitchingSlot,
  onSelectDateAndSlot,
  onOpenStock,
}: MarketPulseHeaderProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [showWarnings, setShowWarnings] = useState(false);

  const availableDates = manifest?.dates ?? [
    {
      date: snapshot.meta.date,
      slots: [
        {
          slot: snapshot.meta.slot,
          label: snapshot.meta.slot_label,
          is_market_close: snapshot.meta.is_market_close,
          generated_at: snapshot.meta.generated_at,
          path: `${snapshot.meta.date}/${snapshot.meta.slot}.json`,
        },
      ],
    },
  ];

  const currentDateEntry = availableDates.find((d) => d.date === selectedDate);
  const availableSlotsForDate = new Set<SlotCode>(
    currentDateEntry?.slots.map((s) => s.slot) ?? [snapshot.meta.slot]
  );

  const allDetails: StockDetailPayload[] = Object.values(snapshot.stock_details);
  const trimmedQ = searchQuery.trim().toLowerCase();
  const searchMatches =
    trimmedQ.length >= 1
      ? allDetails
          .filter(
            (item) =>
              item.name.toLowerCase().includes(trimmedQ) ||
              item.code.toLowerCase().includes(trimmedQ)
          )
          .slice(0, 8)
      : [];

  const fx = snapshot.market_pulse.usd_krw;
  const warnings = snapshot.meta.warnings;

  return (
    <header className="border-b border-[#1f2a38] bg-[#0d1219]">
      <div className="max-w-[1480px] mx-auto px-3 sm:px-5 py-3 space-y-3">
        {/* Top Control Row: Brand + Timeline Date/Slot Switcher + Quick Stock Search */}
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-emerald-500/15 border border-emerald-500/35 flex items-center justify-center">
                <Activity className="w-4 h-4 text-emerald-400" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <h1 className="text-base sm:text-lg font-bold tracking-tight text-slate-100">
                    KRX PULSE
                  </h1>
                  <span
                    className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
                      snapshot.meta.market_status === "OPEN"
                        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/35"
                        : "bg-slate-800 text-slate-300 border-slate-700"
                    }`}
                  >
                    {snapshot.meta.market_status === "OPEN" ? "장중 LIVE" : "장마감 CLOSE"}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400 tnum">
                  스냅샷 생성 {snapshot.meta.generated_at.replace("T", " ").slice(0, 16)} KST ·
                  유니버스 {snapshot.meta.universe_size}종목
                </p>
              </div>
            </div>

            {warnings.length > 0 && (
              <button
                type="button"
                id="btn-toggle-warnings"
                onClick={() => setShowWarnings((prev) => !prev)}
                className="inline-flex items-center gap-1.5 text-[11px] px-2.5 py-1 rounded-md bg-amber-500/12 text-amber-300 border border-amber-500/30 hover:bg-amber-500/20 transition-colors cursor-pointer"
              >
                <AlertTriangle className="w-3.5 h-3.5" />
                <span>수집 폴백 알림 {warnings.length}건</span>
              </button>
            )}
          </div>

          {/* Date Picker + [10:00] [12:00] [14:00] [16:00] Slot Buttons + Search */}
          <div className="flex flex-wrap items-center gap-2">
            <label
              htmlFor="snapshot-date-select"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#111720] border border-[#243244] px-2.5 py-1.5 text-xs text-slate-200"
            >
              <Calendar className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
              <select
                id="snapshot-date-select"
                value={selectedDate}
                onChange={(e) => {
                  const nextDate = e.target.value;
                  const entry = availableDates.find((d) => d.date === nextDate);
                  const fallbackSlot =
                    entry?.slots[entry.slots.length - 1]?.slot ?? "1600";
                  const targetSlot = entry?.slots.some((s) => s.slot === selectedSlot)
                    ? selectedSlot
                    : fallbackSlot;
                  onSelectDateAndSlot(nextDate, targetSlot);
                }}
                className="bg-transparent text-xs font-medium tnum text-slate-100 focus:outline-none cursor-pointer"
              >
                {availableDates.map((d) => (
                  <option key={d.date} value={d.date} className="bg-[#111720]">
                    {d.date}
                  </option>
                ))}
              </select>
            </label>

            <div
              role="group"
              aria-label="타임라인 회차 선택"
              className="inline-flex items-center rounded-md bg-[#111720] border border-[#243244] p-0.5"
            >
              <Clock className="w-3.5 h-3.5 text-slate-400 mx-1.5 hidden sm:block" />
              {ALL_SLOTS.map((slotItem) => {
                const isAvailable = availableSlotsForDate.has(slotItem.code);
                const isActive = selectedSlot === slotItem.code;
                return (
                  <button
                    key={slotItem.code}
                    id={`slot-btn-${slotItem.code}`}
                    type="button"
                    disabled={!isAvailable || isSwitchingSlot}
                    onClick={() => onSelectDateAndSlot(selectedDate, slotItem.code)}
                    title={
                      isAvailable
                        ? `${selectedDate} ${slotItem.label} 스냅샷 보기`
                        : `${slotItem.label} 스냅샷 미생성`
                    }
                    className={`tnum px-2.5 py-1 text-xs rounded font-medium transition-colors ${
                      isActive
                        ? "bg-emerald-500 text-slate-950 font-bold"
                        : isAvailable
                          ? "text-slate-300 hover:bg-[#1c2635] cursor-pointer"
                          : "text-slate-600 cursor-not-allowed"
                    }`}
                  >
                    {slotItem.label}
                  </button>
                );
              })}
            </div>

            {/* Instant Stock Search jumping to Slide-over Detail Drawer */}
            <div className="relative flex-1 sm:flex-initial min-w-[180px]">
              <div className="flex items-center gap-1.5 rounded-md bg-[#111720] border border-[#243244] px-2.5 py-1.5 focus-within:border-emerald-500/60">
                <Search className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                <input
                  id="stock-quick-search"
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="종목명 · 코드 검색"
                  aria-label="종목명 또는 종목코드 검색"
                  className="bg-transparent text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none w-full"
                />
              </div>

              {searchMatches.length > 0 && (
                <ul
                  role="listbox"
                  aria-label="검색 결과"
                  className="absolute right-0 left-0 mt-1 z-30 rounded-lg bg-[#141c27] border border-[#2b3a4d] shadow-xl divide-y divide-[#1f2a38] max-h-64 overflow-y-auto"
                >
                  {searchMatches.map((m) => (
                    <li key={m.code}>
                      <button
                        type="button"
                        onClick={() => {
                          onOpenStock(m.code);
                          setSearchQuery("");
                        }}
                        className="w-full px-3 py-2 text-left text-xs hover:bg-[#1c2635] flex items-center justify-between gap-2 cursor-pointer"
                      >
                        <div>
                          <span className="font-semibold text-slate-100">{m.name}</span>
                          <span className="tnum text-[11px] text-slate-400 ml-1.5">
                            {m.code} · {m.market}
                          </span>
                        </div>
                        <span className={`tnum font-semibold ${krxColorClass(m.change_pct)}`}>
                          {formatPct(m.change_pct)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>

        {/* Graceful Degradation Warning Banner */}
        {showWarnings && warnings.length > 0 && (
          <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs text-amber-200 space-y-1">
            {warnings.map((w, idx) => (
              <div key={`${w.section}-${idx}`} className="flex items-center gap-2">
                <span className="font-mono-num text-[11px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300">
                  {w.section}
                </span>
                <span>{w.message}</span>
                {w.fallback_used && (
                  <span className="text-[11px] text-emerald-300">(대체 소스 자동 적용됨)</span>
                )}
              </div>
            ))}
          </div>
        )}

        {/* Market Pulse Strip: KOSPI + KOSDAQ + USD/KRW & Slot Summary */}
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-12 gap-2.5">
          <div className="xl:col-span-5">
            <IndexCard pulse={snapshot.market_pulse.kospi} />
          </div>
          <div className="xl:col-span-5">
            <IndexCard pulse={snapshot.market_pulse.kosdaq} />
          </div>
          <div className="md:col-span-2 xl:col-span-2 rounded-lg bg-[#111720] border border-[#1f2a38] p-3.5 flex flex-col justify-between gap-2">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1 text-xs font-semibold text-slate-300">
                <DollarSign className="w-3.5 h-3.5 text-amber-400" />
                USD/KRW
              </span>
              <span className="text-[11px] text-slate-400">원/달러 환율</span>
            </div>
            {fx ? (
              <div>
                <div className={`tnum text-lg font-bold ${krxColorClass(fx.change)}`}>
                  {formatPrice(fx.rate)}
                  <span className="text-xs font-normal text-slate-400 ml-1">원</span>
                </div>
                <div className={`tnum text-xs font-medium ${krxColorClass(fx.change_pct)}`}>
                  {fx.change > 0 ? "+" : ""}
                  {fx.change.toFixed(2)} ({formatPct(fx.change_pct)})
                </div>
              </div>
            ) : (
              <div className="text-xs text-slate-500">환율 데이터 수신 대기</div>
            )}
            <div className="pt-1.5 border-t border-[#1c2634] flex items-center justify-between text-[11px] text-slate-400">
              <span>패턴 모드</span>
              <span className="font-semibold text-emerald-300">
                {snapshot.patterns.scan_mode === "FULL_EOD"
                  ? "장마감 정밀스캔"
                  : "장중 돌파 1차"}
              </span>
            </div>
          </div>
        </div>
      </div>
    </header>
  );
}
