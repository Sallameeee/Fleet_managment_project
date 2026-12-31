"use client";

// Who works on one day, in one line, before the drivers are shared out. Opening
// it shows every driver as a button: a press takes him off that day only, or
// brings him back. It uses the same absences as the driver's own page.

import { useEffect, useMemo, useRef, useState } from "react";
import { Ic, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, dayName, type Refs } from "@/lib/transport";
import { useTransport } from "./store";
import { driversN, offText } from "./words";

/** He is off, and it was written for this day alone, so a press may take it back. */
const onlyThisDay = (refs: Refs, id: string, day: string) => refs.raw.absences.find((a) => a.kind === "driver" && a.subject_id === id && a.from_date === day && a.to_date === day && a.from_min == null);

export function AtWork({ day, can, onSaving }: { day: string; can: boolean; onSaving: (on: boolean) => void }) {
  const { tx, lang } = useT();
  const { refs, reload } = useTransport();
  const toast = useToast();
  const [want, setWant] = useState<Record<string, boolean>>({});      // what was pressed and is not saved yet: working or not
  const [busy, setBusy] = useState(false);
  const all = useMemo(() => refs.drivers.filter((d) => d.status === "active").sort((a, b) => a.name.localeCompare(b.name, "ar")), [refs]);
  const off = (id: string) => refs.driverOff(id, day);
  const works = (id: string) => want[id] ?? !off(id);
  const idle = all.filter((d) => !works(d.id)), n = all.length - idle.length;
  const now = useRef(want); now.current = want;
  const pending = Object.keys(want).filter((id) => want[id] !== !refs.driverOff(id, day)), waiting = busy || pending.length > 0;
  useEffect(() => { onSaving(waiting); return () => onSaving(false); }, [waiting, onSaving]);

  // several presses are one save
  useEffect(() => {
    const ids = Object.keys(want).filter((id) => want[id] !== !refs.driverOff(id, day));
    if (!ids.length || busy) return;
    const h = setTimeout(() => {
      void (async () => {
        setBusy(true);
        try {
          const gone = ids.filter((id) => !want[id]), back = ids.filter((id) => want[id]).map((id) => onlyThisDay(refs, id, day)?.id).filter(Boolean);
          if (gone.length) await act("/absences", { kind: "driver", ids: gone, from_date: day, to_date: day, reason: "other" });
          for (const a of back) await act(`/absences/${a}`, undefined, "DELETE");
        } catch (e) { toast.error((e as Error).message); }
        await reload();
        // a driver pressed again while this was being saved keeps the later word
        setWant((w) => Object.fromEntries(Object.entries(w).filter(([id, v]) => !ids.includes(id) || v !== want[id])));
        setBusy(false);
      })();
    }, 700);
    return () => clearTimeout(h);
  }, [want, busy, refs, day, reload, toast]);

  const names = idle.slice(0, 4).map((d) => d.name).join(tx(", ", "، ")) + (idle.length > 4 ? tx(` and ${num(idle.length - 4, "en")} more`, ` و${num(idle.length - 4, lang)} آخرون`) : "");
  const line = <>
    <span className="font-medium text-fg">{tx(`${driversN(n, "en")} ${n === 1 ? "works" : "work"} this day`, `يعمل في هذا اليوم ${driversN(n, lang)}`)}</span>
    <span className="text-muted">{idle.length ? tx(`, off: ${names}`, `، ولا يعمل: ${names}`) : tx(", nobody is off", "، ولا أحد في إجازة")}</span>
  </>;
  if (!can) return <p className="mt-4 text-[14px]">{line}</p>;
  return (
    <details className="tr-more mt-4">
      <summary><span className="min-w-0 text-[14px]">{line}</span><span className="link shrink-0 text-[13.5px]">{tx("Change", "غيّر")}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <div className="in">
        <p className="mb-2.5 text-[13px] text-muted" aria-live="polite">{waiting ? tx("Saving…", "جارٍ الحفظ…") : tx(`Press whoever will not work on ${dayName(day, "en", { weekday: "long" })}. It is for this day only.`, `اضغط على من لن يعمل ${dayName(day, lang, { weekday: "long" })}. هذا اليوم فقط.`)}</p>
        <div className="flex flex-wrap gap-2">{all.map((d) => {
          const on = works(d.id), o = off(d.id), long = !!o && !onlyThisDay(refs, d.id, day);
          return <button key={d.id} type="button" aria-pressed={on} disabled={long} title={long ? offText(o, tx, lang) : undefined}
            className={cx("tr-who", !on && "is-off")} onClick={() => setWant((w) => ({ ...w, [d.id]: !(now.current[d.id] ?? !off(d.id)) }))}>
            <Ic n={on ? "check" : "close"} size={14} /><bdi>{d.name}</bdi>{long && <span className="text-[12.5px]">{offText(o, tx, lang)}</span>}</button>;
        })}</div>
      </div>
    </details>
  );
}
