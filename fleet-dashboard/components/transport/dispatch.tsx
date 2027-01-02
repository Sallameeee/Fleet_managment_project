"use client";

// A proposal for the day: which driver takes which trips, one after another.
// Nothing here changes the day; the page around it asks for a proposal, applies
// one and takes it back (views/transport/dispatch.tsx).

import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { Bus as Plate, Ic, SearchBox, Segmented, cx, num, plural } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { clock, fold, match, type Dir, type Refs, type Row } from "@/lib/transport";
import type { Ask } from "./fix";
import { Outsiders } from "./hired";
import { useGlide, type Progress } from "./making";
import { hourText } from "./sheet";
import { StopList, type TripStops } from "./stations";
import { after, dirWord, fleet, minutes, peopleN, privateN, tripsN, vansN } from "./words";

/* ------------------------------------------------------- what the server says --- */
export type Said = { ar: string; en: string };
export type Leg = { trip: string; start_min: number; end_min: number; drive_min: number; empty_km: number; wait_min: number; spare_min: number | null; locked: boolean; hand?: boolean; why: Said };
export type Duty = { driver: string; window: number; bus: string | null; start_min: number; end_min: number; length_min: number; empty_km: number; waiting_min: number; longest_stretch_min: number; leave_home_km?: number | null; back_home_km?: number | null; trips: Leg[] };
export type Note = Said & { code: string; driver?: string | null; trips?: string[] };
export type Proposal = {
  status: "ok" | "locks_break_rules"; duties: Duty[]; reserved: string[]; outside: string[]; warnings: Note[]; idle: (Said & { driver: string; code: string })[];
  uncovered: { trip: string; why: Said; hand?: boolean; suggestion: { driver: string; start_min: number; why: Said } | null }[];
  external: { buses: number; cars: number; vehicles: { n?: number; name?: string | null; kind: "bus" | "car"; start_min: number; end_min: number; trips: { trip: string; start_min: number; end_min: number }[] }[] };
  check: { ok: boolean; problems: (Note & { facts?: Record<string, number> })[]; notes: (Note & { locked: boolean; facts: Record<string, number> })[] };
};
export type Sum = { others?: number; first_night?: number; night_from_list?: number; known_day?: string | null; cut?: boolean; better?: { id: string; covered: number; vehicles: number } | null; outside?: number; trips: number; covered: number; uncovered: number; reserved: number; drivers_used: number; external_buses: number; external_cars: number; longest_day_min: number; days_over_soft: number; left_out: number; changes: number };
export type Head = {
  ask?: Ask[] | null;  id: string; plan_date: string; kind: "day" | "change" | "live"; status: "queued" | "running" | "done" | "failed" | "cancelled"; keep: "given" | "locked"; sites?: string[] | null; summary: Sum | null; error: Said | null;
  created_at: string; created_by_name: string | null; finished_at: string | null; applied_at: string | null; applied_by_name: string | null; undone_at: string | null;
};
export type Moved = { id: string; set: Partial<Row>; was: Partial<Row> };
export type Full = Head & { left_out?: (Said & { trip: string; code: string })[] | null; plan?: Proposal; changes?: Moved[]; outside?: string[]; steps?: { n: number; ask: Ask[] }[]; progress?: Progress | null; applied?: { id: string } | null; over?: boolean; gone?: boolean; minute?: number | null; usable?: { ok: boolean; code?: "over" | "changed" | "too_late" | "gone" } & Partial<Said> };

const sep = (l: string) => (l === "ar" ? "، " : ", ");
/** Why a trip could not be part of the proposal at all, as one line for all of its kind. */
const WHY: Record<string, [string, string]> = {
  too_many: ["More people than one vehicle takes. Divide the trip.", "عدد الأشخاص أكبر من سعة سيارة واحدة. قسّم الرحلة."],
  no_riders: ["The number of people is not written", "عدد الأشخاص غير مكتوب"],
};
/** The names of the sites a plan is about; the sites come one after another, the way they are read. */
export const sitesText = (ids: string[] | null | undefined, refs: Refs, lang: string) => { const got = refs.sites.filter((s) => !ids?.length || ids.includes(s.id)).map((s) => s.name); return got.length < 3 ? got.join(lang === "ar" ? " و" : " and ") : got.join(sep(lang)); };
export const said = (x: Said, lang: string) => (lang === "ar" ? x.ar : x.en);
export const hoursN = (min: number, lang: string) => { const h = Math.round(min / 6) / 10; return Number.isInteger(h) ? plural(h, lang, ["hour", "hours"], ["ساعة واحدة", "ساعتان", "ساعات", "ساعة"]) : `${num(h, lang, 1)} ${lang === "ar" ? "ساعة" : "hours"}`; };

/* -------------------------------------------------------------- drivers' days --- */
export type Person = { id: string; name: string; bus: string | null; duties: Duty[]; from: number; to: number; n: number };
const endOf = (d: Duty) => Math.max(...d.trips.map((t) => t.end_min));
export function peopleOf(p: Proposal, refs: Refs): Person[] {
  const by = new Map<string, Duty[]>();
  for (const d of p.duties) if (d.trips.length) by.set(d.driver, [...(by.get(d.driver) ?? []), d]);
  return [...by].map(([id, ds]) => {
    const duties = ds.sort((a, b) => a.start_min - b.start_min);
    return { id, name: refs.driver.get(id)?.name ?? "–", bus: duties.find((d) => d.bus)?.bus ?? null, duties, from: duties[0].trips[0].start_min, to: Math.max(...duties.map(endOf)), n: duties.reduce((n, d) => n + d.trips.length, 0) };
  }).sort((a, b) => a.from - b.from || b.n - a.n);
}

export const dayOf = (p: Proposal, refs: Refs, id: string) => peopleOf(p, refs).find((x) => x.id === id);

/** When they work. A night driver has the end of one night and the start of the next: two spans, not one of 22 hours. */
export const spans = (d: Person, tx: (e: string, a: string) => string, lang: string) =>
  d.duties.map((x) => tx(`${clock(x.trips[0].start_min, "en")} to ${clock(endOf(x), "en")}`, `${clock(x.trips[0].start_min, lang)} إلى ${clock(endOf(x), lang)}`)).join(tx(", then ", "، ثم "));

/** What a person's own choices break, driver by driver: the plan never hides it. */
export function brokenOf(p: Proposal, refs: Refs, tx: (e: string, a: string) => string, lang: string): { driver: string; text: string }[] {
  const by = new Map<string, string[]>();
  for (const n of [...p.check.problems, ...p.check.notes.filter((n) => n.locked && n.code !== "long_day")]) {
    if (!n.driver) continue;
    const by_ = n.code === "start_window" ? n.facts?.minutes ?? 0 : 0;
    if (by_ < 0 && by_ > -15) continue;                       // a few minutes early hurts nobody
    const late = by_ > 0 ? tx(`leaves ${minutes(by_, "en")} late`, `يتأخر ${minutes(by_, lang)}`) : by_ < 0 ? tx(`leaves ${minutes(-by_, "en")} early`, `يتحرك مبكرًا ${minutes(-by_, lang)}`) : said(n, lang);
    if (!by.get(n.driver)?.includes(late)) by.set(n.driver, [...(by.get(n.driver) ?? []), late]);
  }
  return [...by].map(([driver, t]) => ({ driver, text: `${refs.driver.get(driver)?.name ?? "–"}: ${t.slice(0, 2).join(sep(lang))}` }));
}

/** The one thing about a day that the person approving may not want. The rest is inside the day. */
function flag(d: Person, p: Proposal, refs: Refs, tx: (e: string, a: string) => string, lang: string): { text: string; bad?: boolean } | null {
  const has = (c: string) => p.warnings.some((w) => w.driver === d.id && w.code === c), longest = Math.max(...d.duties.map((x) => x.length_min));
  const own = brokenOf(p, refs, tx, lang).find((b) => b.driver === d.id);
  return own && !has("locks_conflict") ? { text: own.text.slice(own.text.indexOf(":") + 2), bad: true } : has("locks_conflict") ? { text: tx("Two of their trips clash", "رحلتان له متعارضتان"), bad: true }
    : has("long_day") ? { text: tx(`A day of ${hoursN(longest, "en")}`, `يوم طوله ${hoursN(longest, lang)}`) }
      : has("handover_far") ? { text: tx("The bus is handed over far away", `مكان تسليم ${fleet(refs).the} بعيد`) } : null;
}

/** live: who works that day, while the plan is still being made: a row for each from the start, in the order of the first plan until it is done. */
export function Days({ p, refs, rowOf, old, live, onOpen }: { p: Proposal; refs: Refs; rowOf: (id: string) => Row | undefined; old?: Set<string>; live?: string[]; onOpen: (driver: string) => void }) {
  const { tx, lang } = useT();
  const [q, setQ] = useState("");
  const stay = useRef<string[]>([]), planned = useRef(false), soft = useRef(false), last = useRef<{ p: Proposal; was: Proposal | null }>({ p, was: null });
  if (live) soft.current = true;
  if (last.current.p !== p) last.current = { p, was: last.current.p };
  const all = useMemo(() => {
    const got = peopleOf(p, refs);
    if (!live) return got;
    const by = new Map(got.map((d) => [d.id, d]));
    if (got.length && !planned.current) { planned.current = true; stay.current = got.map((d) => d.id); }       // the order of the first plan is nearly that of the last
    stay.current = [...stay.current, ...[...live, ...got.map((d) => d.id)].filter((id, i, a) => a.indexOf(id) === i && !stay.current.includes(id))];
    return stay.current.map((id): Person => by.get(id) ?? { id, name: refs.driver.get(id)?.name ?? "–", bus: refs.own(id), duties: [], from: 0, to: 0, n: 0 });
  }, [p, refs, live]);
  // a trip that has just gone to somebody else fades where it was
  const gone = useMemo(() => {
    const out = new Map<string, Leg[]>(), was = live ? last.current.was : null, now = new Set(p.duties.flatMap((d) => d.trips.map((t) => `${d.driver}|${t.trip}`)));
    for (const d of was?.duties ?? []) for (const t of d.trips) if (!now.has(`${d.driver}|${t.trip}`)) out.set(d.driver, [...(out.get(d.driver) ?? []), t]);
    return out;
  }, [p, live]);
  const seen = useMemo(() => { const s = fold(q); return !s ? all : all.filter((d) => match(fold(`${d.name} ${refs.bus.get(d.bus ?? "")?.no ?? ""}`), s) > 0); }, [all, q, refs]);
  const busy = all.filter((d) => d.n > 0), empty = !busy.length, night = refs.raw.settings.sheet?.cutoff_min ?? 180;
  const lo = empty ? night : Math.floor(Math.min(...busy.map((d) => d.from)) / 60) * 60, hi = empty ? night + 1440 : Math.ceil(Math.max(...busy.map((d) => d.to)) / 60) * 60, w = Math.max(60, hi - lo);
  const box = useGlide(seen.map((d) => d.id).join(), soft.current && !q), first = useRef(true);
  const fill = !!live && first.current;                       // the first trips come in from morning to night, the later ones as they are found
  if (live && !empty && last.current.was?.duties.length) first.current = false;
  const at = (m: number) => `${((m - lo) / w) * 100}%`;
  const ticks = Array.from({ length: 13 }, (_, i) => i * 180).filter((m) => m >= lo && m <= hi);
  if (!all.length) return <p className="py-8 text-muted">{tx("No driver has a trip in this proposal.", "لا توجد رحلات لأي سائق في هذا التوزيع.")}</p>;
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-3 text-[13px] text-muted">
        {all.length > 12 && <SearchBox value={q} onChange={setQ} placeholder={tx("Driver or bus", `سائق أو ${fleet(refs).bus}`)} className="w-full sm:w-[240px]" />}
        <span className="inline-flex items-center gap-2"><i className="tr-key is-in" />{tx("Arrival", "حضور")}</span>
        <span className="inline-flex items-center gap-2"><i className="tr-key is-out" />{tx("Departure", "انصراف")}</span>
        <span className="inline-flex items-center gap-2"><i className="tr-key is-drive" />{tx("Driving empty", "طريق بلا ركاب")}</span>
        {p.duties.some((d) => d.trips.some((t) => t.hand)) && <span className="inline-flex items-center gap-2"><i className="tr-key is-in is-hand" />{tx("Fixed by hand", "مثبتة يدويًا")}</span>}
      </div>
      <div ref={box} className={cx("tr-days", soft.current && "is-soft", live && "is-live")}>
        <div className="tr-dayrow is-head" aria-hidden><span /><span className="strip">{ticks.map((m) => <i key={m} className="tick" style={{ insetInlineStart: at(m) }}><b>{clock(m, lang).replace(/[:٫][0٠]{2}/, "")}</b></i>)}</span></div>
        {seen.map((d) => {
          const fl = flag(d, p, refs, tx, lang);
          return (
            <button key={d.id} data-who={d.id} type="button" className="tr-dayrow" disabled={!!live} onClick={() => onOpen(d.id)}>
              <span className="who min-w-0">
                <span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{d.name}</bdi><Plate n={refs.bus.get(d.bus ?? "")?.no} /></span>
                <span className="block truncate text-[13px] text-muted">{!d.n ? tx("No trips yet", "بلا رحلات بعد") : d.duties.length > 1 ? tx(`Two shifts, ${tripsN(d.n, "en")}`, `ورديتان، ${tripsN(d.n, lang)}`) : <>{tripsN(d.n, lang)}{sep(lang)}{spans(d, tx, lang)}</>}</span>
                {fl && <span className={cx("block truncate text-[13px]", fl.bad ? "text-bad" : "text-warn")}>{fl.text}</span>}
                {old?.has(d.id) && <span className="block truncate text-[13px] text-warn">{tx("The message has changed", "تغيّرت رسالته")}</span>}
              </span>
              <span className="strip" aria-hidden>
                {ticks.map((m) => <i key={m} className="tick" style={{ insetInlineStart: at(m) }} />)}
                {(gone.get(d.id) ?? []).map((t) => <i key={`-${t.trip}`} className={cx("trip is-gone", rowOf(t.trip)?.direction === "out" ? "is-out" : "is-in")} style={{ insetInlineStart: at(t.start_min), width: `${((t.end_min - t.start_min) / w) * 100}%` }} />)}
                {d.duties.flatMap((x) => x.trips.map((t, i) => (
                  <span key={t.trip}>
                    {i > 0 && t.drive_min > 1 && <i className="drive" style={{ insetInlineStart: at(x.trips[i - 1].end_min), width: `${(t.drive_min / w) * 100}%` }} />}
                    <i className={cx("trip", rowOf(t.trip)?.direction === "out" ? "is-out" : "is-in", t.hand && "is-hand")} style={{ insetInlineStart: at(t.start_min), width: `${((t.end_min - t.start_min) / w) * 100}%`, ...(live ? { animationDelay: `${fill ? Math.round(((t.start_min - lo) / w) * 1400) : 150}ms` } : {}) }} />
                  </span>)))}
              </span>
            </button>);
        })}
      </div>
      {!seen.length && <p className="py-8 text-muted">{tx("No driver matches.", "لا يوجد سائق مطابق.")}</p>}
    </>
  );
}

/** One driver's day, trip after trip, with what lies between them. A trip opens on its own page of the same panel. */
/** The stations of the day's trips, and how a trip is given the time they need (when the day may be changed). */
export type DayStops = { of: Record<string, TripStops> | undefined; onFit?: (trip: string, s: { depart_min: number; duration_min: number }) => void };

export function DayBody({ d, p, refs, rowOf, onTrip, stops }: { d: Person; p: Proposal; refs: Refs; rowOf: (id: string) => Row | undefined; onTrip: (trip: string) => void; stops?: DayStops }) {
  const { tx, lang } = useT();
  const id = d.id, notes = p.warnings.filter((w) => w.driver === id && w.code !== "locks_conflict"), clash = p.check.problems.filter((q) => q.driver === id), chosen = new Map(p.check.notes.filter((n) => n.locked && n.code !== "long_day").flatMap((n) => (n.trips ?? []).map((t) => [t, n] as const)));
  const km = d.duties.reduce((n, x) => n + x.empty_km, 0), wait = d.duties.reduce((n, x) => n + x.waiting_min, 0);
  return (
    <>
      {clash.length > 0 && <p className="note note-bad mb-4">{tx("Some of these trips clash. Open one to give it to someone else.", "بعض هذه الرحلات متعارضة. افتح إحداها لتعطيها لسائق آخر.")}</p>}
      {notes.length > 0 && <ul className="mb-5 space-y-1.5 text-[13.5px]">{notes.map((n, i) => <li key={i} className={n.code === "long_stretch" ? "text-body" : "text-warn"}>{said(n, lang)}</li>)}</ul>}
      {d.duties.map((x, k) => (
        <section key={x.window} className={k ? "mt-7" : ""}>
          {d.duties.length > 1 && <h3 className="t-sec mb-3">{k === 0 ? tx("The end of last night", "نهاية ليلة أمس") : tx("Tonight", "الليلة")}</h3>}
          <ol className="tr-chain">
            {x.leave_home_km != null && <li><p className="gap is-home"><Ic n="home" size={14} />{x.leave_home_km < 1 ? tx("Starts where the bus sleeps", `يبدأ من ${fleet(refs).sleeps}`) : tx(`${num(x.leave_home_km, "en")} km from where the bus sleeps`, `${num(x.leave_home_km, lang)} كم من ${fleet(refs).sleeps}`)}</p></li>}
            {x.trips.map((t, i) => {
              const r = rowOf(t.trip), n = chosen.get(t.trip), late = n?.code === "start_window" && n.facts.minutes > 0 ? n.facts.minutes : 0;
              const hit = clash.find((q) => q.trips?.[q.trips.length - 1] === t.trip), f = hit?.facts, its = stops?.of?.[t.trip];
              return (
                <li key={t.trip}>
                  {i > 0 && (!clash.length || t.drive_min >= 1 || t.wait_min >= 1) && !hit && <p className="gap">{[t.drive_min >= 1 && tx(`${minutes(t.drive_min, "en")} drive`, `${minutes(t.drive_min, lang)} طريق`), t.wait_min >= 1 && tx(`${minutes(t.wait_min, "en")} wait`, `${minutes(t.wait_min, lang)} انتظار`)].filter(Boolean).join(sep(lang)) || tx("Starts from the same place", "تبدأ من المكان نفسه")}
                    {t.spare_min !== null && t.spare_min < 10 && `${sep(lang)}${t.spare_min < 1 ? tx("just in time", "يصل في موعدها تمامًا") : tx(`${minutes(t.spare_min, "en")} to spare`, `يصل قبلها بنحو ${after(minutes(t.spare_min, lang))}`)}`}</p>}
                  {i > 0 && !hit && clash.length > 0 && t.drive_min < 1 && t.wait_min < 1 && <p className="h-5" />}
                  {hit && <p className="pb-2 pt-2 text-[13px] text-bad">{f?.needs && f.has != null ? tx(`Needs ${minutes(f.needs, "en")} to get there and has ${minutes(f.has, "en")}`, `يحتاج ${minutes(f.needs, lang)} ليصل إليها ولديه ${minutes(f.has, lang)}`) : said(hit, lang)}</p>}
                  <button type="button" disabled={!r} onClick={() => onTrip(t.trip)} className={cx("stop", r?.direction === "out" ? "is-out" : "is-in")}>
                    <span className="time tnum">{clock(t.start_min, lang)}</span>
                    <span className="min-w-0 flex-1"><span className="block font-medium text-fg">{r ? refs.nameOf(r) : tx("A trip that is no longer in the plan", "رحلة لم تعد في الخطة")}</span>
                      {r && <span className="block text-[13px] text-muted">{r.shift_min != null ? tx(`${r.direction === "in" ? "Arrival" : "Departure"} ${clock(r.shift_min, "en")}`, `${r.direction === "in" ? "حضور" : "انصراف"} ${clock(r.shift_min, lang)}`) : dirWord(r.direction, tx)}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}{sep(lang)}{tx(`ends ${clock(t.end_min, "en")}`, `تنتهي ${clock(t.end_min, lang)}`)}</span>}
                      {late > 0 ? <span className="block text-[13px] text-warn">{tx(`Someone set this time: ${minutes(late, "en")} too late`, `اختار شخص هذا الموعد، وهو متأخر ${minutes(late, lang)}`)}</span> : n ? <span className="block text-[13px] text-warn">{said(n, lang)}</span> : t.hand ? <span className="block text-[13px] text-muted"><Ic n="lock" size={12} className="me-1 inline-block align-[-1px]" />{tx("Fixed by hand", "مثبتة يدويًا")}</span> : t.locked && <span className="block text-[13px] text-muted">{tx("Was already theirs", "كانت له من قبل")}</span>}
                    </span>
                    {r && <Ic n="next" size={15} flip className="mt-1 shrink-0 text-faint" />}
                  </button>
                  {r && its && <div className="mb-2 mt-1 border-s-2 border-line ps-3"><StopList t={its} r={r} refs={refs} add={Math.round(t.start_min - r.depart_min)} onFit={stops?.onFit && ((s) => stops.onFit!(t.trip, s))} /></div>}
                </li>);
            })}
            {x.back_home_km != null && <li><p className="gap is-home"><Ic n="home" size={14} />{x.back_home_km < 1 ? tx("Ends where the bus sleeps", `ينتهي عند ${fleet(refs).sleeps}`) : tx(`${num(x.back_home_km, "en")} km back to where it sleeps`, `${num(x.back_home_km, lang)} كم إلى ${fleet(refs).sleeps}`)}</p></li>}
          </ol>
        </section>))}
      {!clash.length && <p className="mt-6 border-t border-line pt-3.5 text-[13.5px] text-muted">{tx(`${num(km, "en")} km without passengers`, `${num(km, lang)} كم بلا ركاب`)}{wait >= 1 ? `${sep(lang)}${tx(`${num(wait / 60, "en", 1)} h of waiting`, `انتظار ${after(hoursN(wait, lang))}`)}` : ""}</p>}
    </>
  );
}

/* ------------------------------------------------------- trips without a driver --- */
export function OpenTrips({ x, p, refs, rowOf, day, onTrip, onOutside, onNamed, busy }: { x: Full; p: Proposal; refs: Refs; rowOf: (id: string) => Row | undefined; day: string; onTrip: (trip: string) => void; onOutside?: (trips: string[]) => void; onNamed?: () => Promise<void>; busy?: boolean }) {
  const { tx, lang } = useT();
  const numbered = p.external.vehicles.some((c) => c.n != null);                // the plan is in the day: its outside vehicles wait for a name
  const [by, setBy] = useState<"hour" | "car">(numbered ? "car" : "hour");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const hours = useMemo(() => {
    const m = new Map<number, { u: Proposal["uncovered"][number]; r: Row }[]>();
    for (const u of p.uncovered) { const r = rowOf(u.trip); if (r) { const h = r.shift_min ?? Math.floor(r.depart_min / 60) * 60; m.set(h, [...(m.get(h) ?? []), { u, r }]); } }
    return [...m].sort((a, b) => a[0] - b[0]);
  }, [p, rowOf]);
  const fix = [...(x.left_out ?? []).reduce((m, o) => m.set(o.code, [...(m.get(o.code) ?? []), o]), new Map<string, NonNullable<Full["left_out"]>>())];
  const inCar = new Set(numbered ? p.external.vehicles.flatMap((c) => c.trips.map((t) => t.trip)) : []);
  const agreed = (x.outside ?? []).filter((id) => !inCar.has(id)).map((id) => rowOf(id)).filter((r): r is Row => !!r).sort((a, b) => a.depart_min - b.depart_min);
  if (!p.uncovered.length && !fix.length && !agreed.length && !numbered) return <p className="py-8 text-muted">{tx("Every trip has a driver.", "لكل رحلة سائق.")}</p>;
  const few = p.uncovered.length <= 25, cars = p.external.vehicles;
  const Head = ({ k, big, children, side }: { k: string; big: string; children: React.ReactNode; side?: React.ReactNode }) => (
    <button type="button" className="flex min-h-[54px] w-full items-center gap-x-4 text-start hover:bg-hover" aria-expanded={open[k] ?? few} onClick={() => setOpen((o) => ({ ...o, [k]: !(o[k] ?? few) }))}>
      <span className="w-[104px] shrink-0 text-[15px] font-semibold tnum text-fg">{big}</span><span className="min-w-0 flex-1 truncate text-[14px] text-body">{children}</span>{side}
      <Ic n="chevron" size={16} className={cx("shrink-0 text-muted transition-transform", (open[k] ?? few) && "rotate-180")} />
    </button>);
  const dirs = (rs: Row[]) => (["in", "out"] as Dir[]).map((d) => [d, rs.filter((r) => r.direction === d).length] as const).filter(([, n]) => n > 0)
    .map(([d, n], _i, all) => all.length === 1 ? (d === "in" ? tx(n === 1 ? "an arrival" : "all arrivals", "حضور") : tx(n === 1 ? "a departure" : "all departures", "انصراف")) : (d === "in" ? tx(`${num(n, "en")} arrival${n === 1 ? "" : "s"}`, `${num(n, lang)} حضور`) : tx(`${num(n, "en")} departure${n === 1 ? "" : "s"}`, `${num(n, lang)} انصراف`))).join(sep(lang));
  const what = (r: Row) => <span className="text-[13px] text-muted">{r.direction === "in" ? tx("arrival", "حضور") : tx("departure", "انصراف")}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}</span>;
  return (
    <>
      {agreed.length > 0 && <details className="tr-more mb-8"><summary><span className="t-sec">{tx("Covered from outside", "تغطيها سيارات من الخارج")}</span><span className="text-[13.5px] text-muted tnum">{num(agreed.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
        <ul className="in">{agreed.map((r) => <li key={r.id}><button type="button" className="tr-item w-full text-start hover:bg-hover" onClick={() => onTrip(r.id)}><span className="w-[76px] shrink-0 tnum text-body">{clock(r.shift_min ?? r.depart_min, lang)}</span><span className="min-w-0 flex-1 truncate font-medium text-fg">{refs.nameOf(r)}</span>{what(r)}</button></li>)}</ul></details>}
      {fix.length > 0 && <div className="mb-9">
        <h2 className="t-sec mb-2">{tx("Need a change first", "تحتاج تعديلًا أولًا")}</h2>
        <div className="border-b border-line">{fix.map(([code, xs]) => (
          <section key={code} className="border-t border-line">
            <button type="button" className="flex min-h-[54px] w-full items-center gap-x-4 text-start hover:bg-hover" aria-expanded={!!open[`f${code}`]} onClick={() => setOpen((o) => ({ ...o, [`f${code}`]: !o[`f${code}`] }))}>
              <span className="min-w-0 flex-1 text-[14px] text-fg">{WHY[code] ? tx(...WHY[code]) : said(xs[0], lang)}</span><span className="shrink-0 text-[14px] text-muted">{tripsN(xs.length, lang)}</span>
              <Ic n="chevron" size={16} className={cx("shrink-0 text-muted transition-transform", open[`f${code}`] && "rotate-180")} />
            </button>
            {open[`f${code}`] && <ul className="pb-3">{xs.map(({ trip }) => { const r = rowOf(trip); return (
              <li key={trip} className="tr-open flex flex-wrap items-center gap-x-3"><span className="w-[76px] tnum text-body">{clock(r?.shift_min ?? r?.depart_min, lang)}</span><span className="font-medium text-fg">{refs.nameOf(r) || "–"}</span>{r && <span className="text-[13px] text-muted">{r.direction === "in" ? tx("arrival", "حضور") : tx("departure", "انصراف")}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}</span>}
                {r && <Link className="btn btn-quiet btn-sm ms-auto" href={`/transport/plan?day=${day}&q=${encodeURIComponent(refs.nameOf(r))}`}>{tx("Change it", "عدّلها")}</Link>}</li>); })}</ul>}
          </section>))}</div>
        {p.uncovered.length > 0 && <h2 className="t-sec mb-2 mt-9">{tx("No driver can take them", "لا يوجد سائق يلحقها")}</h2>}
      </div>}
      {cars.length > 0 && <div className="mb-3"><Segmented value={by} onChange={setBy} label={tx("Show", "العرض")} options={[{ value: "hour", label: tx("By hour", "حسب الساعة") }, { value: "car", label: tx("By outside vehicle", "حسب السيارة الخارجية") }]} /></div>}
      {by === "car" && !numbered && <p className="mb-3 max-w-[64ch] text-[13.5px] text-muted">{tx("How these trips fit into the fewest hired vehicles we found. Each block is one vehicle's day.", "أقل عدد وجدناه من السيارات المستأجرة لهذه الرحلات. كل مجموعة هي يوم سيارة واحدة.")}</p>}
      {by === "car" && numbered ? <Outsiders cars={cars} refs={refs} rowOf={rowOf} day={day} can={!!onNamed} onTrip={onTrip} onDone={onNamed ?? (async () => undefined)} /> : <div className="border-b border-line">
        {by === "hour" ? hours.map(([h, xs]) => (
          <section key={h} className="border-t border-line">
            <Head k={`h${h}`} big={clock(h, lang)}>{tripsN(xs.length, lang)}<span className="text-muted">{sep(lang)}{dirs(xs.map((x) => x.r))}{h >= 1440 ? `${sep(lang)}${tx("after midnight", "بعد منتصف الليل")}` : ""}</span></Head>
            {(open[`h${h}`] ?? few) && <ul className="pb-3">{xs.sort((a, b) => a.r.direction.localeCompare(b.r.direction) || refs.nameOf(a.r).localeCompare(refs.nameOf(b.r), "ar")).map(({ u, r }) => (
              <li key={u.trip}><button type="button" className="tr-open block w-full text-start hover:bg-hover" onClick={() => onTrip(u.trip)}><span className="flex flex-wrap items-baseline gap-x-3"><span className="font-medium text-fg">{refs.nameOf(r)}</span>{what(r)}</span>
                <span className="block text-[13.5px] text-muted">{said(u.why, lang)}</span>{u.suggestion && <span className="block text-[13.5px] text-body">{said(u.suggestion.why, lang)}</span>}</button></li>))}</ul>}
          </section>)) : cars.map((c, i) => {
          const n = cars.slice(0, i + 1).filter((x) => x.kind === c.kind).length;
          return (
            <section key={i} className="border-t border-line">
              <Head k={`c${i}`} big={c.kind === "bus" ? tx(`Bus ${n}`, `${fleet(refs).bus} ${num(n, lang)}`) : tx(`Car ${n}`, `${fleet(refs).car} ${num(n, lang)}`)}>{tripsN(c.trips.length, lang)}<span className="text-muted">{sep(lang)}{tx(`${clock(c.start_min, "en")} to ${clock(c.end_min, "en")}`, `${clock(c.start_min, lang)} إلى ${clock(c.end_min, lang)}`)}</span></Head>
              {(open[`c${i}`] ?? few) && <ul className="pb-3">{c.trips.map((t) => { const r = rowOf(t.trip); return (
                <li key={t.trip} className="tr-open flex flex-wrap items-baseline gap-x-3"><span className="w-[76px] tnum text-body">{clock(t.start_min, lang)}</span><span className="font-medium text-fg">{refs.nameOf(r)}</span>{r && <span className="text-[13px] text-muted">{r.direction === "in" ? tx("arrival", "حضور") : tx("departure", "انصراف")} {clock(r.shift_min, lang)}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}</span>}</li>); })}
                {onOutside && <li className="tr-open !border-t-0 pt-2"><button type="button" className="btn btn-line btn-sm" disabled={busy} onClick={() => onOutside(c.trips.map((t) => t.trip))}>{c.trips.length === 1 ? tx("Mark it as covered", "اجعلها مغطاة من الخارج") : tx("Mark them as covered", "اجعلها كلها مغطاة من الخارج")}</button></li>}</ul>}
            </section>);
        })}
      </div>}
      {onOutside && !numbered && p.uncovered.length > 1 && <button type="button" className="btn btn-line mt-5" disabled={busy} onClick={() => onOutside(p.uncovered.map((u) => u.trip))}>{busy ? tx("Working…", "جارٍ التنفيذ…") : tx(`All ${num(p.uncovered.length, "en")} are covered from outside`, `كل الباقي من الخارج (${num(p.uncovered.length, lang)})`)}</button>}
    </>
  );
}

/* ----------------------------------------------- what the proposal does not hold --- */
export function LeftOut({ p, by, refs, rowOf }: { p: Proposal; by: string[]; refs: Refs; rowOf: (id: string) => Row | undefined }) {
  const { tx, lang } = useT();
  const list = [...p.reserved.map((id) => ({ id, why: tx("Its zone is reserved for others", "منطقتها محجوزة لجهة أخرى") })), ...p.outside.filter((id) => !by.includes(id)).map((id) => ({ id, why: tx("Stays with its driver, whose hours or bus are not written", `تبقى مع سائقها، لأن ساعاته أو ${fleet(refs).his} غير مكتوبة`) }))];
  if (!list.length) return null;
  return (
    <details className="tr-more">
      <summary><span className="t-sec">{tx("Trips left as they are", "رحلات تركناها كما هي")}</span><span className="text-[13.5px] text-muted tnum">{num(list.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <ul className="in">{list.map(({ id, why }) => { const r = rowOf(id); return <li key={id} className="tr-item"><span className="min-w-0 flex-1"><span className="block text-fg">{refs.nameOf(r) || "–"}</span><span className="block text-[13px] text-muted">{why}</span></span>{r && <span className="shrink-0 text-[13.5px] text-muted">{hourText(r.shift_min ?? r.depart_min, tx, lang)}</span>}</li>; })}</ul>
    </details>
  );
}

export function Idle({ p, refs, can, onPerson }: { p: Proposal; refs: Refs; can: boolean; onPerson: (id: string) => void }) {
  const { tx, lang } = useT();
  if (!p.idle.length) return null;
  return (
    <details className="tr-more scroll-mt-4" id="idle">
      <summary><span className="t-sec">{tx("Drivers without trips", "سائقون بلا رحلات")}</span><span className="text-[13.5px] text-muted tnum">{num(p.idle.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
      <ul className="in">{[...p.idle].sort((a, b) => Number(noHours(refs, b.driver)) - Number(noHours(refs, a.driver))).map((d) => { const none = noHours(refs, d.driver); return (
        <li key={d.driver} className="tr-item"><span className="min-w-0 flex-1"><button type="button" className="block max-w-full truncate text-start text-fg hover:underline" onClick={() => onPerson(d.driver)}><bdi>{refs.driver.get(d.driver)?.name ?? "–"}</bdi></button>
          <span className="block text-[13px] text-muted">{none ? tx("Working hours are not written", "ساعات عمله غير مكتوبة") : said(d, lang)}</span></span>
          {none && can && <button className="btn btn-line btn-sm" onClick={() => onPerson(d.driver)}>{tx("Write the hours", "اكتب ساعاته")}</button>}</li>); })}</ul>
    </details>
  );
}
export const noHours = (refs: Refs, id: string) => { const d = refs.driver.get(id); return !!d && d.status === "active" && (d.work_start_min == null || d.work_end_min == null); };

/** "27 buses and 6 cars" */
export function hiredText(s: { external_buses: number; external_cars: number }, tx: (e: string, a: string) => string, lang: string, refs: Refs): string {
  const b = s.external_buses, c = s.external_cars;
  return [b > 0 && after(vansN(b, lang, refs)), c > 0 && after(privateN(c, lang, refs))].filter(Boolean).join(tx(" and ", " و"));
}
