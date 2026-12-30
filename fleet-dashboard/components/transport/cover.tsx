"use client";

// Covering a line. The line is red on the map; every honest way out is listed
// best first, with its reason; tapping one shows it on the map; one button
// applies it and the line turns green.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Avatar, Bus as Plate, Chip, Ic, Sk, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtTime } from "@/lib/time";
import { act, api, clock, phoneShow, shortName, type Row, type Why } from "@/lib/transport";
import FleetMap, { type Fit, type MapBus, type MapLine, type MapStop } from "./map";
import { useTransport } from "./store";
import { DirMark, minutes, whyText } from "./words";

type From = { lat?: number; lng?: number; src: "bus" | "phone" | "trip" | "plan" | "home" | "none"; free_at?: string | null; at?: string | null };
type TL = { name: string; lat: number; lng: number; was: number | null; new: number; of: "own" | "added" | "both"; was_added?: number };
type Part = { plan_id: string; name?: string; line_id: string; driver_id: string; vehicle_id: string; running: boolean; done_n: number; timeline: TL[]; added: number; extra_min: number; extra_km: number; own_late_min: number; added_late_min: number; pickup_late_min: number; own_late: boolean; added_late: boolean; seats: { cap: number | null; own: number | null; free: number | null }; coords: [number, number][]; road: boolean };
type Opt = { also?: { id: string; name?: string; line_id: string | null; direction: "in" | "out"; depart_min: number }[]; key: string; kind: "driver" | "merge" | "swap"; best: boolean; reason: Why[]; late_min: number | null; ready_at?: string; eta_min?: number; km?: number | null; driver_id?: string; vehicle_id?: string | null; bus?: "own" | "line" | "spare" | "none"; from?: From; why?: Why[]; parts?: Part[]; need?: number | null; seats_ok?: boolean | null; any_late?: boolean; extra_min?: number; extra_km?: number; other?: { plan_id: string; name?: string; line_id: string; depart_min: number; driver_id: string; vehicle_id: string; late_min: number } };
type Out = { plan_id: string; in_min: number; options: Opt[]; none_in_time: boolean; unknown_places: number; positions: boolean; no_mixing: number; expected: number | null; stops: { name: string; lat: number; lng: number; min: number }[] };

const sep = (l: string) => (l === "ar" ? "، " : ", ");

/** The road and stops of one planned trip (asked once, kept). */
const roads = new Map<string, { coords: [number, number][]; stops: { id: string; name: string; lat: number; lng: number }[] }>();
export function useRoad(planId: string | null, stamp = "") {
  const key = `${planId}|${stamp}`;
  const [r, setR] = useState(planId ? roads.get(key) ?? null : null);
  useEffect(() => {
    if (!planId) { setR(null); return; }
    const hit = roads.get(key);
    if (hit) { setR(hit); return; }
    let on = true;
    api<{ route: [number, number][]; stops: { id: string; name: string; lat: number; lng: number }[] }>(`/trips/${planId}?track=false`).then((d) => {
      const x = { coords: d.route?.length ? d.route : d.stops.map((s) => [s.lng, s.lat] as [number, number]), stops: d.stops };
      if (roads.size > 400) roads.clear();
      roads.set(key, x);
      if (on) setR(x);
    }).catch(() => undefined);
    return () => { on = false; };
  }, [key, planId]);
  return r;
}

export function CoverSheet({ row, why, onClose, onDone }: { row: Row; why: string; onClose: () => void; onDone: () => void }) {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const [data, setData] = useState<Out | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Opt | null>(null);
  const road = useRoad(row.id);
  const line = refs.line.get(row.line_id ?? ""), client = refs.client.get(row.client_id ?? "");
  const load = useCallback((fresh = false) => api<Out>(`/cover/${row.id}${fresh ? "?fresh=true" : ""}`).then((d) => { setData(d); setError(null); setPick((p) => (d.options.some((o) => o.key === p) ? p : d.options[0]?.key ?? null)); }).catch((e) => setError(e.message)), [row.id]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { if (done) return; const h = setInterval(() => !document.hidden && void load(), 25000); return () => clearInterval(h); }, [load, done]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    const o = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", k); document.body.style.overflow = o; };
  }, [onClose]);

  const cur = done ?? data?.options.find((o) => o.key === pick) ?? null;
  const first = data?.stops[0];
  const buses = useMemo<MapBus[]>(() => {
    if (!data) return [];
    if (done) return cur?.from?.lat != null ? [{ id: cur.key, no: refs.bus.get(cur.vehicle_id ?? "")?.no ?? "", lat: cur.from.lat, lng: cur.from.lng!, tone: "best", on: true }] : (cur?.parts ?? []).filter((p) => p.timeline[0]).map((p) => ({ id: p.plan_id, no: refs.bus.get(p.vehicle_id)?.no ?? "", lat: p.timeline[0].lat, lng: p.timeline[0].lng, tone: "best", on: true }));
    return data.options.filter((o) => o.from?.lat != null).map((o) => ({ id: o.key, no: refs.bus.get(o.vehicle_id ?? "")?.no ?? shortName(refs.driver.get(o.driver_id ?? "")?.name), lat: o.from!.lat!, lng: o.from!.lng!, tone: o.key === pick ? "best" : "idle", on: o.key === pick } as MapBus));
  }, [data, cur, pick, done, refs]);
  const lines = useMemo<MapLine[]>(() => {
    const out: MapLine[] = [];
    const own = road?.coords ?? (data?.stops ?? []).map((s) => [s.lng, s.lat] as [number, number]);
    if (cur?.parts) {
      if (!done) out.push({ id: "u", coords: own, tone: "bad", width: 3 });
      for (const p of cur.parts) out.push({ id: p.plan_id, coords: p.coords, tone: done ? "main" : "add", width: 5 });
    } else {
      if (cur?.from?.lat != null && first) out.push({ id: "go", coords: [[cur.from.lng!, cur.from.lat!], [first.lng, first.lat]], tone: "old", width: 2.5 });
      out.push({ id: "u", coords: own, tone: done ? "main" : "bad", width: 5 });
    }
    return out;
  }, [road, data, cur, done, first]);
  const stops = useMemo<MapStop[]>(() => (data?.stops ?? []).map((s, i, a) => ({ id: String(i), lat: s.lat, lng: s.lng, tone: done ? "main" : "bad", label: i === 0 || i === a.length - 1 || !!cur?.parts ? s.name : "", big: i === 0 })), [data, done, cur]);
  const fit = useMemo<Fit | null>(() => {
    if (!data) return null;
    const pts: [number, number][] = data.stops.map((s) => [s.lng, s.lat]);
    if (cur?.from?.lat != null) pts.push([cur.from.lng!, cur.from.lat!]);
    for (const p of cur?.parts ?? []) for (const t of p.timeline) pts.push([t.lng, t.lat]);
    return { key: `${cur?.key ?? "-"}`, pts, pad: 70, max: 13.5 };
  }, [data, cur]);

  const apply = async (o: Opt, also: boolean) => {
    setBusy(true);
    try {
      await act(`/cover/${row.id}`, { key: o.key, also });
      roads.clear();
      setDone(also ? o : { ...o, also: [] });
      onDone();
    } catch (e) { setError((e as Error).message); void load(true); }
    setBusy(false);
  };
  const T = data?.in_min ?? 0;
  return createPortal(
    <div className="fixed inset-0 z-[60] flex flex-col bg-canvas lg:flex-row" role="dialog" aria-modal="true" aria-label={tx("Cover the line", "تغطية الخط")}>
      <div className="flex min-h-0 w-full flex-col border-line max-lg:order-2 max-lg:flex-1 lg:h-full lg:w-[480px] lg:border-e">
        <header className={cx("relative overflow-hidden px-5 pb-4 pt-4 transition-colors duration-700", done ? "bg-accent-soft" : "bg-bad-soft")}>
          <button className="btn btn-icon btn-sm absolute end-3 top-3" onClick={onClose} aria-label={tx("Close", "إغلاق")}><Ic n="close" size={18} /></button>
          <p className={cx("flex items-center gap-1.5 pe-8 text-[13px] font-medium", done ? "text-accent" : "text-bad")}><Ic n={done ? "check" : "warn"} size={15} />{done ? tx("The line is covered", "تمت تغطية الخط") : why}</p>
          <h2 className="mt-1 text-[21px] font-semibold leading-snug text-fg">{refs.nameOf(row)}</h2>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[13.5px] text-body"><DirMark d={row.direction} /><span className="tnum">{clock(row.depart_min, lang)}</span>{data && <><i className="h-3 w-px bg-line-strong" aria-hidden /><span className="text-muted">{T > 0 ? tx(`leaves in ${minutes(T, "en")}`, `يتحرك بعد ${minutes(T, lang)}`) : T < 0 ? tx(`${minutes(-T, "en")} past its time`, `مضى على موعده ${minutes(-T, lang)}`) : tx("leaves now", "يتحرك الآن")}</span></>}{client && <><i className="h-3 w-px bg-line-strong" aria-hidden /><span className="text-muted">{client.name}</span></>}{data && <><i className="h-3 w-px bg-line-strong" aria-hidden /><span className="text-muted">{data.expected != null ? tx(`${data.expected} people`, `${num(data.expected, lang)} موظفًا`) : tx("Number of people unknown", "عدد الموظفين غير معروف")}</span></>}</p>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {error && <p className="note note-bad mb-3">{error}</p>}
          {done ? <Applied o={done} row={row} onClose={onClose} /> : !data ? <div className="space-y-5 py-2"><p className="text-muted">{tx("Looking at every free driver and every bus on a nearby line…", "نراجع كل سائق متفرغ وكل حافلة على خط قريب…")}</p>{[1, 2, 3].map((i) => <div key={i} className="space-y-2"><Sk w="60%" h={14} /><Sk w="85%" /></div>)}</div> : (
            <>
              {data.none_in_time && data.options.length > 0 && <p className="note note-warn mb-4"><Ic n="warn" size={17} className="mt-px" /><span>{tx("Nobody can reach it on time. These are the least bad ways, shortest delay first.", "لا يمكن لأحد أن يصل في الموعد. هذه أقل الحلول ضررًا، والأقصر تأخيرًا أولًا.")}</span></p>}
              {!data.options.length && <p className="py-6 text-muted">{tx("Nobody is free, and no nearby line passes here at this time. You can still choose a driver by hand from the plan, or call a contractor.", "لا يوجد سائق متفرغ، ولا خط قريب يمر هنا في هذا الوقت. يمكنك اختيار سائق بنفسك من الخطة، أو الاتصال بمقاول.")}</p>}
              <ul className="space-y-2">
                {data.options.map((o, i) => <Option key={o.key} o={o} on={o.key === pick} i={i} row={row} onPick={() => setPick(o.key)} busy={busy} can={me.can_edit} onApply={(also) => void apply(o, also)} />)}
              </ul>
              <div className="mt-4 space-y-1 text-[13px] text-muted">
                {!data.positions && data.options.length > 0 && <p>{tx("No live positions right now: distances come from the schedule and home areas.", "لا توجد مواقع مباشرة الآن: المسافات محسوبة من الجدول ومناطق السكن.")}</p>}
                {data.unknown_places > 0 && data.positions && <p>{tx(`The place of ${data.unknown_places} free drivers is unknown.`, `مكان ${num(data.unknown_places, lang)} من السائقين المتفرغين غير معروف.`)}</p>}
                {data.no_mixing > 0 && <p>{tx(`${data.no_mixing} nearby buses are not offered because their clients do not share a bus. You can allow it on the client's page.`, `لم نعرض ${num(data.no_mixing, lang)} حافلات قريبة لأن عملاءها لا يشاركون الحافلة. يمكن السماح بذلك من صفحة العميل.`)}</p>}
              </div>
            </>
          )}
        </div>
      </div>
      <div className="relative min-h-[34vh] flex-1 max-lg:order-1"><FleetMap buses={buses} lines={lines} stops={stops} fit={fit} glide={700} onPick={(id) => id && !done && setPick(id)} /></div>
    </div>, document.body);
}

function lateText(m: number | null | undefined, tx: (e: string, a: string) => string, lang: string): { t: string; c: string } {
  if (m == null) return { t: tx("Arrival unknown", "وقت الوصول غير معروف"), c: "text-muted" };
  return m <= 0 ? { t: tx("On time", "في الموعد"), c: "text-accent" } : { t: tx(`${minutes(m, "en")} late`, `متأخر ${minutes(m, lang)}`), c: m > 10 ? "text-bad" : "text-warn" };
}

function reasonText(w: Why, tx: (e: string, a: string) => string, lang: string): string | null {
  const n = (k: string) => Number(w[k] ?? 0);
  switch (w.code) {
    case "on_the_way": return n("min") < 1 ? tx("The stops are on its way", "المحطات على طريقها") : tx(`The stops are on its way: ${minutes(n("min"), "en")} more${n("km") < 0.1 ? "" : `, ${n("km")} km`}`, `المحطات على طريقها: ${minutes(n("min"), lang)} إضافية${n("km") < 0.1 ? "" : `، و${num(n("km"), lang, 1)} كم`}`);
    case "both_on_time": return tx("both lines stay on time", "ويبقى الخطان في الموعد");
    case "seats_ok": return tx(`${n("free")} free seats for ${n("need")} people`, `${num(n("free"), lang)} مقعدًا خاليًا لعدد ${num(n("need"), lang)}`);
    case "arrives": return tx(`At the first stop by ${fmtTime(String(w.at), "en")}`, `في أول محطة ${fmtTime(String(w.at), lang)}`);
    case "least_late": return tx(`The shortest delay: ${minutes(n("min"), "en")}`, `أقصر تأخير: ${minutes(n("min"), lang)}`);
    case "late": return tx(`Arrives ${minutes(n("min"), "en")} late`, `يصل متأخرًا ${minutes(n("min"), lang)}`);
    case "place_unknown": return tx("Free, but the current position is unknown", "متفرغ، لكن مكانه الآن غير معروف");
    case "with_bus": return tx("with their bus", "ومعه حافلته");
    case "swap_later": return tx("Leaves now, and someone else takes the later line", "ينطلق الآن، ويتولى غيره خطه التالي");
    default: return whyText(w, tx, lang);
  }
}

function placeText(f: From | undefined, tx: (e: string, a: string) => string, lang: string): string {
  if (!f) return "";
  if (f.free_at) return tx(`Finishes another line at ${fmtTime(f.free_at, "en")}`, `ينتهي من خط آخر ${fmtTime(f.free_at, lang)}`);
  return { bus: tx("From where the bus is now", "من مكان حافلته الآن"), phone: tx("From where the phone is now", "من مكان هاتفه الآن"), trip: tx("On the way back", "في طريق عودته"), plan: tx("From the schedule, no live position", "من الجدول، بلا موقع مباشر"), home: tx("From their home area, no live position", "من منطقة سكنه، بلا موقع مباشر"), none: tx("Position unknown", "مكانه غير معروف") }[f.src];
}

function Option({ o, on, i, row, onPick, onApply, busy, can }: { o: Opt; on: boolean; i: number; row: Row; onPick: () => void; onApply: (also: boolean) => void; busy: boolean; can: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const ref = useRef<HTMLLIElement>(null);
  const [also, setAlso] = useState(true);
  useEffect(() => { if (on) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [on]);
  const d = refs.driver.get(o.driver_id ?? "");
  const late = o.kind === "merge" ? (o.any_late ? { t: tx("One line becomes late", "أحد الخطين يتأخر"), c: "text-warn" } : { t: tx("Both on time", "الخطان في الموعد"), c: "text-accent" }) : lateText(o.late_min, tx, lang);
  const reason = o.reason.map((w) => reasonText(w, tx, lang)).filter(Boolean).slice(0, 3).join(sep(lang));
  return (
    <li ref={ref} className={cx("tr-opt rise", on && "is-on")} style={{ animationDelay: `${i * 60}ms` }}>
      <button type="button" className="block w-full px-3.5 py-3 text-start" onClick={onPick} aria-expanded={on}>
        {o.best && <span className="mb-1.5 flex"><Chip tone="good">{tx("Best choice", "الأنسب")}</Chip></span>}
        <span className="flex items-start gap-3">
          {o.kind === "merge" ? <span className="grid h-[34px] w-[34px] shrink-0 place-items-center rounded-[6px] bg-hover text-muted"><Ic n="route" size={18} /></span> : <Avatar name={d?.name} size={34} />}
          <span className="min-w-0 flex-1">
            <span className="flex items-baseline justify-between gap-3">
              <span className="min-w-0 truncate font-medium text-fg">{o.kind === "merge" ? (o.parts!.length > 1 ? tx("Split between two buses", "تقسيم المحطات على حافلتين") : tx(`The bus of ${(o.parts![0].name ?? refs.line.get(o.parts![0].line_id)?.name)}`, `حافلة ${(o.parts![0].name ?? refs.line.get(o.parts![0].line_id)?.name)}`)) : <bdi>{d?.name}</bdi>}</span>
              <span className={cx("shrink-0 text-[13px] font-medium", late.c)}>{late.t}</span>
            </span>
            <span className="mt-0.5 block text-[13px] text-muted">{reason}</span>
          </span>
        </span>
      </button>
      {on && (
        <div className="px-3.5 pb-3.5">
          {o.kind === "merge" ? o.parts!.map((p) => <MergePart key={p.plan_id} p={p} need={o.parts!.length === 1 ? o.need ?? null : null} multi={o.parts!.length > 1} row={row} />) : (
            <dl className="mb-3 grid grid-cols-2 gap-x-4 gap-y-2 border-t border-line pt-3 text-[13px]">
              <Fact k={tx("Bus", "الحافلة")}>{o.vehicle_id ? <><Plate n={refs.bus.get(o.vehicle_id)?.no} /> <span className="text-muted">{o.bus === "line" ? tx("the line's own bus", "حافلة الخط نفسه") : o.bus === "spare" ? tx("a spare bus", "حافلة احتياطية") : tx("already with them", "معه الآن")}</span></> : <span className="text-warn">{tx("No bus free for them", "لا توجد حافلة متاحة له")}</span>}</Fact>
              <Fact k={tx("At the first stop", "عند أول محطة")}>{o.ready_at ? <span className="tnum">{fmtTime(o.ready_at, lang)}</span> : tx("Unknown", "غير معروف")}</Fact>
              <Fact k={tx("Position", "مكانه")}>{placeText(o.from, tx, lang)}{o.km != null && o.km > 0.05 ? <span className="text-muted">{sep(lang)}{num(o.km, lang, 1)} {tx("km away", "كم")}</span> : null}</Fact>
              <Fact k={tx("Mobile", "الموبايل")}><bdi dir="ltr" className="tnum">{phoneShow(d?.phone)}</bdi></Fact>
            </dl>
          )}
          {!!o.also?.length && can && <label className="mb-3 flex cursor-pointer items-start gap-2.5 text-[13.5px] text-body"><input type="checkbox" className="mt-1" checked={also} onChange={(e) => setAlso(e.target.checked)} /><span>{alsoText(o.also, refs, row, tx, lang)}</span></label>}
          {o.other && <p className="note note-info mb-3 text-[13px]"><span>{tx(`${shortName(refs.driver.get(o.other.driver_id)?.name)} takes ${(o.other.name ?? refs.line.get(o.other.line_id)?.name)} at ${clock(o.other.depart_min, "en")} instead, on time.`, `ويتولى ${shortName(refs.driver.get(o.other.driver_id)?.name)} خط ${(o.other.name ?? refs.line.get(o.other.line_id)?.name)} ${clock(o.other.depart_min, lang)} بدلًا منه، في الموعد.`)}</span></p>}
          {can && <button type="button" className="btn btn-primary btn-lg w-full" disabled={busy} onClick={() => onApply(also)}>{busy ? tx("Applying…", "جارٍ التنفيذ…") : o.kind === "merge" ? (o.parts!.length > 1 ? tx("Split the stops between them", "قسّم المحطات بينهما") : tx("Give it these stops", "أضف المحطات إليها")) : o.kind === "swap" ? tx("Do the swap", "نفّذ التبديل") : tx("Send them to this line", "عيّنه على هذا الخط")}</button>}
        </div>
      )}
    </li>
  );
}
/** "…and the return trip at 5:10": what else the absent driver leaves behind today. */
function alsoText(list: NonNullable<Opt["also"]>, refs: ReturnType<typeof useTransport>["refs"], row: Row, tx: (e: string, a: string) => string, lang: string) {
  const one = list[0], same = !!one.line_id && one.line_id === row.line_id;
  if (list.length === 1 && same) return tx(`Also the ${one.direction === "out" ? "return" : "morning"} trip today at ${clock(one.depart_min, "en")}`, `ومعها رحلة ${one.direction === "out" ? "العودة" : "الذهاب"} اليوم ${clock(one.depart_min, lang)}`);
  return tx(`Also the other trips today: ${list.map((x) => `${(x.name ?? refs.line.get(x.line_id ?? "")?.name)} ${clock(x.depart_min, "en")}`).join(", ")}`, `ومعها باقي رحلات اليوم: ${list.map((x) => `${(x.name ?? refs.line.get(x.line_id ?? "")?.name)} ${clock(x.depart_min, lang)}`).join("، ")}`);
}
const Fact = ({ k, children }: { k: string; children: React.ReactNode }) => <div className="min-w-0"><dt className="text-[13px] text-faint">{k}</dt><dd className="text-body">{children}</dd></div>;

/** New arrival times at every stop of both lines, added stops marked. */
function MergePart({ p, need, multi, row }: { p: Part; need: number | null; multi: boolean; row: Row }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const s = p.seats;
  return (
    <div className="mb-3 border-t border-line pt-3">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]"><Plate n={refs.bus.get(p.vehicle_id)?.no} /><bdi className="text-fg">{refs.driver.get(p.driver_id)?.name}</bdi>{multi && <span className="text-muted">{p.name ?? refs.line.get(p.line_id)?.name}</span>}<span className="text-muted">{p.running ? tx("on the road now", "على الطريق الآن") : tx("not started yet", "لم يبدأ بعد")}</span></p>
      <p className="mt-1 text-[13px] text-muted">
        {p.extra_km < 0.1 ? tx("No extra distance", "بلا مسافة إضافية") : tx(`+${minutes(p.extra_min, "en")}, +${p.extra_km} km`, `زيادة ${minutes(p.extra_min, lang)} و${num(p.extra_km, lang, 1)} كم`)}{sep(lang)}
        {s.free == null ? <span className="text-warn">{tx("free seats unknown (its passenger count is missing)", "المقاعد الخالية غير معروفة (عدد ركابها غير مسجل)")}</span> : <span className={need != null && s.free < need ? "text-bad" : ""}>{tx(`${s.free} free seats of ${s.cap}`, `${num(s.free, lang)} مقعدًا خاليًا من ${num(s.cap, lang)}`)}{need != null ? tx(`, ${need} needed`, `، والمطلوب ${num(need, lang)}`) : ""}</span>}
      </p>
      <ol className="mt-2 max-h-[230px] overflow-y-auto">
        {p.timeline.map((t, i) => {
          const was = t.of === "both" ? t.was : t.was, diff = was == null ? 0 : Math.round(t.new - was);
          return (
            <li key={i} className="relative grid grid-cols-[14px_minmax(0,1fr)_auto_auto] items-center gap-x-2.5 py-1 text-[13px]">
              <span className="relative grid h-full place-items-center"><span className={cx("absolute inset-y-[-4px] w-[2px]", i === 0 ? "top-1/2" : "", i === p.timeline.length - 1 ? "bottom-1/2" : "", "bg-line-strong")} /><span className={cx("relative h-[9px] w-[9px] rounded-full border-2 bg-canvas", t.of === "own" ? "border-muted" : "border-info-solid", t.of !== "own" && "!bg-info-solid")} /></span>
              <span className={cx("truncate", t.of === "own" ? "text-body" : "font-medium text-info")}>{t.name}{t.of === "both" ? <span className="font-normal text-muted"> {tx("(both lines)", "(الخطان)")}</span> : ""}</span>
              <span className="tnum text-fg">{clock(t.new, lang)}</span>
              <span className={cx("w-[74px] text-end text-[13px] tnum", Math.abs(diff) < 1 ? "text-faint" : diff > 10 ? "text-warn" : "text-muted")}>{Math.abs(diff) < 1 ? tx("same", "كما كان") : <><bdi dir="ltr">{diff > 0 ? "+" : "−"}{num(Math.abs(diff), lang)}</bdi> {tx("min", "د")}</>}</span>
            </li>
          );
        })}
      </ol>
      <p className="mt-1.5 text-[13px] text-faint">{tx(`Blue stops come from ${refs.nameOf(row)}. The change is against each line's plan.`, `المحطات الزرقاء من ${refs.nameOf(row)}. الفرق محسوب عن خطة كل خط.`)}</p>
    </div>
  );
}

function Applied({ o, row, onClose }: { o: Opt; row: Row; onClose: () => void }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const who = o.kind === "merge" ? o.parts!.map((p) => refs.driver.get(p.driver_id)?.name) : [refs.driver.get(o.driver_id ?? "")?.name, o.other ? refs.driver.get(o.other.driver_id)?.name : null];
  const old = refs.driver.get(row.driver_id ?? (row.base?.driver_id as string) ?? "")?.name;
  const item = (t: React.ReactNode, k: number) => <li key={k} className="rise flex items-start gap-2.5 py-1.5" style={{ animationDelay: `${200 + k * 180}ms` }}><Ic n="check" size={17} className="mt-0.5 text-accent" /><span>{t}</span></li>;
  return (
    <div>
      <ul className="text-[14px]">
        {item(o.kind === "merge" ? (o.parts!.length > 1 ? tx("The stops were split between the two buses, and their navigation follows the new route.", "قُسمت المحطات على الحافلتين، وصار مسار الملاحة عند كل سائق هو الجديد.") : tx(`Bus ${refs.bus.get(o.parts![0].vehicle_id)?.no} has the added stops, and its navigation follows the new route.`, `أُضيفت المحطات إلى الحافلة ${refs.bus.get(o.parts![0].vehicle_id)?.no}، وصار مسار الملاحة عند السائق هو الجديد.`)) : tx(`${refs.driver.get(o.driver_id ?? "")?.name} takes the line${o.vehicle_id ? ` with bus ${refs.bus.get(o.vehicle_id)?.no}` : ""}.`, `${refs.driver.get(o.driver_id ?? "")?.name} يتولى الخط${o.vehicle_id ? ` بالحافلة ${refs.bus.get(o.vehicle_id)?.no}` : ""}.`), 0)}
        {!!o.also?.length && item(alsoText(o.also, refs, row, tx, lang), 0.5)}
        {item(tx(`Told in the app: ${[...who, old].filter(Boolean).filter((x, i, a) => a.indexOf(x) === i).join(", ")}.`, `أُرسل الإشعار في التطبيق إلى: ${[...who, old].filter(Boolean).filter((x, i, a) => a.indexOf(x) === i).join("، ")}.`), 1)}
        {item(tx("Recorded in the trip's timeline and in the client's report.", "سُجّل في سجل الرحلة وفي تقرير العميل."), 2)}
      </ul>
      {o.kind === "merge" && <p className="mt-2 text-[13px] text-muted">{tx("You can undo it from the trip's page until the bus reaches the added stops.", "يمكنك التراجع من صفحة الرحلة إلى أن تصل الحافلة إلى المحطات المضافة.")}</p>}
      <button className="btn btn-primary btn-lg mt-5 w-full" onClick={onClose} autoFocus>{tx("Back to today", "العودة إلى اليوم")}</button>
    </div>
  );
}

