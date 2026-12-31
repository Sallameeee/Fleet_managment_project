"use client";

// Tap a line, see who is free, pick. Free people first, then tight ones, then
// everyone who is already on another line (picking one of those is a swap),
// then the ones who are off, with the reason. Notes the dispatcher saved about
// a driver or a client show up here, where they matter.

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Avatar, Bus as Plate, Chip, Ic, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { LICENCE_SEATS, alive, clock, fitOf, fold, match, phoneShow, shortName, type Bus, type Change, type Driver, type Insights, type Refs, type Row } from "@/lib/transport";
import { fleet, offText } from "./words";

export type Cand = { id: string; group: "free" | "then" | "tight" | "swap" | "off"; other?: Row; note?: string; warn?: string; best?: boolean; score: number; hay: string };

/** Everyone, for these trips, with why or why not. */
export function driverCands(refs: Refs, rows: Row[], take: Row[], day: string, ins: Insights | null, tx: (e: string, a: string) => string, lang: string, busId?: string | null): Cand[] {
  const ids = new Set(take.map((t) => t.id));
  const by = new Map<string, Row[]>();
  for (const r of rows) if (alive(r) && r.driver_id && !ids.has(r.id)) by.set(r.driver_id, [...(by.get(r.driver_id) ?? []), r]);
  const turn = refs.raw.settings.turnaround_min;
  const line = take[0]?.line_id ?? null, client = take[0]?.client_id ?? null;
  const seats = busId ? refs.bus.get(busId)?.seats ?? 0 : 0, till = Math.max(...take.map((t) => t.depart_min + t.duration_min));
  return refs.drivers.map((d) => {
    const mine = by.get(d.id) ?? [];
    const off = refs.driverOff(d.id, day, till);
    const f = fitOf(mine, take, refs, turn);
    const p = refs.pref(d.id, line, client);
    const fam = (line && ins?.fam[line]?.[d.id]) || 0;
    let score = fam ? 12 + Math.min(fam, 20) : 0;
    if (p?.kind === "prefer") score += 40;
    if (p?.kind === "avoid") score -= 40;
    if (p?.kind === "never") score -= 90;
    score += ((ins?.rating[d.id] ?? 80) - 80) * 0.3;
    const warn = p?.kind === "never" ? tx("Not allowed here", "ممنوع هنا") : p?.kind === "avoid" ? tx("Better avoided here", "يُفضَّل تجنبه هنا")
      : d.licence_expiry && d.licence_expiry < day ? tx("Licence expired", "رخصته منتهية") : seats && d.licence_type && seats > (LICENCE_SEATS[d.licence_type] ?? 200) ? tx("Licence too small for this bus", fleet(refs).small) : undefined;
    const note = p?.kind === "prefer" ? tx("Preferred here", "مفضَّل هنا") : fam ? tx(`Drove it ${fam} times`, `قاده ${num(fam, lang)} مرة`) : p?.note ?? undefined;
    const group: Cand["group"] = off ? "off" : f.fit === "busy" ? "swap" : f.fit === "tight" ? "tight" : mine.length ? "then" : "free";
    return { id: d.id, group, other: f.other, note: off ? offText(off, tx, lang) : note, warn, score, hay: fold(`${d.name} ${d.phone ?? ""} ${d.contractor ?? ""} ${d.home_name ?? ""}`) };
  });
}

export function busCands(refs: Refs, rows: Row[], take: Row[], day: string, tx: (e: string, a: string) => string, lang: string): Cand[] {
  const ids = new Set(take.map((t) => t.id));
  const by = new Map<string, Row[]>();
  for (const r of rows) if (alive(r) && r.vehicle_id && !ids.has(r.id)) by.set(r.vehicle_id, [...(by.get(r.vehicle_id) ?? []), r]);
  const want = Math.max(0, ...take.map((t) => Math.max(t.expected ?? 0, t.min_seats ?? 0)));
  const turn = refs.raw.settings.turnaround_min;
  return refs.buses.map((b) => {
    const mine = by.get(b.id) ?? [];
    const off = refs.busOff(b.id, day, Math.max(...take.map((t) => t.depart_min + t.duration_min)));
    const f = fitOf(mine, take, refs, turn);
    const small = b.seats !== null && want > 0 && b.seats < want;
    return {
      id: b.id, group: off ? "off" : f.fit === "busy" ? "swap" : f.fit === "tight" ? "tight" : mine.length ? "then" : "free", other: f.other,
      note: off ? offText(off, tx, lang) : undefined, warn: small ? tx(`${b.seats} seats, needs ${want}`, `${num(b.seats, lang)} مقعدًا والمطلوب ${num(want, lang)}`) : undefined,
      score: small ? -60 : -Math.max(0, (b.seats ?? 0) - want) * 0.5, hay: fold(`${b.no} ${b.plate ?? ""} ${b.contractor ?? ""} ${b.model ?? ""}`),
    } as Cand;
  });
}

const ORDER: Cand["group"][] = ["free", "then", "tight", "swap", "off"];

export function rank(cands: Cand[], q: string): Cand[] {
  const s = fold(q);
  return cands.map((c) => ({ c, m: match(c.hay, s) })).filter((x) => x.m > 0)
    .sort((a, b) => ORDER.indexOf(a.c.group) - ORDER.indexOf(b.c.group) || (s ? b.m - a.m : 0) || b.c.score - a.c.score || a.c.hay.localeCompare(b.c.hay)).map((x) => x.c);
}

/* ------------------------------------------------------- what a pick does --- */

/** What is handed over together: both trips of a line, or a single trip that has no line. */
const both = (r: Row) => r.line_id ?? r.id;

/** The changes for giving `take` to a driver: with their bus or not, swapping when he is on another line. */
export function giveDriver(refs: Refs, rows: Row[], take: Row[], did: string | null, day: string, withBus: boolean): { changes: Change[]; swapped?: Row[] } {
  const out = new Map<string, Partial<Row>>();
  const set = (r: Row, s: Partial<Row>) => out.set(r.id, { ...(out.get(r.id) ?? {}), ...s });
  const ids = new Set(take.map((t) => t.id));
  for (const t of take) set(t, { driver_id: did });
  if (!did) return { changes: [...out].map(([id, s]) => ({ id, set: s })) };
  const his = rows.filter((r) => alive(r) && r.driver_id === did && !ids.has(r.id));
  const clash = his.filter((r) => take.some((t) => r.depart_min < t.depart_min + t.duration_min && t.depart_min < r.depart_min + r.duration_min));
  const lines = new Set(clash.map(both));
  const give = clash.length ? his.filter((r) => lines.has(both(r))) : [];
  const from = take.find((t) => t.driver_id && t.driver_id !== did)?.driver_id ?? null;
  const fromBus = take.find((t) => t.vehicle_id)?.vehicle_id ?? null;
  for (const r of give) set(r, { driver_id: from });
  if (withBus) {
    const now = give[0]?.vehicle_id ?? his[0]?.vehicle_id ?? null;
    let bus = now ?? refs.own(did);
    if (bus && refs.busOff(bus, day)) bus = null;
    if (bus && !now) {                                   // his usual bus may be out with someone else
      const used = rows.filter((r) => alive(r) && r.vehicle_id === bus && !ids.has(r.id));
      if (used.some((r) => take.some((t) => r.depart_min < t.depart_min + t.duration_min && t.depart_min < r.depart_min + r.duration_min))) bus = null;
    }
    if (bus) {
      for (const t of take) if (t.vehicle_id !== bus) set(t, { vehicle_id: bus });
      for (const r of give) if (from && fromBus) set(r, { vehicle_id: fromBus });
    }
  }
  return { changes: [...out].map(([id, s]) => ({ id, set: s })), swapped: give.length ? give : undefined };
}

export function giveBus(rows: Row[], take: Row[], vid: string | null): { changes: Change[]; swapped?: Row[] } {
  const ids = new Set(take.map((t) => t.id));
  const out: Change[] = take.map((t) => ({ id: t.id, set: { vehicle_id: vid } }));
  if (!vid) return { changes: out };
  const its = rows.filter((r) => alive(r) && r.vehicle_id === vid && !ids.has(r.id));
  const clash = its.filter((r) => take.some((t) => r.depart_min < t.depart_min + t.duration_min && t.depart_min < r.depart_min + r.duration_min));
  const lines = new Set(clash.map(both));
  const give = clash.length ? its.filter((r) => lines.has(both(r))) : [];
  const from = take.find((t) => t.vehicle_id && t.vehicle_id !== vid)?.vehicle_id ?? null;
  for (const r of give) out.push({ id: r.id, set: { vehicle_id: from } });
  return { changes: out, swapped: give.length ? give : undefined };
}

/** Two lines exchange people (and buses): what a drag from line to line does. */
export function swapLines(a: Row[], b: Row[], what: "driver" | "bus" | "both"): Change[] {
  const get = (rs: Row[]) => ({ driver_id: rs.find((r) => r.driver_id)?.driver_id ?? null, vehicle_id: rs.find((r) => r.vehicle_id)?.vehicle_id ?? null });
  const x = get(a), y = get(b);
  const pick = (v: { driver_id: string | null; vehicle_id: string | null }): Partial<Row> => (what === "driver" ? { driver_id: v.driver_id } : what === "bus" ? { vehicle_id: v.vehicle_id } : v);
  return [...a.map((r) => ({ id: r.id, set: pick(y) })), ...b.map((r) => ({ id: r.id, set: pick(x) }))];
}

export function useWithBus(): [boolean, (v: boolean) => void] {
  const [v, setV] = useState(true);
  useEffect(() => { try { setV(localStorage.getItem("tr_with_bus") !== "0"); } catch { /* private window */ } }, []);
  return [v, (x) => { setV(x); try { localStorage.setItem("tr_with_bus", x ? "1" : "0"); } catch { /* same */ } }];
}

/* ------------------------------------------------------------- the panel --- */

export function Picker({ kind, refs, rows, take, day, ins, onPick, onClose, withBus, setWithBus, top }: {
  kind: "driver" | "bus"; refs: Refs; rows: Row[]; take: Row[]; day: string; ins: Insights | null; onPick: (id: string | null) => void; onClose: () => void; withBus: boolean; setWithBus: (v: boolean) => void; top?: ReactNode;
}) {
  const { tx, lang } = useT();
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const cands = useMemo(() => (kind === "driver" ? driverCands(refs, rows, take, day, ins, tx, lang, withBus ? null : take[0]?.vehicle_id) : busCands(refs, rows, take, day, tx, lang)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [kind, refs, rows, take, day, ins, lang, withBus]);
  const cur = kind === "driver" ? take[0]?.driver_id : take[0]?.vehicle_id;
  const list = useMemo(() => rank(cands, q).filter((c) => c.id !== cur), [cands, q, cur]);
  useEffect(() => setAt(0), [q]);
  useEffect(() => { box.current?.querySelector(".is-active")?.scrollIntoView({ block: "nearest" }); }, [at]);
  const title: Record<Cand["group"], string> = {
    free: kind === "driver" ? tx("Free all day", "متفرغون اليوم كله") : tx("Free all day", "متاحة اليوم كله"), then: tx("Free at this time", kind === "driver" ? "متفرغون في هذا الوقت" : "متاحة في هذا الوقت"),
    tight: tx("Possible, but the time is tight", "ممكن، لكن الوقت ضيق"), swap: tx("On another line now (swap)", "على خط آخر الآن (تبديل)"), off: tx("Not available", kind === "driver" ? "غير متاحين" : "غير متاحة"),
  };
  const notes = refs.notes(take[0]?.line_id ?? null, take[0]?.client_id ?? null);
  return (
    <div className="flex max-h-[min(560px,72vh)] w-[372px] max-w-[92vw] flex-col">
      <div className="border-b border-line p-2.5">
        {top}
        <div className="relative">
          <Ic n="search" size={15} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-faint" />
          <input autoFocus data-focus value={q} onChange={(e) => setQ(e.target.value)} className="field field-sm !h-[34px] !ps-8" placeholder={kind === "driver" ? tx("Driver's name or phone", "اسم السائق أو هاتفه") : tx("Bus number or plate", `رقم ${fleet(refs).the} أو اللوحة`)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setAt((x) => Math.min(list.length - 1, x + 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setAt((x) => Math.max(0, x - 1)); }
              else if (e.key === "Enter") { e.preventDefault(); const c = list[at]; if (c && c.group !== "off") onPick(c.id); }
              else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); }
            }} />
        </div>
        {kind === "driver" && (
          <label className="mt-2 flex cursor-pointer items-center gap-2 px-0.5 text-[13px] text-muted">
            <input type="checkbox" checked={withBus} onChange={(e) => setWithBus(e.target.checked)} />
            {tx("The bus moves with its driver", fleet(refs).moves)}
          </label>
        )}
        {notes.map((n) => <p key={n.id} className="mt-2 flex gap-1.5 px-0.5 text-[13px] text-warn"><Ic n="info" size={14} className="mt-0.5" />{n.note}</p>)}
      </div>
      <div ref={box} className="min-h-0 flex-1 overflow-y-auto py-1.5">
        {list.map((c, i) => (
          <div key={c.id}>
            {(i === 0 || list[i - 1].group !== c.group) && <p className="px-3 pb-1 pt-2 text-[13px] text-faint">{title[c.group]} <span className="tnum">{num(list.filter((x) => x.group === c.group).length, lang)}</span></p>}
            <button type="button" disabled={c.group === "off"} onMouseMove={() => setAt(i)} onClick={() => onPick(c.id)} className={cx("pop-item !items-start !py-1.5", i === at && c.group !== "off" && "is-active", c.group === "off" && "opacity-60")}>
              {kind === "driver" ? <DriverLine d={refs.driver.get(c.id)!} c={c} refs={refs} /> : <BusLine b={refs.bus.get(c.id)!} c={c} refs={refs} />}
            </button>
          </div>
        ))}
        {!list.length && <p className="px-4 py-6 text-[13px] text-muted">{tx("Nobody matches this search.", "لا نتائج لهذا البحث.")}</p>}
      </div>
      {cur && (
        <div className="border-t border-line p-1.5">
          <button type="button" className="pop-item rounded-[5px]" onClick={() => onPick(null)}><Ic n="close" size={15} className="text-muted" />{kind === "driver" ? tx("Leave the line without a driver", refs.sites.length ? "اتركها بلا سائق" : "اترك الخط بلا سائق") : tx("Leave the line without a bus", refs.sites.length ? `اتركها ${fleet(refs).none}` : "اترك الخط بلا حافلة")}</button>
        </div>
      )}
    </div>
  );
}

const where = (r: Row | undefined, refs: Refs, lang: string) => (r ? `${refs.nameOf(r)}${lang === "ar" ? "، " : ", "}${clock(r.depart_min, lang)}` : "");

function DriverLine({ d, c, refs }: { d: Driver; c: Cand; refs: Refs }) {
  const { lang } = useT();
  const bus = refs.bus.get(refs.own(d.id) ?? "");
  return (
    <>
      <Avatar name={d.name} size={28} />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2"><bdi className="truncate font-medium text-fg">{d.name}</bdi>{bus && c.group !== "swap" && c.group !== "off" && <Plate n={bus.no} />}</span>
        <span className="block truncate text-[13px] text-muted">
          {c.warn ? <span className="text-warn">{c.warn}</span> : c.group === "swap" || c.group === "tight" ? where(c.other, refs, lang) : c.note ?? [d.home_name, phoneShow(d.phone)].filter(Boolean)[0]}
        </span>
      </span>
      {c.group === "swap" && <Ic n="refresh" size={14} className="mt-1.5 text-faint" />}
    </>
  );
}

function BusLine({ b, c, refs }: { b: Bus; c: Cand; refs: Refs }) {
  const { tx, lang } = useT();
  return (
    <>
      <span className="w-[44px] shrink-0 pt-0.5"><Plate n={b.no} /></span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-fg">{b.seats ? tx(`${b.seats} seats`, `${num(b.seats, lang)} مقعدًا`) : tx("Seats unknown", "المقاعد غير معروفة")}{b.model ? <span className="text-muted">{lang === "ar" ? "، " : ", "}{b.model}</span> : null}</span>
        <span className="block truncate text-[13px] text-muted">{c.warn ? <span className="text-warn">{c.warn}</span> : c.group === "swap" || c.group === "tight" ? where(c.other, refs, lang) : c.note ?? b.plate}</span>
      </span>
      {c.group === "swap" && <Ic n="refresh" size={14} className="mt-1 text-faint" />}
    </>
  );
}

export { Chip, shortName };
