"use client";

// Who is busy and who is free on a day, and at what hours. It reads the same
// plan as the drivers' days beside it and changes nothing: a driver is busy
// while he drives, with people or on the empty road to his next trip, and free
// for the rest of the hours the office wrote for him.

import { useMemo, useState } from "react";
import { Bus as Plate, Dot, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { clock, fromInput, toInput, type Refs, type Row } from "@/lib/transport";
import { noHours, type Proposal } from "./dispatch";
import { driversN, hoursText, offText } from "./words";

type Span = { a: number; b: number };
type Busy = Span & { trip: string; empty: boolean };
type Who = { id: string; name: string; bus: string | null; hours: Span[]; busy: Busy[]; free: Span[]; off: string | null; bare: boolean };
/** A shorter pause than this is not worth a trip, so it is not called free. */
const SHORT = 30;

/** His written hours inside this plan day. A night driver has the end of one night and the start of the next. */
function hoursOf(start: number | null | undefined, end: number | null | undefined, cut: number): Span[] {
  if (start == null || end == null || end <= start) return [];
  return [-1440, 0, 1440].map((d) => ({ a: Math.max(cut, start + d), b: Math.min(cut + 1440, end + d) })).filter((s) => s.b - s.a >= SHORT);
}

export function whoIsFree(p: Proposal, refs: Refs, day: string): Who[] {
  const cut = refs.raw.settings.sheet?.cutoff_min ?? 180, busy = new Map<string, Busy[]>();
  for (const d of p.duties) for (const t of d.trips) busy.set(d.driver, [...(busy.get(d.driver) ?? []), ...(t.drive_min >= 1 ? [{ a: t.start_min - t.drive_min, b: t.start_min, trip: t.trip, empty: true }] : []), { a: t.start_min, b: t.end_min, trip: t.trip, empty: false }]);
  return refs.drivers.filter((d) => d.status === "active" || busy.has(d.id)).map((d): Who => {
    const mine = (busy.get(d.id) ?? []).sort((x, y) => x.a - y.a), away = refs.driverOff(d.id, day), hours = away ? [] : hoursOf(d.work_start_min, d.work_end_max ?? d.work_end_min, cut), free: Span[] = [];
    for (const h of hours) {
      let at = h.a;
      for (const b of mine) { if (b.a - at >= SHORT && b.a <= h.b) free.push({ a: at, b: b.a }); at = Math.max(at, b.b); }
      if (h.b - at >= SHORT) free.push({ a: at, b: h.b });
    }
    return { id: d.id, name: d.name, bus: p.duties.find((x) => x.driver === d.id && x.bus)?.bus ?? refs.own(d.id), hours, busy: mine, free, off: away ? "off" : null, bare: noHours(refs, d.id) };
  });
}

const total = (xs: Span[]) => xs.reduce((n, x) => n + x.b - x.a, 0);

export function Free({ p, refs, rowOf, day, onOpen, onPerson }: { p: Proposal; refs: Refs; rowOf: (id: string) => Row | undefined; day: string; onOpen: (driver: string) => void; onPerson: (driver: string) => void }) {
  const { tx, lang } = useT();
  const [at, setAt] = useState<number | null>(null);
  const cut = refs.raw.settings.sheet?.cutoff_min ?? 180, sep = lang === "ar" ? "، " : ", ";
  const all = useMemo(() => whoIsFree(p, refs, day), [p, refs, day]);
  const span = (s: Span) => tx(`${clock(s.a, "en")} to ${clock(s.b, "en")}`, `${clock(s.a, lang)} إلى ${clock(s.b, lang)}`);
  const inside = (s: Span) => at !== null && s.a <= at && at < s.b;
  const now = (w: Who) => w.busy.find(inside), idle = (w: Who) => w.free.find(inside);
  const list = [...all].sort((x, y) => total(y.free) - total(x.free) || x.name.localeCompare(y.name, "ar"));
  const free = at === null ? list.filter((w) => w.free.length) : list.filter((w) => idle(w)).sort((x, y) => idle(y)!.b - idle(x)!.b), busy = at === null ? list.filter((w) => !w.free.length && w.busy.length) : list.filter((w) => !idle(w) && now(w));
  const rest = list.filter((w) => !free.includes(w) && !busy.includes(w));
  const merged = (w: Who) => w.busy.reduce<Span[]>((out, b) => { const l = out[out.length - 1]; if (l && b.a <= l.b + 1) l.b = Math.max(l.b, b.b); else out.push({ a: b.a, b: b.b }); return out; }, []);
  const why = (w: Who) => { const d = refs.driver.get(w.id)!; return w.off ? offText(refs.driverOff(w.id, day), tx, lang) : w.bare ? tx("Working hours are not written", "ساعات عمله غير مكتوبة") : at !== null ? (w.hours.some(inside) ? tx("Between two trips, less than half an hour", "بين رحلتين، أقل من نصف ساعة") : tx(`Outside their hours (${hoursText(d, tx, "en")})`, `خارج ساعات عمله (${hoursText(d, tx, lang)})`)) : tx("No free time in their hours", "لا وقت متاح في ساعات عمله"); };
  const Line = ({ w, children, tone }: { w: Who; children: React.ReactNode; tone: "good" | "warn" | "none" }) => (
    <li><button type="button" className="tr-item w-full !border-b-0 text-start hover:bg-hover" onClick={() => (w.busy.length ? onOpen(w.id) : onPerson(w.id))}>
      <Dot tone={tone} hollow={tone === "none"} />
      <span className="min-w-0 flex-1"><span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{w.name}</bdi><Plate n={refs.bus.get(w.bus ?? "")?.no} /></span>
        <span className="block text-[13.5px] text-muted">{children}</span></span></button></li>);
  const Part = ({ title, n, children }: { title: string; n: number; children: React.ReactNode }) => n > 0 ? <section className="mb-8"><h3 className="t-sec mb-1.5">{title}<span className="ms-2 font-normal tnum text-muted">{num(n, lang)}</span></h3><ul>{children}</ul></section> : null;
  return (
    <div>
      <div className="mb-6 flex flex-wrap items-center gap-x-3 gap-y-2 text-[14px]">
        <label className="flex items-center gap-2.5 text-body">{tx("Who is free at", "من المتاح الساعة")}<input type="time" className="field field-sm !w-[130px]" value={at === null ? "" : toInput(at)} onChange={(e) => { const m = fromInput(e.target.value); setAt(m === null ? null : m < cut ? m + 1440 : m); }} /></label>
        {at !== null && <button type="button" className="btn btn-quiet btn-sm" onClick={() => setAt(null)}>{tx("The whole day", "اليوم كله")}</button>}
        {at !== null && <span className="text-muted" role="status">{tx(`${driversN(free.length, "en")} free, ${num(busy.length, "en")} busy`, `${free.length ? driversN(free.length, lang) : "لا أحد"} متاح، و${num(busy.length, lang)} مشغول`)}</span>}
      </div>
      <Part title={at === null ? tx("Free for part of the day", "متاحون في جزء من اليوم") : tx("Free", "متاحون")} n={free.length}>{free.map((w) => (
        <Line key={w.id} w={w} tone="good">
          {at !== null ? <span className="block text-body">{tx(`Free until ${clock(idle(w)!.b, "en")}`, `متاح حتى ${clock(idle(w)!.b, lang)}`)}</span> : <>
            <span className="block text-body">{tx("Free: ", "متاح: ")}{w.free.map(span).join(sep)}</span>
            <span className="block">{w.busy.length ? <>{tx("Busy: ", "مشغول: ")}{merged(w).map(span).join(sep)}</> : tx("No trips that day", "بلا رحلات في هذا اليوم")}</span></>}
        </Line>))}</Part>
      <Part title={at === null ? tx("Busy all day", "مشغولون طوال ساعات عملهم") : tx("Busy", "مشغولون")} n={busy.length}>{busy.map((w) => { const b = at === null ? null : now(w)!; return (
        <Line key={w.id} w={w} tone="warn">{b ? (b.empty ? tx(`On the road to ${refs.nameOf(rowOf(b.trip))}, until ${clock(w.busy.find((x) => x.trip === b.trip && !x.empty)?.b, "en")}`, `في الطريق إلى ${refs.nameOf(rowOf(b.trip))}، حتى ${clock(w.busy.find((x) => x.trip === b.trip && !x.empty)?.b, lang)}`) : tx(`On ${refs.nameOf(rowOf(b.trip))}, until ${clock(b.b, "en")}`, `في رحلة ${refs.nameOf(rowOf(b.trip))}، حتى ${clock(b.b, lang)}`)) : <>{tx("Busy: ", "مشغول: ")}{merged(w).map(span).join(sep)}</>}</Line>); })}</Part>
      <Part title={tx("Not available", "غير متاحين")} n={rest.length}>{rest.map((w) => <Line key={w.id} w={w} tone="none">{why(w)}</Line>)}</Part>
      <p className={cx("text-[13px] text-muted", !list.length && "py-8")}>{list.length ? tx("The empty road to a trip counts as busy. Pauses under half an hour are not shown.", "الطريق بلا ركاب إلى الرحلة محسوب من وقت الانشغال. والفترات الأقل من نصف ساعة لا تظهر.") : tx("Add the drivers first.", "أضف السائقين أولًا.")}</p>
    </div>
  );
}
