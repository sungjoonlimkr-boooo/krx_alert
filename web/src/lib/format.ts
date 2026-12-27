import type {
  ConfluencePillar,
  SmartMoneyBadge,
} from "../types/snapshot";

export function formatPrice(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "-";
  if (Number.isInteger(val)) {
    return val.toLocaleString("ko-KR");
  }
  return val.toLocaleString("ko-KR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function formatPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "-";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits)}%`;
}

export function formatSignedEok(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "-";
  const sign = val > 0 ? "+" : "";
  return `${sign}${Math.round(val).toLocaleString("ko-KR")}억`;
}

export function formatEok(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "-";
  if (val >= 10000) {
    return `${(val / 10000).toFixed(2)}조`;
  }
  return `${Math.round(val).toLocaleString("ko-KR")}억`;
}

/** Korean stock market standard: Up = Red (#f04452), Down = Blue (#3b82f6) */
export function krxColorClass(val: number): string {
  if (val > 0) return "text-[#f04452]";
  if (val < 0) return "text-[#3b82f6]";
  return "text-slate-400";
}

export function krxBgBadgeClass(val: number): string {
  if (val > 0) {
    return "bg-[#f04452]/14 text-[#ff6b78] border border-[#f04452]/30";
  }
  if (val < 0) {
    return "bg-[#3b82f6]/14 text-[#60a5fa] border border-[#3b82f6]/30";
  }
  return "bg-slate-800/70 text-slate-300 border border-slate-700";
}

export const PILLAR_META: Record<
  ConfluencePillar,
  { label: string; shortLabel: string; className: string }
> = {
  MONEY_FLOW: {
    label: "거래대금·거래량",
    shortLabel: "자금유입",
    className: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
  },
  SECTOR: {
    label: "주도 섹터",
    shortLabel: "주도섹터",
    className: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
  },
  SMART_MONEY: {
    label: "외인·기관 수급",
    shortLabel: "스마트머니",
    className: "bg-sky-500/15 text-sky-300 border border-sky-500/30",
  },
  PATTERN: {
    label: "차트 패턴",
    shortLabel: "기술패턴",
    className: "bg-teal-500/15 text-teal-200 border border-teal-500/30",
  },
  CATALYST: {
    label: "호재 공시·뉴스",
    shortLabel: "내러티브",
    className: "bg-rose-500/15 text-rose-300 border border-rose-500/30",
  },
};

export const SMART_MONEY_BADGE_META: Record<
  SmartMoneyBadge,
  { label: string; desc: string; className: string }
> = {
  DUAL_BUY: {
    label: "쌍끌이",
    desc: "외국인·기관 동시 순매수 상위",
    className: "bg-[#f04452]/15 text-[#ff7a85] border border-[#f04452]/35",
  },
  ACCUM_STREAK: {
    label: "연속 매집",
    desc: "최근 3거래일 이상 연속 순매수",
    className: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/35",
  },
  MCAP_INTENSITY: {
    label: "시총대비 강도",
    desc: "(외인+기관 순매수 / 시가총액) 상위",
    className: "bg-amber-500/15 text-amber-300 border border-amber-500/35",
  },
  FLOW_REVERSAL: {
    label: "수급 전환",
    desc: "직전 5거래일 순매도에서 강한 순매수 전환",
    className: "bg-sky-500/15 text-sky-300 border border-sky-500/35",
  },
};

export function matchesThemeFilter(
  item: {
    code: string;
    primary_theme?: string;
    driver_tag?: string | null;
    official_sector?: string;
    sector_name?: string;
    themes?: string[];
  },
  activeTheme: string | null,
  stockDetails?: Record<
    string,
    { themes?: string[]; belonging_themes?: { theme_name: string }[] }
  >
): boolean {
  if (!activeTheme) return true;
  if (
    item.primary_theme === activeTheme ||
    item.driver_tag === activeTheme ||
    item.sector_name === activeTheme ||
    item.official_sector === activeTheme
  ) {
    return true;
  }
  if (item.themes && item.themes.includes(activeTheme)) {
    return true;
  }
  const detail = stockDetails?.[item.code];
  if (detail?.themes?.includes(activeTheme)) return true;
  if (detail?.belonging_themes?.some((b) => b.theme_name === activeTheme)) {
    return true;
  }
  return false;
}
