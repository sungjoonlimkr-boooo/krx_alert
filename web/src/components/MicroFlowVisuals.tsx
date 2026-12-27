import { useState } from "react";
import { Flame, Info, Zap } from "lucide-react";
import type { StockEnrichmentFields } from "../types/snapshot";
import { formatEok } from "../lib/format";

const SLOT_LABELS = ["10시", "12시", "14시", "16시"] as const;

/**
 * 1. Intraday 4-Slot Value Acceleration Sparkbar (`10:00 / 12:00 / 14:00 / 16:00`)
 * Highlights intervals where money inflow accelerated (>= 1.3x prior interval) vs cooled off.
 */
export function IntradayValueSparkbar({
  valueDeltas,
  accelRatio,
}: {
  valueDeltas?: (number | null)[];
  accelRatio?: number | null;
}) {
  if (!valueDeltas || valueDeltas.length === 0) {
    return <span className="text-[11px] text-slate-600">-</span>;
  }

  const normalized: (number | null)[] = [0, 1, 2, 3].map((i) =>
    i < valueDeltas.length && typeof valueDeltas[i] === "number"
      ? (valueDeltas[i] as number)
      : null
  );

  const validValues = normalized.filter((v): v is number => v !== null && v >= 0);
  if (validValues.length === 0) {
    return <span className="text-[11px] text-slate-600">-</span>;
  }

  const maxVal = Math.max(1, ...validValues);

  // Build human-readable tooltip breakdown
  const tooltipParts = normalized.map((v, idx) =>
    v !== null ? `${SLOT_LABELS[idx]}: +${formatEok(v)}` : `${SLOT_LABELS[idx]}: 미도래`
  );
  if (typeof accelRatio === "number") {
    tooltipParts.push(`직전구간 대비 ${accelRatio.toFixed(2)}x`);
  }

  let prevObserved: number | null = null;

  return (
    <div
      className="inline-flex items-center gap-1.5"
      title={`구간별 순증 거래대금 | ${tooltipParts.join(" · ")}`}
    >
      <svg
        width="46"
        height="22"
        viewBox="0 0 46 22"
        role="img"
        aria-label={`장중 4구간 거래대금 스파크바 (${tooltipParts.join(", ")})`}
        className="shrink-0 overflow-visible"
      >
        {normalized.map((val, idx) => {
          const x = idx * 12;
          if (val === null) {
            return (
              <rect
                key={idx}
                x={x}
                y={19}
                width={8}
                height={2}
                rx={1}
                fill="#1e293b"
              />
            );
          }

          const h = Math.max(3, Math.round((val / maxVal) * 18));
          const y = 21 - h;

          let fill = "#10b981"; // initial / steady active bar
          if (prevObserved !== null && prevObserved >= 2) {
            const segRatio = val / prevObserved;
            if (segRatio >= 1.3) {
              fill = segRatio >= 1.7 ? "#f04452" : "#f59e0b"; // accelerating inflow
            } else if (segRatio < 0.8) {
              fill = "#475569"; // cooling / decelerating inflow
            }
          }
          prevObserved = val;

          return (
            <rect
              key={idx}
              x={x}
              y={y}
              width={8}
              height={h}
              rx={1.5}
              fill={fill}
            />
          );
        })}
      </svg>

      {typeof accelRatio === "number" && accelRatio >= 1.5 && (
        <span className="tnum inline-flex items-center px-1 py-0.5 rounded text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/35 leading-none">
          가속 {accelRatio.toFixed(1)}x
        </span>
      )}
    </div>
  );
}

/**
 * 2. 20-Day Relative Volume (RVOL) Gauge Bar
 * Places a vertical dashed benchmark line at 1.0x (25% of 0~4.0x full gauge width).
 */
export function RvolGaugeBar({
  rvol,
  projectedRvol,
}: {
  rvol?: number | null;
  projectedRvol?: number | null;
}) {
  if (typeof rvol !== "number" || Number.isNaN(rvol) || rvol <= 0) {
    return <span className="text-[11px] text-slate-600">-</span>;
  }

  // Scale: 0x -> 0%, 1.0x -> 25%, 4.0x+ -> 100%
  const widthPct = Math.min(100, Math.max(4, (rvol / 4.0) * 100));
  const isExplosive = rvol >= 5.0;
  const isStrong = rvol >= 2.0;

  const barColor = isExplosive
    ? "bg-[#f04452]"
    : isStrong
      ? "bg-amber-400"
      : rvol >= 1.0
        ? "bg-emerald-400"
        : "bg-slate-500";

  const textColor = isExplosive
    ? "text-[#ff7a85] font-bold"
    : isStrong
      ? "text-amber-300 font-semibold"
      : rvol >= 1.0
        ? "text-emerald-300 font-medium"
        : "text-slate-400";

  const titleText =
    typeof projectedRvol === "number" && Math.abs(projectedRvol - rvol) >= 0.15
      ? `20일 평균 대비 거래강도 ${rvol.toFixed(2)}배 (장마감 시간보정 예상 ${projectedRvol.toFixed(2)}배)`
      : `20일 평균 대비 상대 거래강도(RVOL) ${rvol.toFixed(2)}배 (점선 = 1.0x 평균)`;

  return (
    <div className="inline-flex flex-col items-end gap-1 min-w-[78px]" title={titleText}>
      <div className="flex items-center gap-1 leading-none">
        {isExplosive && (
          <span className="inline-flex items-center gap-0.5 px-1 py-0.5 rounded bg-[#f04452]/20 border border-[#f04452]/40 text-[#ff7a85] text-[9px] font-bold">
            <Flame className="w-2.5 h-2.5" />
            폭발
          </span>
        )}
        <span className={`tnum text-[11px] ${textColor}`}>{rvol.toFixed(1)}x</span>
      </div>

      <div className="relative w-[72px] h-1.5 rounded-full bg-slate-800/90 overflow-hidden">
        <div
          style={{ width: `${widthPct}%` }}
          className={`h-full rounded-full transition-all ${barColor}`}
        />
        {/* 1.0x (20-day average) vertical dashed reference marker at 25% */}
        <span
          aria-hidden="true"
          style={{ left: "25%" }}
          className="absolute top-0 bottom-0 w-px border-l border-dashed border-slate-200/80"
        />
      </div>
    </div>
  );
}

/**
 * 3. Theme & Catalyst Driver Hierarchy Badge
 * Primary prominent badge: `driver_tag` (with hover/tap headline evidence tooltip) or `primary_theme`.
 * Secondary muted sub-label: `official_sector` (only when distinct from primary badge).
 */
export function ThemeHierarchyBadge({
  item,
  fallbackSector,
  compact = false,
}: {
  item: StockEnrichmentFields;
  fallbackSector?: string;
  compact?: boolean;
}) {
  const [showEvidence, setShowEvidence] = useState(false);

  const driver = item.driver_tag || null;
  const primary =
    driver ||
    item.primary_theme ||
    fallbackSector ||
    item.official_sector ||
    "";
  const official = item.official_sector || "";
  const source = item.theme_source || "official_sector";

  if (!primary) {
    return null;
  }

  const showOfficialSub = Boolean(official && official !== primary);

  const badgeStyle = driver
    ? "bg-amber-500/18 text-amber-200 border border-amber-500/40"
    : source === "custom_override" || source === "active_theme"
      ? "bg-emerald-500/14 text-emerald-300 border border-emerald-500/30"
      : "bg-slate-800/80 text-slate-300 border border-slate-700";

  return (
    <div className="relative inline-flex flex-wrap items-center gap-1.5 max-w-full">
      <span
        onMouseEnter={() => driver && setShowEvidence(true)}
        onMouseLeave={() => setShowEvidence(false)}
        onClick={(e) => {
          if (driver && item.driver_evidence) {
            e.stopPropagation();
            setShowEvidence((p) => !p);
          }
        }}
        title={item.driver_evidence || undefined}
        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-semibold leading-tight max-w-[195px] ${badgeStyle}`}
      >
        {driver && <Zap className="w-3 h-3 text-amber-400 shrink-0" />}
        <span className="truncate">{primary}</span>
        {driver && item.driver_evidence && (
          <Info className="w-3 h-3 text-amber-300/80 shrink-0" />
        )}
      </span>

      {showOfficialSub && !compact && (
        <span className="text-[10px] text-slate-500 truncate max-w-[120px]">
          {official}
        </span>
      )}

      {driver && item.driver_evidence && showEvidence && (
        <div
          role="tooltip"
          onClick={(e) => e.stopPropagation()}
          className="absolute left-0 top-full mt-1 z-30 w-64 rounded-lg bg-[#0d131c] border border-amber-500/40 shadow-xl p-2 text-[11px] text-slate-200 leading-snug"
        >
          <div className="text-[10px] font-bold text-amber-300 mb-0.5">
            급등 재료 근거 헤드라인
          </div>
          <div>{item.driver_evidence}</div>
        </div>
      )}
    </div>
  );
}
