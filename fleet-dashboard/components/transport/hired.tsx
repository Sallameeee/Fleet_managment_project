"use client";

// The outside vehicles of a day that has its plan. Each has a number and its own chain of trips; a person writes who drives it, once, and
// that name goes on all of its trips. Names used before are offered, those who know its areas first.

import { useEffect, useRef, useState } from "react";
import { Ic, Popover, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { act, clock, fold, match, type Refs, type Row } from "@/lib/transport";
import type { Proposal } from "./dispatch";
import { useGet } from "./store";
import { fleet, peopleN, tripsN } from "./words";

type Car = Proposal["external"]["vehicles"][number];
export type Known = { name: string; days: number; zones: { zone: string; n: number }[] };
const sep = (l: string) => (l === "ar" ? "، " : ", ");

export function Outsiders({ cars: got, refs, rowOf, day, can, onTrip, onDone }: { cars: Car[]; refs: Refs; rowOf: (id: string) => Row | undefined; day: string; can: boolean; onTrip: (trip: string) => void; onDone: () => Promise<void> }) {
  const { tx, lang } = useT();
  const toast = useToast();
  const names = useGet<{ names: Known[] }>(can ? `/dispatch/${day}/hired/names` : null);
  const [open, setOpen] = useState<Record<number, boolean>>({});
  // a name shows at once and is saved behind it, one after the other, so that the next one can be written right away
  const [wrote, setWrote] = useState<Record<number, string | null>>({});
  const line = useRef<Promise<void>>(Promise.resolve()), waiting = useRef(0);
  const saving = Object.keys(wrote).length > 0;
  useEffect(() => { if (!saving) return; const stay = (e: BeforeUnloadEvent) => e.preventDefault(); window.addEventListener("beforeunload", stay); return () => window.removeEventListener("beforeunload", stay); }, [saving]);
  const cars = got.map((c) => (c.n! in wrote ? { ...c, name: wrote[c.n!] ?? undefined } : c));
  const used = new Set(cars.filter((c) => c.name).map((c) => fold(c.name))), left = cars.filter((c) => !c.name).length;
  const write = (n: number, name: string | null) => {
    setWrote((w) => ({ ...w, [n]: name }));
    waiting.current++;
    line.current = line.current.then(async () => {
      try { await act(`/dispatch/${day}/hired/${n}`, { name }, "PUT"); }
      catch (e) { toast.error((e as Error).message); setWrote(({ [n]: _, ...w }) => w); }
      if (--waiting.current) return;
      await onDone().catch(() => undefined);
      if (!waiting.current) setWrote({});
    });
  };
  return (
    <>
      <p className="mb-3 max-w-[64ch] text-[13.5px] text-muted">{left ? tx("Each one is a day that one person can drive. Write a name once and it goes on all of its trips in the group list.", "كل سيارة يوم كامل لشخص واحد. اكتب اسمه مرة واحدة، فيظهر على كل رحلاته في قائمة الجروب.") : tx("Every outside vehicle has a name.", "لكل سيارة خارجية اسم.")}</p>
      <ul className="border-b border-line">
        {cars.map((c) => {
          const n = c.n!, at = open[n] ?? false;
          return (
            <li key={n} className="border-t border-line">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2.5">
                <button type="button" className="flex min-w-0 flex-1 basis-[240px] items-center gap-3 text-start" aria-expanded={at} onClick={() => setOpen((o) => ({ ...o, [n]: !at }))}>
                  <Ic n="chevron" size={16} className={cx("shrink-0 text-muted transition-transform", at && "rotate-180")} />
                  <span className="min-w-0"><span className="block truncate text-[15px] font-medium text-fg">{c.name ? <bdi>{c.name}</bdi> : tx(`Outside ${num(n, "en")}`, `خارجي ${num(n, lang)}`)}</span>
                    <span className="block truncate text-[13px] text-muted">{c.kind === "bus" ? tx("Bus", fleet(refs).bus) : tx("Car", fleet(refs).car)}{sep(lang)}{tripsN(c.trips.length, lang)}{sep(lang)}{tx(`${clock(c.start_min, "en")} to ${clock(c.end_min, "en")}`, `${clock(c.start_min, lang)} إلى ${clock(c.end_min, lang)}`)}</span></span>
                </button>
                {can && <Popover width={330} trigger={({ open: on, toggle, ref }) => (
                  <button ref={ref} type="button" aria-haspopup="listbox" aria-expanded={on} onClick={toggle} className={cx("btn btn-sm shrink-0", c.name ? "btn-quiet" : "btn-line")}>{c.name ? tx("Change the name", "غيّر الاسم") : tx("Write the name", "اكتب الاسم")}</button>)}>
                  {(close) => <PickName car={c} refs={refs} rowOf={rowOf} all={(names.data?.names ?? []).filter((k) => !used.has(fold(k.name)))} onPick={(name) => { close(); write(n, name); }} />}
                </Popover>}
              </div>
              {at && <ul className="pb-3">{c.trips.map((t) => { const r = rowOf(t.trip); return (
                <li key={t.trip}><button type="button" disabled={!r} className="tr-open flex w-full flex-wrap items-baseline gap-x-3 text-start hover:bg-hover" onClick={() => onTrip(t.trip)}><span className="w-[76px] tnum text-body">{clock(t.start_min, lang)}</span><span className="font-medium text-fg">{refs.nameOf(r)}</span>
                  {r && <span className="text-[13px] text-muted">{r.direction === "in" ? tx("arrival", "حضور") : tx("departure", "انصراف")} {clock(r.shift_min, lang)}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}</span>}</button></li>); })}</ul>}
            </li>);
        })}
      </ul>
    </>
  );
}

/** Type a name, or pick somebody who went there before. */
export function PickName({ car, refs, rowOf, all, onPick }: { car: Pick<Car, "trips" | "name">; refs: Refs; rowOf: (id: string) => Row | undefined; all: Known[]; onPick: (name: string | null) => void }) {
  const { tx, lang } = useT();
  const [q, setQ] = useState(""), [at, setAt] = useState(-1);
  const zones = car.trips.flatMap((t) => rowOf(t.trip)?.zone_ids ?? []), here = new Set(zones);
  const knows = (k: Known) => zones.filter((z) => k.zones.some((x) => x.zone === z)).length;
  const list = all.map((k) => ({ k, m: match(fold(k.name), fold(q)), s: knows(k) })).filter((x) => x.m > 0).sort((a, b) => (q ? b.m - a.m : 0) || b.s - a.s || b.k.days - a.k.days || a.k.name.localeCompare(b.k.name, "ar")).slice(0, 40);
  const typed = q.trim(), same = list.some((x) => fold(x.k.name) === fold(typed));
  const send = () => { const c = list[at]; if (c) onPick(c.k.name); else if (typed) onPick(typed); };
  return (
    <div className="flex max-h-[min(440px,64vh)] flex-col">
      <form className="flex gap-2 border-b border-line p-2.5" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input autoFocus data-focus value={q} maxLength={60} onChange={(e) => { setQ(e.target.value); setAt(-1); }} className="field field-sm !h-[34px]" placeholder={tx("Who drives it", "اسم السائق")} aria-label={tx("Who drives it", "اسم السائق")}
          onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); setAt((x) => Math.min(list.length - 1, x + 1)); } else if (e.key === "ArrowUp") { e.preventDefault(); setAt((x) => Math.max(-1, x - 1)); } }} />
        <button className="btn btn-primary btn-sm !h-[34px] shrink-0" disabled={!typed && at < 0}>{tx("Save", "احفظ")}</button>
      </form>
      <div className="min-h-0 flex-1 overflow-y-auto py-1.5" role="listbox">
        {list.map(({ k }, i) => (
          <button key={k.name} type="button" role="option" aria-selected={i === at} onMouseMove={() => setAt(i)} onClick={() => onPick(k.name)} className={cx("pop-item !block !py-1.5", i === at && "is-active")}>
            <span className="block truncate font-medium text-fg"><bdi>{k.name}</bdi></span>
            <span className="block truncate text-[13px] text-muted">{[...k.zones].sort((a, b) => Number(here.has(b.zone)) - Number(here.has(a.zone)) || b.n - a.n).slice(0, 4).map((z, j) => <span key={z.zone} className={here.has(z.zone) ? "text-accent" : undefined}>{j > 0 && sep(lang)}{refs.zone.get(z.zone)?.name}</span>)}</span>
          </button>))}
        {!list.length && <p className="px-3 py-3 text-[13px] text-muted">{typed && !same ? tx("A new name. Save it and it will be offered next time.", "اسم جديد. احفظه وسيظهر لك في المرة القادمة.") : tx("No names from before yet.", "لا توجد أسماء سابقة بعد.")}</p>}
      </div>
      {car.name && <div className="border-t border-line p-1.5"><button type="button" className="pop-item rounded-[5px]" onClick={() => onPick(null)}><Ic n="close" size={15} className="text-muted" />{tx("Take the name off", "امسح الاسم")}</button></div>}
    </div>
  );
}
