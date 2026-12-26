import { useState } from "react";
import { ExternalLink, FileText, Newspaper, ShieldAlert, Sparkles } from "lucide-react";
import type { DisclosureSentiment, NarrativeSection } from "../types/snapshot";
import { formatPct, krxColorClass } from "../lib/format";

interface TabNarrativeProps {
  data: NarrativeSection;
  onSelectStock: (code: string) => void;
}

export function TabNarrative({ data, onSelectStock }: TabNarrativeProps) {
  const [sentimentFilter, setSentimentFilter] = useState<"ALL" | DisclosureSentiment>("ALL");
  const [selectedTag, setSelectedTag] = useState<string>("ALL");

  const allTags = Array.from(
    new Set(data.disclosures.flatMap((d) => d.tags))
  );

  const filteredDisclosures = data.disclosures.filter((d) => {
    if (sentimentFilter !== "ALL" && d.sentiment !== sentimentFilter) return false;
    if (selectedTag !== "ALL" && !d.tags.includes(selectedTag)) return false;
    return true;
  });

  return (
    <div className="space-y-4">
      {/* 1. Core Market Narratives TOP 5 */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] p-4 space-y-3.5">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2">
            <Newspaper className="w-4 h-4 text-amber-400" />
            <h3 className="text-sm sm:text-base font-bold text-slate-100">
              오늘 시장을 움직이는 핵심 내러티브 TOP {data.narratives.length}
            </h3>
          </div>
          <span className="text-[11px] text-slate-400">
            거래대금 상위 · 주도 섹터 최신 뉴스 헤드라인 클러스터링
          </span>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-5 gap-3">
          {data.narratives.map((cluster) => (
            <article
              key={cluster.cluster_id}
              className="rounded-lg bg-[#151d28] border border-[#223042] p-3.5 flex flex-col justify-between gap-3"
            >
              <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <span className="tnum inline-flex items-center justify-center px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/35 text-amber-300 text-xs font-bold">
                    #{cluster.rank}
                  </span>
                  <span className="tnum text-[11px] text-slate-400">
                    관련 기사 {cluster.article_count}건
                  </span>
                </div>

                <h4 className="font-bold text-sm text-slate-100 leading-snug">
                  {cluster.title}
                </h4>

                <div className="flex flex-wrap gap-1">
                  {cluster.keywords.map((kw) => (
                    <span
                      key={kw}
                      className="text-[10px] px-1.5 py-0.5 rounded bg-[#0e141c] text-slate-300 border border-[#243244]"
                    >
                      #{kw}
                    </span>
                  ))}
                </div>

                {/* Related Stocks (clickable to open drawer) */}
                {cluster.related_stocks.length > 0 && (
                  <div className="space-y-1 pt-1">
                    <div className="text-[10px] font-semibold text-slate-400">
                      연관 주도주
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {cluster.related_stocks.map((st) => (
                        <button
                          key={st.code}
                          type="button"
                          onClick={() => onSelectStock(st.code)}
                          className="inline-flex items-center gap-1 rounded px-2 py-0.5 bg-[#0f1620] hover:bg-[#1b2738] border border-[#263548] hover:border-emerald-500/45 text-[11px] cursor-pointer"
                        >
                          <span className="text-slate-200 font-medium">{st.name}</span>
                          <span className={`tnum font-semibold ${krxColorClass(st.change_pct)}`}>
                            {formatPct(st.change_pct, 1)}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* Representative Headlines */}
              {cluster.headlines.length > 0 && (
                <ul className="pt-2.5 border-t border-[#1e2a3a] space-y-1.5">
                  {cluster.headlines.slice(0, 2).map((hl) => (
                    <li key={hl.article_id}>
                      <a
                        href={hl.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="group flex items-start justify-between gap-1.5 text-[11px] text-slate-300 hover:text-emerald-300 leading-snug"
                      >
                        <span className="line-clamp-2">{hl.title}</span>
                        <ExternalLink className="w-3 h-3 shrink-0 mt-0.5 opacity-60 group-hover:opacity-100" />
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </article>
          ))}
        </div>
      </div>

      {/* 2. Corporate Disclosure Catalyst Scanner */}
      <div className="rounded-xl bg-[#111720] border border-[#1f2a38] overflow-hidden">
        <div className="p-4 border-b border-[#1f2a38] space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
            <div className="flex items-center gap-2">
              <FileText className="w-4 h-4 text-emerald-400" />
              <h3 id="disclosure-table-heading" className="text-sm sm:text-base font-bold text-slate-100">
                당일 · 주요 종목 공시 스캐너 ({filteredDisclosures.length}건)
              </h3>
            </div>

            <div className="inline-flex rounded-md bg-[#161e2a] border border-[#243244] p-0.5 text-xs">
              {(
                [
                  { key: "ALL" as const, label: "전체 공시" },
                  { key: "BULLISH" as const, label: "호재 태그" },
                  { key: "CAUTION" as const, label: "주의·악재 태그" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setSentimentFilter(opt.key)}
                  className={`px-2.5 py-1 rounded font-medium cursor-pointer ${
                    sentimentFilter === opt.key
                      ? "bg-emerald-500 text-slate-950 font-semibold"
                      : "text-slate-300 hover:bg-[#1c2635]"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {allTags.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSelectedTag("ALL")}
                className={`px-2 py-0.5 rounded text-[11px] font-medium cursor-pointer ${
                  selectedTag === "ALL"
                    ? "bg-slate-200 text-slate-950 font-semibold"
                    : "bg-[#161e2a] text-slate-300 border border-[#243244]"
                }`}
              >
                태그 전체
              </button>
              {allTags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  onClick={() => setSelectedTag(tag)}
                  className={`px-2 py-0.5 rounded text-[11px] font-medium cursor-pointer ${
                    selectedTag === tag
                      ? "bg-amber-500 text-slate-950 font-semibold"
                      : "bg-[#161e2a] text-slate-300 border border-[#243244] hover:bg-[#1c2635]"
                  }`}
                >
                  {tag}
                </button>
              ))}
            </div>
          )}
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-labelledby="disclosure-table-heading"
          className="table-region max-h-[520px]"
        >
          <table className="text-xs text-left">
            <thead className="bg-[#151d28] text-slate-400 border-b border-[#223042]">
              <tr>
                <th scope="col" className="py-2.5 pl-4 pr-2 font-medium w-36">
                  공시 시각
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium w-44">
                  종목
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium w-44">
                  분류 태그
                </th>
                <th scope="col" className="py-2.5 px-2 font-medium">
                  공시 제목
                </th>
                <th scope="col" className="py-2.5 pl-2 pr-4 font-medium text-right w-20">
                  원문
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a2432]">
              {filteredDisclosures.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-slate-500">
                    조건에 해당하는 공시가 없습니다.
                  </td>
                </tr>
              ) : (
                filteredDisclosures.map((d) => (
                  <tr
                    key={`${d.source}-${d.disclosure_id}`}
                    className="hover:bg-[#182230] transition-colors"
                  >
                    <td className="py-2.5 pl-4 pr-2 tnum text-slate-400 whitespace-nowrap">
                      {d.published_at.replace("T", " ").slice(0, 16)}
                    </td>
                    <td className="py-2.5 px-2">
                      <button
                        type="button"
                        onClick={() => onSelectStock(d.code)}
                        className="text-left hover:text-emerald-300 cursor-pointer"
                      >
                        <span className="font-semibold text-slate-100">{d.name}</span>
                        <span className="tnum text-[11px] text-slate-400 ml-1.5">
                          {d.code}
                        </span>
                      </button>
                    </td>
                    <td className="py-2.5 px-2">
                      <div className="flex flex-wrap gap-1">
                        {d.sentiment === "BULLISH" &&
                          d.tags.map((t) => (
                            <span
                              key={t}
                              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-[#f04452]/15 text-[#ff7a85] border border-[#f04452]/35 text-[11px] font-semibold"
                            >
                              <Sparkles className="w-3 h-3" />
                              {t}
                            </span>
                          ))}
                        {d.sentiment === "CAUTION" &&
                          d.tags.map((t) => (
                            <span
                              key={t}
                              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35 text-[11px] font-semibold"
                            >
                              <ShieldAlert className="w-3 h-3" />
                              {t}
                            </span>
                          ))}
                        {d.tags.length === 0 && (
                          <span className="text-[11px] text-slate-500">일반공시</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2.5 px-2 text-slate-200">{d.title}</td>
                    <td className="py-2.5 pl-2 pr-4 text-right whitespace-nowrap">
                      <a
                        href={d.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 px-2 py-1 rounded bg-[#161e2a] hover:bg-[#1f2b3d] border border-[#263548] text-[11px] text-slate-300"
                      >
                        {d.source}
                        <ExternalLink className="w-3 h-3" />
                      </a>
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
