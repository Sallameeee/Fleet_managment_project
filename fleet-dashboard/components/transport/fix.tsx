"use client";

// Correcting the drivers' days by hand: give a trip to another driver, hand it
// to a vehicle from outside, leave it, or say that a driver or a bus is off or
// late. It works the same way on a proposal and on the day that was made from
// one. When a correction moves other people's trips, it is shown before it is
// made. The page around it (views/transport/dispatch.tsx) does the writing.

import { useEffect, useMemo, useState } from "react";
import { Bus as Plate, Drawer, Ic, Menu, Segmented, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { api, clock, fromInput, toInput, type Refs, type Row } from "@/lib/transport";
import { DayBody, dayOf, hiredText, hoursN, said, spans, type DayStops, type Duty, type Full, type Leg, type Note, type Said, type Sum } from "./dispatch";
import { useGet } from "./store";
import { agree, fleet, minutes, peopleN, tripsN } from "./words";

export type Ask = { kind: "driver_absent" | "bus_broken" | "driver_late" | "trip_given" | "trip_open" | "trip_free"; driver?: string | null; bus?: string; trip?: string; minutes?: number; from_min?: number; keep?: boolean };
type Spot = { driver: string; start_min: number } | null;
type Move = Said & { trip: string; kind: "driver" | "added" | "time" | "outside" | "reserved" | "open" | "removed"; from: Spot; to: Spot; suggestion?: { driver: string; start_min: number; why: Said } | null };
export type Answer = { id?: string | null; moves: Move[]; notes: Note[]; problems: Note[]; summary: Sum; difference: Record<string, number> };
/** What the page does for the parts here: only look at a correction, or make it. */
export type Fix = { path: string; can: boolean; busy: boolean; look: (a: Ask[]) => Promise<Answer>; say: (a: Ask[], ok: string) => Promise<boolean> };
/** What the panel beside the page shows: a driver's day, one trip, or someone who is off. */
export type At = { driver: string; off?: "driver_absent" | "bus_broken" | "driver_late" } | { trip: string; of?: string };
type Rows = (id: string) => Row | undefined;
type Tx = (e: string, a: string) => string;
const sep = (l: string) => (l === "ar" ? "، " : ", ");

/** One correction in a few words, for the list of what was changed by hand. */
export function askText(a: Ask, refs: Refs, rowOf: Rows, tx: Tx, lang: string): string {
  const who = refs.driver.get(a.driver ?? "")?.name ?? tx("a driver", "سائق"), r = rowOf(a.trip ?? ""), trip = r ? refs.nameOf(r) : tx("a trip", "رحلة");
  const from = a.from_min != null ? tx(` from ${clock(a.from_min, "en")}`, ` من ${clock(a.from_min, lang)}`) : "";
  switch (a.kind) {
    case "driver_absent": return tx(`${who} is excused${from}`, `اعتذار ${who}${from}`);
    case "bus_broken": return tx(`Bus ${refs.bus.get(a.bus ?? "")?.no ?? ""} is broken${from}`, `عطل ${fleet(refs).bus} ${refs.bus.get(a.bus ?? "")?.no ?? ""}${from}`);
    case "driver_late": return tx(`${who} is ${minutes(a.minutes ?? 0, "en")} late`, `تأخر ${who} ${minutes(a.minutes ?? 0, lang)}`);
    case "trip_open": return tx(`${trip} left without a driver`, `${trip} بلا سائق`);
    case "trip_free": return tx(`${trip} back to the system`, `${trip} يختار لها النظام`);
    default: return a.driver ? tx(`${trip} to ${who}`, `${trip} إلى ${who}`) : tx(`${trip} from outside`, `${trip} من الخارج`);
  }
}

/** A trip in one line: its hour, its zone, and what is said about it. */
function Line({ r, refs, at, children, tone }: { r?: Row; refs: Refs; at?: number; children: React.ReactNode; tone?: string }) {
  const { lang } = useT();
  return <li className="flex gap-3 border-t border-line py-2.5 text-[14px] first:border-t-0"><span className="w-[72px] shrink-0 tnum text-body">{clock(at ?? r?.depart_min, lang)}</span><span className="min-w-0 flex-1"><span className="block font-medium text-fg">{refs.nameOf(r) || "–"}</span><span className={cx("block text-[13.5px]", tone ?? "text-muted")}>{children}</span></span></li>;
}

/** What a correction would do, before it is made: whose trips move, what is left open, what breaks. */
export function Outcome({ a, was, refs, rowOf, breaks, skip }: { a: Answer; was: Sum; refs: Refs; rowOf: Rows; breaks?: string[]; skip?: string }) {
  const { tx, lang } = useT();
  const name = (s: Spot) => refs.driver.get(s?.driver ?? "")?.name ?? "–";
  const rest = a.moves.filter((m) => m.trip !== skip), given = rest.filter((m) => m.kind === "driver" || m.kind === "added"), open = rest.filter((m) => m.kind === "open"), time = rest.filter((m) => m.kind === "time"), out = rest.filter((m) => m.kind === "outside");
  const told = new Set([skip, ...time.map((m) => m.trip)]);                              // a trip that leaves late already says so in its own line
  const bad = [...new Set([...(breaks ?? []), ...a.problems.map((p) => said(p, lang)), ...a.notes.filter((n) => n.code !== "long_day" && !(n.code === "start_window" && n.trips?.every((t) => told.has(t)))).map((n) => said(n, lang))])];
  const s = a.summary, hired = (x: Sum) => hiredText(x, tx, lang, refs) || tx("none", "لا شيء");
  const Part = ({ title, children }: { title: string; children: React.ReactNode }) => <section className="mt-6"><h3 className="t-sec mb-1">{title}</h3><ul>{children}</ul></section>;
  return (
    <>
      {bad.length > 0 && <div className="note note-warn mb-5"><ul className="space-y-1.5">{bad.slice(0, 5).map((t) => <li key={t}>{t}</li>)}</ul></div>}
      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-[14px]">
        <dt className="text-muted">{tx("Trips with a driver", "رحلات لها سائق")}</dt><dd className="text-fg tnum">{num(s.covered, lang)}{s.covered !== was.covered && <span className="text-muted">{tx(`, was ${num(was.covered, "en")}`, `، وكانت ${num(was.covered, lang)}`)}</span>}</dd>
        <dt className="text-muted">{tx("Needed from outside", "المطلوب من الخارج")}</dt><dd className="text-fg tnum">{hired(s)}{hired(s) !== hired(was) && <span className="text-muted">{tx(`, was ${hired(was)}`, `، وكان ${hired(was)}`)}</span>}</dd>
        {hoursN(s.longest_day_min, lang) !== hoursN(was.longest_day_min, lang) && <><dt className="text-muted">{tx("Longest day", "أطول يوم")}</dt><dd className="text-fg tnum">{hoursN(s.longest_day_min, lang)}<span className="text-muted">{tx(`, was ${hoursN(was.longest_day_min, "en")}`, `، وكان ${hoursN(was.longest_day_min, lang)}`)}</span></dd></>}
      </dl>
      {open.length > 0 && <Part title={tx(`Left without a driver: ${num(open.length, "en")}`, `تبقى بلا سائق: ${num(open.length, lang)}`)}>{open.map((m) => <Line key={m.trip} r={rowOf(m.trip)} refs={refs} at={m.from?.start_min}>{said(m, lang)}{m.suggestion && <span className="block text-body">{said(m.suggestion.why, lang)}</span>}</Line>)}</Part>}
      {given.length > 0 && <Part title={tx(`Move to another driver: ${num(given.length, "en")}`, `تنتقل إلى سائق آخر: ${num(given.length, lang)}`)}>{given.map((m) => <Line key={m.trip} r={rowOf(m.trip)} refs={refs} at={m.to?.start_min} tone="text-body">{m.from && m.kind === "driver" ? tx(`from ${name(m.from)} to ${name(m.to)}`, `من ${name(m.from)} إلى ${name(m.to)}`) : tx(`to ${name(m.to)}`, `إلى ${name(m.to)}`)}</Line>)}</Part>}
      {time.length > 0 && <Part title={tx(`Leave at another time: ${num(time.length, "en")}`, `يتغير موعد تحركها: ${num(time.length, lang)}`)}>{time.map((m) => <Line key={m.trip} r={rowOf(m.trip)} refs={refs} at={m.to?.start_min}>{tx(`instead of ${clock(m.from?.start_min, "en")}, with ${name(m.to)}`, `بدلًا من ${clock(m.from?.start_min, lang)}، مع ${name(m.to)}`)}</Line>)}</Part>}
      {out.length > 0 && <Part title={tx("From outside", "من الخارج")}>{out.map((m) => <Line key={m.trip} r={rowOf(m.trip)} refs={refs} at={m.from?.start_min}>{tx(`was with ${name(m.from)}`, `كانت مع ${name(m.from)}`)}</Line>)}</Part>}
      {!rest.length && <p className="mt-4 text-[14px] text-muted">{tx("No other trip changes.", "لا تتغير أي رحلة أخرى.")}</p>}
    </>
  );
}

const Thinking = () => { const { tx } = useT(); return <div role="status" className="space-y-4"><p className="text-[14px] text-muted">{tx("Working out who is affected…", "نحسب من يتأثر…")}</p>{[90, 74, 82].map((w) => <Sk key={w} w={`${w}%`} h={18} />)}</div>; };

/** Asks what a correction would do, each time it changes. */
function useLook(fix: Fix, asks: Ask[] | null) {
  const key = asks ? JSON.stringify(asks) : null;
  const [got, setGot] = useState<{ key: string; a?: Answer; err?: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let gone = false;
    const h = setTimeout(() => fix.look(JSON.parse(key) as Ask[]).then((a) => !gone && setGot({ key, a }), (e: Error) => !gone && setGot({ key, err: e.message })), 250);
    return () => { gone = true; clearTimeout(h); };
  }, [key]);                                                                          // eslint-disable-line react-hooks/exhaustive-deps
  return got?.key === key ? got : null;
}

/* ------------------------------------------------------------------ one trip --- */
type Best = Said & { driver: string; bus: string | null; start_min: number; now: boolean; also_moves: { trip: string; start_min: number }[]; trips: number };
type Cannot = Said & { driver: string; code: string; late_min?: number | null };
type Who = { trip: string; best: Best[]; also: number; cannot: Cannot[]; reserved?: boolean };
/** For these a person may choose who gives way: the trips that clash, or the clock. */
const LATE = ["late", "next_late"];

export function whoHas(x: Full, trip: string): { d: Duty; t: Leg } | null {
  for (const d of x.plan?.duties ?? []) { const t = d.trips.find((y) => y.trip === trip); if (t) return { d, t }; }
  return null;
}

/** Its time to leave has come: the engine keeps it with its driver, so nothing here may offer to change it. */
const begun = (x: Full, trip: string) => { const h = whoHas(x, trip); return !!h && x.minute != null && h.t.start_min <= x.minute; };

function TripBody({ id, x, refs, rowOf, fix, back, onForce }: { id: string; x: Full; refs: Refs; rowOf: Rows; fix: Fix; back: () => void; onForce: (c: Cannot) => void }) {
  const { tx, lang } = useT();
  const r = rowOf(id), has = whoHas(x, id), u = x.plan?.uncovered.find((y) => y.trip === id), out = x.outside?.includes(id), left = x.left_out?.find((y) => y.trip === id), gone = begun(x, id);
  const who = useGet<Who>(fix.can && !left && !gone ? `${fix.path}/candidates/${id}` : null);
  const hand = out || has?.t.hand || u?.hand, name = refs.nameOf(r), him = refs.driver.get(has?.d.driver ?? "")?.name;
  const say = async (a: Ask, ok: string) => { if (await fix.say([a], ok)) back(); };
  const best = who.data?.best.filter((b) => !b.now) ?? [];
  return (
    <>
      <div className="mb-6 text-[14px]">
        {has ? <p className="text-fg"><bdi className="font-medium">{him}</bdi>{tx(`, leaves at ${clock(has.t.start_min, "en")}`, `، يتحرك ${clock(has.t.start_min, lang)}`)}</p> : <p className="font-medium text-fg">{out ? tx("Covered from outside", "تغطيها سيارة من الخارج") : tx("No driver", "بلا سائق")}</p>}
        <p className="mt-0.5 text-[13.5px] text-muted">{gone ? tx("It is already on the road, so its driver stays.", "بدأ موعدها، فلا يتغير سائقها من هنا.") : hand ? <><Ic n="lock" size={13} className="me-1 inline-block align-[-2px]" />{tx("Fixed by hand. A new proposal keeps it.", "مثبتة يدويًا، ولا يغيّرها توزيع جديد.")}</> : left ? said(left, lang) : has ? said(has.t.why, lang) : u ? said(u.why, lang) : null}</p>
      </div>
      {fix.can && !left && !gone && <>
        <h3 className="t-sec mb-1">{has ? tx("Give it to another driver", "أعطها لسائق آخر") : tx("Who can take it", "من يستطيع أخذها")}</h3>
        {who.error ? <p className="py-3 text-[14px] text-bad">{who.error}</p> : !who.data ? <div className="space-y-4 py-3">{[1, 2, 3].map((i) => <Sk key={i} w={`${92 - i * 8}%`} h={30} />)}</div> : <>
          {best.length === 0 && <p className="py-3 text-[14px] text-muted">{has ? tx("No other driver is free for it.", "لا يوجد سائق آخر متاح لها.") : tx("No driver is free for it.", "لا يوجد سائق متاح لها.")}</p>}
          <ul>{best.map((b, i) => (
            <li key={b.driver} className="flex items-center gap-3 border-t border-line py-3 first:border-t-0">
              <span className="min-w-0 flex-1"><span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{refs.driver.get(b.driver)?.name ?? "–"}</bdi><Plate n={refs.bus.get(b.bus ?? "")?.no} /></span>
                <span className="block text-[13.5px] text-muted">{said(b, lang)}</span>
                {b.also_moves.length > 0 && <span className="block text-[13.5px] text-warn">{b.also_moves.length === 1 ? tx(`${refs.nameOf(rowOf(b.also_moves[0].trip))} then leaves at ${clock(b.also_moves[0].start_min, "en")}`, `ويتحرك إلى ${refs.nameOf(rowOf(b.also_moves[0].trip))} ${clock(b.also_moves[0].start_min, lang)}`) : tx(`The times of ${tripsN(b.also_moves.length, "en")} of theirs change`, `ويتغير موعد ${tripsN(b.also_moves.length, lang)} من رحلاته`)}</span>}</span>
              <button className={cx("btn btn-sm shrink-0", i === 0 ? "btn-primary" : "btn-line")} disabled={fix.busy} onClick={() => void say({ kind: "trip_given", trip: id, driver: b.driver }, tx(`${name} is with ${refs.driver.get(b.driver)?.name ?? ""}`, `${name} مع ${refs.driver.get(b.driver)?.name ?? ""}`))}>{tx("Give it", "أعطها له")}</button>
            </li>))}</ul>
          {who.data.cannot.length > 0 && <details className="tr-more mt-4" open={!best.length}>
            <summary><span className="t-sec">{tx("The other drivers", "باقي السائقين")}</span><span className="text-[13.5px] text-muted tnum">{num(who.data.cannot.length, lang)}</span><Ic n="chevron" size={16} className="chev" /></summary>
            <ul className="in">{who.data.cannot.map((c) => (
              <li key={c.driver} className="flex items-center gap-3 border-t border-line/60 py-2.5 first:border-t-0"><span className="min-w-0 flex-1"><bdi className="block truncate text-[14px] text-fg">{refs.driver.get(c.driver)?.name ?? "–"}</bdi><span className="block text-[13.5px] text-muted">{said(c, lang)}</span></span>
                {!["absent", "no_bus", "bus_out"].includes(c.code) && <button className="btn btn-quiet btn-sm shrink-0" disabled={fix.busy} onClick={() => onForce(c)}>{tx("Choose", "اختره")}</button>}</li>))}</ul>
          </details>}
        </>}
      </>}
    </>
  );
}

/** Under a trip: the choices that are not a driver. */
function TripFoot({ id, x, refs, rowOf, fix, back }: { id: string; x: Full; refs: Refs; rowOf: Rows; fix: Fix; back: () => void }) {
  const { tx } = useT();
  const has = whoHas(x, id), out = x.outside?.includes(id), u = x.plan?.uncovered.find((y) => y.trip === id), hand = out || has?.t.hand || u?.hand, name = refs.nameOf(rowOf(id));
  const say = async (a: Ask, ok: string) => { if (await fix.say([a], ok)) back(); };
  const open = !!has || out, free = !!hand;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {!out && <button className="btn btn-line" disabled={fix.busy} onClick={() => void say({ kind: "trip_given", trip: id, driver: null }, tx(`${name} is covered from outside`, `${name} تغطيها سيارة من الخارج`))}>{tx("Covered from outside", "تغطيها سيارة من الخارج")}</button>}
      {out && <button className="btn btn-line" disabled={fix.busy} onClick={() => void say({ kind: "trip_free", trip: id }, tx(`${name} waits for a driver`, `${name} تنتظر سائقًا`))}>{tx("Not from outside after all", "لم تعد من الخارج")}</button>}
      {!out && (open || free) && <Menu label={tx("More", "المزيد")} width={250} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></>} items={[
        !!has && { label: tx("Leave it without a driver", "اتركها بلا سائق"), icon: "person" as const, onClick: () => void say({ kind: "trip_open", trip: id }, tx(`${name} has no driver`, `${name} بلا سائق`)) },
        free && { label: tx("Let the system choose", "اترك الاختيار للنظام"), icon: "refresh" as const, onClick: () => void say({ kind: "trip_free", trip: id }, tx(`${name} is no longer fixed by hand`, `${name} لم تعد مثبتة يدويًا`)) }]} />}
      {fix.busy && <span className="text-[13.5px] text-muted" role="status">{tx("Working…", "جارٍ التنفيذ…")}</span>}
    </div>
  );
}

/* ------------------------------------------------------- the panel beside the page --- */
export function Side({ at, x, refs, rowOf, day, fix, go, onClose, foot, stops }: { at: At; x: Full; refs: Refs; rowOf: Rows; day: string; fix: Fix; go: (a: At | null) => void; onClose: () => void; foot?: (driver: string) => React.ReactNode; stops?: DayStops }) {
  const { tx, lang } = useT();
  const p = x.plan!, trip = "trip" in at ? at.trip : null, did = "driver" in at ? at.driver : at.of ?? null, off = "driver" in at ? at.off : undefined;
  const d = useMemo(() => (did ? dayOf(p, refs, did) : undefined), [p, refs, did]);
  const [force, setForce] = useState<Cannot | null>(null);
  const [late, setLate] = useState(false);                                             // he takes it and is late, instead of others taking what clashes
  const [all, setAll] = useState(true);
  const [from, setFrom] = useState<number | null>(null);
  const [mins, setMins] = useState<number | null>(null);
  useEffect(() => { setForce(null); setLate(false); }, [trip]);
  useEffect(() => { setAll(true); setFrom(null); setMins(null); }, [off, did]);
  const person = refs.driver.get(did ?? ""), bus = refs.bus.get(d?.bus ?? person?.usual_vehicle_id ?? ""), r = rowOf(trip ?? "");
  const cut = refs.raw.settings.sheet?.cutoff_min ?? 180;
  const asks: Ask[] | null = force && trip ? [{ kind: "trip_given", trip, driver: force.driver, ...(late ? { keep: true } : {}) }]
    : off === "driver_late" ? (mins ? [{ kind: "driver_late", driver: did!, minutes: mins }] : null)
      : off && (all || from !== null) ? [{ kind: off, ...(off === "bus_broken" ? { bus: bus?.id } : { driver: did! }), ...(all ? {} : { from_min: from! }) }] : null;
  const seen = useLook(fix, asks), him = refs.driver.get(force?.driver ?? "")?.name ?? "";
  const yes = async () => {
    const went = seen?.a?.moves.filter((m) => m.kind === "driver").length ?? 0, left = seen?.a?.moves.filter((m) => m.kind === "open").length ?? 0;
    const both = [went > 0 && tx(`${tripsN(went, "en")} went to others`, `${tripsN(went, lang)} ${went === 1 ? "انتقلت" : went === 2 ? "انتقلتا" : "انتقلت"} إلى غيره`), left > 0 && tx(`${tripsN(left, "en")} left without a driver`, `${tripsN(left, lang)} بلا سائق`)].filter(Boolean).join(sep(lang));
    const ok = force ? tx(`${refs.nameOf(r)} is with ${him}`, `${refs.nameOf(r)} مع ${him}`) : off === "driver_late" ? tx("The day was moved to fit", "عُدّل اليوم على تأخره") : both || tx("Recorded", "تم التسجيل");
    if (asks && await fix.say(asks, ok)) { if (force) { setForce(null); go(did ? { driver: did } : null); } else onClose(); }
  };
  const Back = ({ to, label }: { to: () => void; label: string }) => <button type="button" className="btn btn-icon btn-sm -ms-1.5 me-1.5 align-middle" aria-label={label} title={label} onClick={to}><Ic n="back" size={16} flip /></button>;
  const sub = (t: React.ReactNode) => <span className="block text-[13.5px] font-normal text-muted">{t}</span>;

  let title: React.ReactNode, body: React.ReactNode, footer: React.ReactNode = null;
  const answer = !asks ? null : !seen ? <Thinking /> : seen.err ? <p className="note note-bad">{seen.err}</p> : <Outcome a={seen.a!} was={x.summary!} refs={refs} rowOf={rowOf} skip={force ? trip! : undefined} breaks={force ? [`${him}: ${said(force, lang)}`] : undefined} />;
  const sure = (label: string) => <div className="flex items-center gap-2"><button className="btn btn-primary" disabled={!seen?.a || fix.busy} onClick={() => void yes()}>{fix.busy ? tx("Working…", "جارٍ التنفيذ…") : label}</button><button className="btn btn-quiet" onClick={() => (force ? setForce(null) : go({ driver: did! }))}>{tx("Cancel", "إلغاء")}</button></div>;

  if (force && trip) {
    title = <><Back to={() => setForce(null)} label={tx("Back to the trip", "رجوع إلى الرحلة")} />{tx(`${refs.nameOf(r)} with ${him}`, `${refs.nameOf(r)} مع ${him}`)}</>;
    body = <>{LATE.includes(force.code) && (force.late_min ?? 99) <= 30 && <div className="mb-5"><Segmented value={late ? "late" : "swap"} onChange={(v) => setLate(v === "late")} label={tx("How", "الطريقة")} options={[{ value: "swap", label: tx("Others take what clashes", "غيره يأخذ ما يتعارض") }, { value: "late", label: tx("They run late", "يتأخر هو") }]} /></div>}{answer}</>;
    footer = sure(tx("Give it anyway", "أعطها له رغم ذلك"));
  } else if (trip) {
    title = <>{did && <Back to={() => go({ driver: did })} label={tx("Back to the driver's day", "رجوع إلى يوم السائق")} />}{refs.nameOf(r) || tx("Trip", "رحلة")}
      {r && sub(<>{r.direction === "in" ? tx("Arrival", "حضور") : tx("Departure", "انصراف")} {clock(r.shift_min ?? r.depart_min, lang)}{r.expected != null ? `${sep(lang)}${peopleN(r.expected, lang)}` : ""}{refs.sites.length > 1 && r.site_id ? `${sep(lang)}${refs.site.get(r.site_id)?.name ?? ""}` : ""}</>)}</>;
    body = <TripBody id={trip} x={x} refs={refs} rowOf={rowOf} fix={fix} back={() => go(did ? { driver: did } : null)} onForce={setForce} />;
    footer = fix.can && !begun(x, trip) && !x.left_out?.some((y) => y.trip === trip) && <TripFoot id={trip} x={x} refs={refs} rowOf={rowOf} fix={fix} back={() => go(did ? { driver: did } : null)} />;
  } else if (off) {
    title = <><Back to={() => go({ driver: did! })} label={tx("Back to the driver's day", "رجوع إلى يوم السائق")} />{off === "driver_absent" ? tx(`${person?.name} is excused`, `اعتذار ${person?.name}`) : off === "driver_late" ? tx(`${person?.name} is late`, `تأخر ${person?.name}`) : tx(`Bus ${bus?.no ?? ""} is broken`, `عطل ${fleet(refs).bus} ${bus?.no ?? ""}`)}
      {d && sub(<>{tripsN(d.n, lang)}{sep(lang)}{spans(d, tx, lang)}</>)}</>;
    body = <>
      <div className="mb-6 flex flex-wrap items-center gap-3">
        {off === "driver_late" ? <>{[15, 30, 45, 60].map((m) => <button key={m} type="button" className={cx("btn btn-sm", mins === m ? "btn-primary" : "btn-line")} onClick={() => setMins(m)}>{minutes(m, lang)}</button>)}
          <label className="flex items-center gap-2 text-[14px] text-muted">{tx("or", "أو")}<input type="number" inputMode="numeric" min={1} max={720} className="field field-sm !w-[84px]" aria-label={tx("Minutes late", "دقائق التأخير")} value={mins ?? ""} onChange={(e) => setMins(e.target.value ? Math.min(720, Math.max(1, Math.round(Number(e.target.value)))) : null)} />{tx("min", "دقيقة")}</label></>
          : <><Segmented value={all ? "all" : "from"} onChange={(v) => { setAll(v === "all"); if (v === "from" && from === null && d) setFrom(Math.ceil((d.from + d.to) / 120) * 60); }} label={tx("How long", "المدة")} options={[{ value: "all", label: tx("The whole day", "اليوم كله") }, { value: "from", label: tx("From an hour on", "من ساعة معينة") }]} />
            {!all && <input type="time" className="field field-sm !w-[130px]" aria-label={tx("From", "من")} value={from === null ? "" : toInput(from)} onChange={(e) => { const m = fromInput(e.target.value); setFrom(m === null ? null : m < cut ? m + 1440 : m); }} />}</>}
      </div>
      {answer}</>;
    footer = asks && sure(off === "driver_absent" ? tx("Record it and hand over the trips", "سجّل الاعتذار ووزّع رحلاته") : off === "bus_broken" ? tx("Record it and hand over the trips", "سجّل العطل ووزّع رحلاته") : tx("Move the times", "عدّل المواعيد"));
  } else {
    title = <><span className="flex items-center gap-2.5"><bdi className="truncate">{person?.name}</bdi><Plate n={bus?.no} /></span>{d && sub(<>{tripsN(d.n, lang)}{sep(lang)}{spans(d, tx, lang)}</>)}</>;
    body = d ? <DayBody d={d} p={p} refs={refs} rowOf={rowOf} onTrip={(t) => go({ trip: t, of: did! })} stops={stops} /> : <p className="text-muted">{tx("No trips in this plan.", "لا توجد رحلات في هذه الخطة.")}</p>;
    footer = d && <div className="flex flex-wrap items-center gap-2">
      {foot?.(did!)}
      {fix.can && <button className="btn btn-line" onClick={() => go({ driver: did!, off: "driver_absent" })}>{tx("Excused", "معتذر")}</button>}
      {fix.can && <Menu label={tx("More", "المزيد")} width={220} button={<>{tx("More", "المزيد")}<Ic n="chevron" size={14} /></>} items={[
        { label: tx("Running late", "سيتأخر"), icon: "clock", onClick: () => go({ driver: did!, off: "driver_late" }) },
        !!bus && { label: tx("The bus broke down", fleet(refs).broke), icon: "bus", onClick: () => go({ driver: did!, off: "bus_broken" }) }]} />}
    </div>;
  }
  return <Drawer open onClose={onClose} width={500} title={title} footer={footer || undefined}>{body}</Drawer>;
}

/** What was changed by hand since the proposal was made, with the way back. */
export function ByHand({ asks, refs, rowOf, busy, onBack }: { asks: Ask[][]; refs: Refs; rowOf: Rows; busy: boolean; onBack?: () => void }) {
  const { tx, lang } = useT();
  if (!asks.length) return null;
  const last = asks[asks.length - 1], more = last.length - 1;
  return (
    <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2 text-[14px]">
      <span className="min-w-0 text-body"><Ic n="edit" size={14} className="me-1.5 inline-block align-[-2px] text-muted" />{asks.length > 1 && <span className="text-muted">{tx(`${num(asks.length, "en")} changes by hand. Last: `, `${agree(asks.length, "", "تعديلان يدويان", `${num(asks.length, lang)} تعديلات يدوية`, `${num(asks.length, lang)} تعديلًا يدويًا`)}، آخرها: `)}</span>}{askText(last[0], refs, rowOf, tx, lang)}{more > 0 && <span className="text-muted">{tx(` and ${num(more, "en")} more`, ` و${num(more, lang)} غيرها`)}</span>}</span>
      {onBack && <button type="button" className="btn btn-line btn-sm" disabled={busy} onClick={onBack}><Ic n="undo" size={14} />{tx("Undo it", "تراجع عنه")}</button>}
    </div>
  );
}
