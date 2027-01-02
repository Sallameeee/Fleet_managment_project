"use client";

// Who works on one day, in one line, before the drivers are shared out. Opening
// it shows every driver as a button: a press takes him off that day only, or
// brings him back. It uses the same absences as the driver's own page. For whoever
// is off the name of the person who works in his place may be written, for that day.

import { useEffect, useMemo, useRef, useState } from "react";
import { Ic, Popover, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, dayName, fold, type Refs } from "@/lib/transport";
import { PickName, type Known } from "./hired";
import { useGet, useTransport } from "./store";
import { driversN, fleet, offText } from "./words";

/** He is off, and it was written for this day alone, so a press may take it back. */
const thisDay = (refs: Refs, id: string, day: string) => refs.raw.absences.filter((a) => a.kind === "driver" && a.subject_id === id && a.from_date === day && a.to_date === day && a.from_min == null);
const onlyThisDay = (refs: Refs, id: string, day: string) => thisDay(refs, id, day)[0];

export function AtWork({ day, can, onSaving }: { day: string; can: boolean; onSaving: (on: boolean) => void }) {
  const { tx, lang } = useT();
  const { refs: shown, own, reload } = useTransport(), refs = own ?? shown;        // each driver by his own name here
  const toast = useToast();
  const [want, setWant] = useState<Record<string, boolean>>({});      // what was pressed and is not saved yet: working or not
  const [busy, setBusy] = useState(false);
  const all = useMemo(() => refs.drivers.filter((d) => d.status === "active").sort((a, b) => a.name.localeCompare(b.name, "ar")), [refs]);
  const off = (id: string) => refs.driverOff(id, day);
  const works = (id: string) => want[id] ?? !off(id);
  const idle = all.filter((d) => !works(d.id)), n = all.length - idle.length;
  const now = useRef(want); now.current = want;
  const pending = Object.keys(want).filter((id) => want[id] !== !refs.driverOff(id, day)), [placing, setPlacing] = useState(false), waiting = busy || placing || pending.length > 0;
  useEffect(() => { onSaving(waiting); return () => onSaving(false); }, [waiting, onSaving]);

  // several presses are one save
  useEffect(() => {
    const ids = Object.keys(want).filter((id) => want[id] !== !refs.driverOff(id, day));
    if (!ids.length || busy) return;
    const h = setTimeout(() => {
      void (async () => {
        setBusy(true);
        try {
          const gone = ids.filter((id) => !want[id]), back = ids.filter((id) => want[id]).flatMap((id) => thisDay(refs, id, day).map((a) => a.id));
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

  const known = useGet<{ names: Known[] }>(can ? `/dispatch/${day}/hired/names` : null);
  const swaps = all.filter((d) => refs.standIn(d.id, day)), used = new Set(swaps.map((d) => fold(refs.standIn(d.id, day)!.name)));
  const place = async (driver: string, name: string | null) => {
    setPlacing(true);
    try { await act("/stand-ins", { day, driver, name }, "PUT"); } catch (e) { toast.error((e as Error).message); }
    await Promise.all([reload(), known.reload()]);
    setPlacing(false);
  };
  const names = idle.slice(0, 4).map((d) => d.name).join(tx(", ", "، ")) + (idle.length > 4 ? tx(` and ${num(idle.length - 4, "en")} more`, ` و${num(idle.length - 4, lang)} آخرون`) : "");
  const line = <>
    <span className="font-medium text-fg">{tx(`${driversN(n, "en")} ${n === 1 ? "works" : "work"} this day`, `يعمل في هذا اليوم ${driversN(n, lang)}`)}</span>
    <span className="text-muted">{idle.length ? tx(`, off: ${names}`, `، ولا يعمل: ${names}`) : tx(", nobody is off", "، ولا أحد في إجازة")}{swaps.map((d) => <span key={d.id}>. {tx(`${refs.standIn(d.id, day)!.name} for ${d.name}`, `${refs.standIn(d.id, day)!.name} مكان ${d.name}`)}</span>)}</span>
  </>;
  if (!can) return <p className="mt-4 text-[14px]">{line}</p>;
  return (
    <details className="tr-more mt-4">
      <summary><span className="min-w-0 text-[14px]">{line}</span><span className="link shrink-0 text-[13.5px]">{tx("Change", "غيّر")}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <div className="in">
        <p className="mb-2.5 text-[13px] text-muted" aria-live="polite">{waiting ? tx("Saving…", "جارٍ الحفظ…") : tx(`Press whoever will not work on ${dayName(day, "en", { weekday: "long" })}. It is for this day only.`, `اضغط على من لن يعمل ${dayName(day, lang, { weekday: "long" })}. هذا اليوم فقط.`)}</p>
        <div className="flex flex-wrap gap-2">{all.map((d) => {
          const on = works(d.id), o = off(d.id), long = !!o && !onlyThisDay(refs, d.id, day), swap = on && !!refs.standIn(d.id, day);
          if (swap) return <span key={d.id} className="tr-who"><Ic n="check" size={14} /><bdi>{refs.standIn(d.id, day)!.name}</bdi><span className="text-[12.5px] text-muted">{tx("for", "مكان")} <bdi>{d.name}</bdi></span></span>;
          return <button key={d.id} type="button" aria-pressed={on} disabled={long} title={long ? offText(o, tx, lang) : undefined}
            className={cx("tr-who", !on && "is-off")} onClick={() => setWant((w) => ({ ...w, [d.id]: !(now.current[d.id] ?? !off(d.id)) }))}>
            <Ic n={on ? "check" : "close"} size={14} /><bdi>{d.name}</bdi>{long && <span className="text-[12.5px]">{offText(o, tx, lang)}</span>}</button>;
        })}</div>
        {idle.length + swaps.length > 0 && <div className="mt-5">
          <p className="text-[14px] font-medium text-fg">{tx("Who works in their place?", "من يعمل مكانهم؟")}</p>
          <p className="mb-1.5 mt-0.5 max-w-[64ch] text-[13px] text-muted">{tx("Write a name only if somebody takes the day over, with the same bus and the same hours. The name goes in the lists and the messages of this day.", `اكتب اسمًا فقط إذا كان شخص آخر سيعمل بنفس ${fleet(refs).his} وبنفس المواعيد. يظهر اسمه في قوائم هذا اليوم ورسائله.`)}</p>
          <ul>{[...swaps, ...idle.filter((d) => !swaps.includes(d))].map((d) => { const s = refs.standIn(d.id, day), on = works(d.id); return (
            <li key={d.id} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t border-line py-2 text-[14px] last:border-b">
              <span className="min-w-0 flex-1 basis-[180px] text-fg">{s && on ? <><bdi className="font-medium">{s.name}</bdi> <span className="text-muted">{tx("for", "مكان")} <bdi>{d.name}</bdi></span></> : <><bdi>{d.name}</bdi> <span className="text-muted">{tx("is off", "لا يعمل")}</span></>}</span>
              {s && on && <button type="button" className="link text-[13.5px]" disabled={waiting} onClick={() => void place(d.id, null)}>{tx("Take the name off", "امسح الاسم")}</button>}
              <Popover width={320} trigger={({ open, toggle, ref }) => <button ref={ref} type="button" aria-haspopup="listbox" aria-expanded={open} disabled={waiting} onClick={toggle} className={cx("btn btn-sm shrink-0", s && on ? "btn-quiet" : "btn-line")}>{s && on ? tx("Change the name", "غيّر الاسم") : tx("Write a name", "اكتب الاسم")}</button>}>
                {(close) => <PickName car={{ trips: [] }} refs={refs} rowOf={() => undefined} all={(known.data?.names ?? []).filter((k) => !used.has(fold(k.name)))} onPick={(name) => { close(); void place(d.id, name); }} />}
              </Popover>
            </li>); })}</ul>
        </div>}
      </div>
    </details>
  );
}
