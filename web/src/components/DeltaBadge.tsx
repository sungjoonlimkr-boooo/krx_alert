import type { DeltaInfo } from "../types/snapshot";
import { Flame } from "lucide-react";

interface DeltaBadgeProps {
  delta: DeltaInfo | null | undefined;
  showRank?: boolean;
}

export function DeltaBadge({ delta, showRank = false }: DeltaBadgeProps) {
  if (!delta) return null;

  return (
    <span className="inline-flex flex-wrap items-center gap-1 text-[11px] font-medium leading-none">
      {showRank && (
        <span className="tnum text-slate-400 mr-0.5">#{delta.rank}</span>
      )}
      {delta.is_new && (
        <span className="rounded px-1.5 py-0.5 bg-amber-500/20 text-amber-300 border border-amber-500/35 font-semibold tracking-tight">
          NEW
        </span>
      )}
      {!delta.is_new && delta.rank_delta !== null && delta.rank_delta > 0 && (
        <span className="tnum rounded px-1 py-0.5 bg-[#f04452]/15 text-[#ff7a85]">
          ▲{delta.rank_delta}
        </span>
      )}
      {!delta.is_new && delta.rank_delta !== null && delta.rank_delta < 0 && (
        <span className="tnum rounded px-1 py-0.5 bg-[#3b82f6]/15 text-[#60a5fa]">
          ▼{Math.abs(delta.rank_delta)}
        </span>
      )}
      {delta.streak_slots >= 2 && (
        <span
          title={`당일 ${delta.streak_slots}회차 연속 상위 유지`}
          className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 border ${
            delta.streak_slots >= 3
              ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-semibold"
              : "bg-slate-800 text-slate-300 border-slate-700"
          }`}
        >
          {delta.streak_slots >= 3 && <Flame className="w-3 h-3 text-emerald-400" />}
          {delta.streak_slots >= 3 ? `지속 유입 ${delta.streak_slots}연속` : `${delta.streak_slots}회 연속`}
        </span>
      )}
    </span>
  );
}
