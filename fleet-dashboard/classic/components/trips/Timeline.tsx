"use client";

// The trip's story in time order — events (alert_events), stop arrivals and
// departures, signal gaps, the system's own closes and reopens, notes. Filter
// by kind and severity; clicking an item moves the map and the scrubber there.
// Shared: the Alerts redesign reuses it for an event's own timeline.

import { useMemo, useState } from "react";
import { useT } from "@/lib/i18n";
import { fmtTime, localizeDigits } from "@/lib/time";
import type { TimelineCat, TimelineItem } from "@/lib/trips";
import { SEV } from "./ui";

const CATS: (TimelineCat | "all")[] = ["all", "trip", "stop", "driving", "tracking", "admin"];

export default function Timeline({
  items,
  activeKey,
  onSelect,
  compact = false,
}: {
  items: TimelineItem[];
  activeKey?: string | null;
  onSelect?: (it: TimelineItem) => void;
  compact?: boolean;
}) {
  const { t, lang } = useT();
  const [cat, setCat] = useState<TimelineCat | "all">("all");
  const [important, setImportant] = useState(false);
  const present = useMemo(() => new Set(items.map((i) => i.cat)), [items]);
  const shown = useMemo(
    () => items.filter((i) => (cat === "all" || i.cat === cat) && (!important || i.sev === "red" || i.sev === "yellow")),
    [items, cat, important],
  );

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-1.5 print:hidden">
        {CATS.filter((c) => c === "all" || present.has(c)).map((c) => (
          <button
            key={c}
            onClick={() => setCat(c)}
            className={"rounded-full border px-2.5 py-1 text-xs transition-colors " + (cat === c ? "border-brand/60 bg-brand/15 text-brand-sage" : "border-ink-700 text-slate-400 hover:text-white")}
          >
            {t(`tr.cat.${c}`)}
          </button>
        ))}
        <label className="ms-auto inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-400">
          <input type="checkbox" checked={important} onChange={(e) => setImportant(e.target.checked)} className="h-3.5 w-3.5 accent-[#3AA76D]" />
          {t("tr.onlyImportant")}
        </label>
      </div>
      {shown.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-500">{t("tr.noEvents")}</p>
      ) : (
        <ol className="relative">
          {shown.map((it, i) => {
            const key = timelineKey(it);
            const sev = SEV[it.sev] ?? SEV.info;
            const title = lang === "ar" ? it.title_ar : it.title_en;
            const text = lang === "ar" ? it.text_ar : it.text_en;
            const active = activeKey === key;
            const clickable = !!onSelect;
            return (
              <li key={key + i} className="relative ps-6">
                {i < shown.length - 1 && <span className="absolute start-[7px] top-4 h-full w-px bg-ink-800" aria-hidden />}
                <span className={"absolute start-0.5 top-[7px] h-3 w-3 rounded-full border-2 border-ink-950 " + sev.dot} aria-hidden />
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => onSelect?.(it)}
                  className={
                    "mb-1 w-full rounded-lg px-2.5 py-2 text-start transition-colors " +
                    (active ? "bg-brand/10 ring-1 ring-brand/40" : clickable ? "hover:bg-ink-800/60" : "")
                  }
                >
                  <div className="flex items-baseline gap-2">
                    <span className="shrink-0 font-mono text-[11px] tabular-nums text-slate-500" dir="ltr">{fmtTime(it.at, lang, true)}</span>
                    <span className={"text-sm font-medium " + (it.sev === "red" ? "text-red-200" : it.sev === "yellow" ? "text-amber-200" : "text-slate-100")}>
                      {localizeDigits(title, lang)}
                    </span>
                    {it.ongoing && <span className="rounded-full bg-amber-400/15 px-1.5 text-[10px] text-amber-300">{t("tr.stillGoing")}</span>}
                  </div>
                  {!compact && text && <p className="mt-0.5 text-xs leading-relaxed text-slate-400">{localizeDigits(text, lang)}</p>}
                  {!compact && it.end_at && !it.ongoing && (
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {t("tr.untilEnd")} <span dir="ltr" className="font-mono">{fmtTime(it.end_at, lang, true)}</span>
                    </p>
                  )}
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

export function timelineKey(it: TimelineItem): string {
  return it.event_id || it.note_id || `${it.type}:${it.stop_id ?? ""}:${it.at}`;
}
