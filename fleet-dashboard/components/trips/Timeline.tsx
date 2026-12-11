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
  const { t, tx, lang } = useT();
  const [cat, setCat] = useState<TimelineCat | "all">("all");
  const [important, setImportant] = useState(false);
  const present = useMemo(() => new Set(items.map((i) => i.cat)), [items]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const filtered = useMemo(
    () => items.filter((i) => (cat === "all" || i.cat === cat) && (!important || i.sev === "red" || i.sev === "yellow")),
    [items, cat, important],
  );
  // The same thing again and again (signal lost, signal lost…) is one line with a count.
  const shown = useMemo(() => {
    const out: { it: TimelineItem; n: number; head: string | null }[] = [];
    let head: { key: string; type: string; title: string; sev: string } | null = null;
    for (const it of filtered) {
      if (head && head.type === it.type && head.title === it.title_en && head.sev === it.sev && !it.note_id) {
        const g = out.find((o) => o.head === null && timelineKey(o.it) === head!.key)!;
        g.n += 1;
        if (open.has(head.key)) out.push({ it, n: 1, head: head.key });
        continue;
      }
      head = { key: timelineKey(it), type: it.type, title: it.title_en, sev: it.sev };
      out.push({ it, n: 1, head: null });
    }
    return out;
  }, [filtered, open]);

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-1.5 print:hidden">
        {CATS.filter((c) => c === "all" || present.has(c)).map((c) => (
          <button
            key={c}
            onClick={() => setCat(c)}
            aria-pressed={cat === c}
            className={"h-[26px] rounded-[4px] px-2 text-[12.5px] transition-colors " + (cat === c ? "bg-fg text-canvas" : "text-muted hover:bg-hover hover:text-fg")}
          >
            {t(`tr.cat.${c}`)}
          </button>
        ))}
        <label className="ms-auto inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted">
          <input type="checkbox" checked={important} onChange={(e) => setImportant(e.target.checked)} className="h-3.5 w-3.5 " />
          {t("tr.onlyImportant")}
        </label>
      </div>
      {shown.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted">{t("tr.noEvents")}</p>
      ) : (
        <ol className="relative">
          {shown.map(({ it, n, head }, i) => {
            const key = timelineKey(it);
            const sev = SEV[it.sev] ?? SEV.info;
            const title = lang === "ar" ? it.title_ar : it.title_en;
            const text = lang === "ar" ? it.text_ar : it.text_en;
            const active = activeKey === key;
            const clickable = !!onSelect;
            return (
              <li key={key + i} className="relative ps-6">
                {i < shown.length - 1 && <span className="absolute start-[7px] top-4 h-full w-px bg-line" aria-hidden />}
                <span className={"absolute start-[3px] top-[9px] h-[9px] w-[9px] rounded-full ring-[3px] ring-surface " + (head ? "opacity-50 " : "") + sev.dot} aria-hidden />
                <button
                  type="button"
                  disabled={!clickable}
                  onClick={() => onSelect?.(it)}
                  className={
                    "mb-0.5 w-full rounded-[5px] px-2 py-1.5 text-start transition-colors " +
                    (active ? "bg-accent-soft ring-1 ring-accent-solid/40" : clickable ? "hover:bg-hover" : "")
                  }
                >
                  <div className="flex items-baseline gap-2">
                    <span className="w-[76px] shrink-0 whitespace-nowrap text-[12px] text-muted tnum" dir="ltr">{fmtTime(it.at, lang, true)}</span>
                    <span className={"text-sm font-medium " + (it.sev === "red" ? "text-bad" : it.sev === "yellow" ? "text-warn" : "text-fg")}>
                      {localizeDigits(title, lang)}
                    </span>
                    {n > 1 && (
                      <span
                        role="button"
                        tabIndex={0}
                        onClick={(e) => {
                          e.stopPropagation();
                          setOpen((o) => {
                            const x = new Set(o);
                            if (x.has(key)) x.delete(key);
                            else x.add(key);
                            return x;
                          });
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            (e.currentTarget as HTMLElement).click();
                          }
                        }}
                        className="chip chip-line cursor-pointer tnum"
                        title={open.has(key) ? tx("Fold", "طيّ") : tx("Show each time", "عرض كل مرة")}
                      >
                        ×{localizeDigits(String(n), lang)}
                      </span>
                    )}
                    {it.ongoing && <span className="chip chip-warn">{t("tr.stillGoing")}</span>}
                  </div>
                  {!compact && text && <p className="mt-0.5 ps-[84px] text-[12.5px] leading-relaxed text-muted">{localizeDigits(text, lang)}</p>}
                  {!compact && it.end_at && !it.ongoing && (
                    <p className="mt-0.5 ps-[84px] text-[12px] text-muted">
                      {t("tr.untilEnd")} <span dir="ltr" className="tnum">{fmtTime(it.end_at, lang, true)}</span>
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
