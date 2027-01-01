"use client";

// The stations of a sheet company: what the server says of the saved lines and of each trip of a day, and how a trip's stations are
// shown: in order, each with its people and the time the bus is there, then the time it reaches the end. The times are estimates, and a
// station without a place has none.

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import { Dialog, Ic, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { clock, type Refs, type Row } from "@/lib/transport";
import type { Fit, MapLine, MapStop } from "./map";
import { useGet, useTransport } from "./store";
import { minutes, peopleN } from "./words";

const FleetMap = dynamic(() => import("./map"), { ssr: false });
const sep = (l: string) => (l === "ar" ? "، " : ", ");

export type Station = { id?: string; name: string; also?: string[]; lat: number | null; lng: number | null; sure: boolean; note: string | null };
export type SiteLine = { id: string; site_id: string; name: string; zones: string[]; stops: Station[]; road: { coords: [number, number][]; km: number; rough: boolean } | null; rev: number; by?: string | null; at: string };
export type TripStop = { name: string; n: number; zone: string | null; lat: number | null; lng: number | null; at: number | null; state: "sure" | "review" | "none" | "off_line" | "no_line" };
export type TripStops = { stops: TripStop[]; end: number; over: number; lines: string[]; timed: boolean };

/** The stations of every trip of a day, by trip. */
export const useStations = (day: string, on: boolean) => useGet<{ trips: Record<string, TripStops> }>(on ? `/stations/day/${day}` : null);

/** What a trip has to be given so that its stations fit in it, or null when they do. */
export function fits(t: TripStops, r: Row): { depart_min: number; duration_min: number } | null {
  if (t.over <= 0) return null;
  return r.direction === "in" ? { depart_min: Math.max(0, r.depart_min - t.over), duration_min: r.duration_min + t.over } : { depart_min: r.depart_min, duration_min: r.duration_min + t.over };
}

/** add: minutes by which a proposal moves the trip. onFit: the person gives the trip the time its stations need. */
export function StopList({ t, r, refs, add = 0, onFit }: { t: TripStops; r: Row; refs: Refs; add?: number; onFit?: (s: { depart_min: number; duration_min: number }) => void }) {
  const { tx, lang } = useT();
  const [map, setMap] = useState(false);
  const inn = r.direction === "in", site = refs.site.get(r.site_id ?? "")?.name ?? "", fit = fits(t, r);
  const bare = [...new Set(t.stops.filter((s) => s.state === "no_line").map((s) => s.zone ?? ""))], some = t.stops.some((s) => s.at !== null);
  const why = (s: TripStop) => (s.state === "none" ? tx("Its place is not known, so its time is not available", "موقعها غير محدد، فوقتها غير متاح") : s.state === "off_line" ? tx("Not on the saved line, so its time is not available", "ليست على الخط المحفوظ، فوقتها غير متاح") : s.state === "review" ? tx("Its place needs checking", "موقعها يحتاج مراجعة") : null);
  const End = ({ at, word }: { at: number; word: string }) => <li className="flex gap-3 py-1.5"><span className="w-[72px] shrink-0 tnum text-fg">{clock(at + add, lang)}</span><span className="min-w-0 flex-1 text-fg">{word}{site && <>{sep(lang)}<bdi>{site}</bdi></>}</span></li>;
  return (
    <div className="text-[13.5px]">
      <ol>
        {!inn && <End at={r.depart_min} word={tx("Leaves", "التحرك")} />}
        {t.stops.map((s, i) => (
          <li key={i} className="flex gap-3 py-1.5">
            <span className={cx("w-[72px] shrink-0 tnum", s.at === null ? "text-faint" : "text-fg")}>{s.at === null ? "–" : clock(s.at + add, lang)}</span>
            <span className="min-w-0 flex-1"><bdi className="text-body">{s.name}</bdi>{why(s) && <span className="block text-[13px] text-warn">{why(s)}</span>}</span>
            <span className="shrink-0 tnum text-muted">{peopleN(s.n, lang)}</span>
          </li>))}
        {inn && <End at={t.end} word={tx("Arrives", "الوصول")} />}
      </ol>
      {bare.length > 0 && <p className="mt-1 text-[13px] text-warn">{tx(`No line is saved for ${bare.map((z) => refs.zone.get(z)?.name ?? "").join(", ")}: the order and the times of these stations are not available.`, `لا يوجد خط محفوظ لـ${bare.map((z) => refs.zone.get(z)?.name ?? "المنطقة").join(" و")}، فترتيب هذه المحطات وأوقاتها غير متاحين.`)}</p>}
      {fit && <p className="mt-1.5 text-[13px] text-warn">{inn ? tx(`The stations need ${minutes(t.over, "en")} more than the trip has: the first one is at ${clock(fit.depart_min + add, "en")}, and the trip leaves at ${clock(r.depart_min + add, "en")}.`, `المحطات تحتاج ${minutes(t.over, lang)} أكثر من مدة الرحلة: أول محطة ${clock(fit.depart_min + add, lang)} والتحرك المكتوب ${clock(r.depart_min + add, lang)}.`) : tx(`The last station is ${minutes(t.over, "en")} after the time the trip ends.`, `آخر محطة بعد نهاية الرحلة المكتوبة بنحو ${minutes(t.over, lang)}.`)}
        {onFit && <button type="button" className="link ms-2" onClick={() => onFit(fit)}>{inn ? tx(`Leave at ${clock(fit.depart_min, "en")}`, `اجعل التحرك ${clock(fit.depart_min, lang)}`) : tx(`End at ${clock(fit.depart_min + fit.duration_min, "en")}`, `اجعل نهايتها ${clock(fit.depart_min + fit.duration_min, lang)}`)}</button>}</p>}
      {(some || t.lines.length > 0) && <p className="mt-1.5 flex flex-wrap items-center gap-x-4 text-[13px] text-muted">{some && <span>{tx("The times are estimates", "المواعيد تقديرية")}</span>}{t.lines.length > 0 && <button type="button" className="link inline-flex items-center gap-1" onClick={() => setMap(true)}><Ic n="map" size={13} />{tx("On the map", "على الخريطة")}</button>}</p>}
      {map && <TripMap t={t} r={r} title={refs.nameOf(r)} onClose={() => setMap(false)} />}
    </div>
  );
}

/** What stands on the map for one line: its road, its stations (the uncertain ones in amber) and the work site. */
export function useDrawn(ls: SiteLine[], refs: Refs, lang: string, mine?: (name: string) => boolean): { lines: MapLine[]; stops: MapStop[]; fit: Fit | null } {
  return useMemo(() => {
    const lines: MapLine[] = ls.filter((l) => l.road).map((l) => ({ id: l.id, coords: l.road!.coords, tone: l.road!.rough ? "soft" : "main" }));
    const stops: MapStop[] = ls.flatMap((l) => l.stops.flatMap((s, i) => (s.lat === null || s.lng === null ? [] : [{ id: `${l.id}:${s.id ?? i}`, lat: s.lat, lng: s.lng, label: `${num(i + 1, lang)}. ${s.name}`, tone: !s.sure ? "late" as const : !mine || mine(s.name) ? "main" as const : "soft" as const, big: !mine || mine(s.name) }])));
    for (const id of new Set(ls.map((l) => l.site_id))) { const s = refs.site.get(id); if (s?.lat != null && s.lng != null) stops.push({ id: `site:${id}`, lat: s.lat, lng: s.lng, label: s.name, tone: "done", big: true }); }
    const pts = [...stops.map((s) => [s.lng, s.lat] as [number, number]), ...lines.flatMap((l) => l.coords)];
    return { lines, stops, fit: pts.length ? { key: `${ls.map((l) => `${l.id}${l.rev}`).join()}`, pts, pad: 46, max: 14 } : null };
  }, [ls, refs, lang, mine]);
}

export function LineMap({ ls, mine, className = "h-[420px]" }: { ls: SiteLine[]; mine?: (name: string) => boolean; className?: string }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const d = useDrawn(ls, refs, lang, mine), review = ls.some((l) => l.stops.some((s) => s.lat !== null && !s.sure)), lost = ls.flatMap((l) => l.stops.filter((s) => s.lat === null));
  return (
    <>
      <div className={cx("relative overflow-hidden rounded-[8px] border border-line", className)}><FleetMap buses={[]} lines={d.lines} stops={d.stops} fit={d.fit} /></div>
      <ul className="mt-2 space-y-1 text-[13px] text-muted">
        {review && <li><span className="me-1.5 inline-block h-2.5 w-2.5 rounded-full border-2 border-[rgb(var(--warn))] align-[-1px]" />{tx("An amber station needs its place checked", "المحطة البرتقالية موقعها يحتاج مراجعة")}</li>}
        {lost.length > 0 && <li className="text-warn">{tx("Without a place, so not on the map: ", "بلا موقع، فليست على الخريطة: ")}{lost.map((s) => s.name).join("، ")}</li>}
        {ls.some((l) => l.road?.rough) && <li className="text-warn">{tx("The road could not be read from the map: straight lines stand for it. Save the line again to read it.", "تعذرت قراءة الطريق من الخريطة، فالخط مرسوم مستقيمًا. احفظ الخط من جديد لقراءته.")}</li>}
      </ul>
    </>
  );
}

function TripMap({ t, r, title, onClose }: { t: TripStops; r: Row; title: string; onClose: () => void }) {
  const { tx, lang } = useT();
  const all = useGet<{ lines: SiteLine[] }>("/stations");
  const ls = useMemo(() => (all.data?.lines ?? []).filter((l) => t.lines.includes(l.id)), [all.data, t.lines]);
  // Escape closes the map only, and not the trip under it
  const shut = useRef(onClose);
  shut.current = onClose;
  useEffect(() => { const k = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); shut.current(); } }; window.addEventListener("keydown", k, true); return () => window.removeEventListener("keydown", k, true); }, []);
  const names = useMemo(() => new Set(t.stops.filter((s) => s.state !== "no_line" && s.state !== "off_line").map((s) => s.name)), [t]), mine = useMemo(() => (n: string) => names.has(n), [names]);
  return (
    <Dialog open onClose={onClose} size="lg" title={<>{title}{ls.length > 0 && <span className="ms-2 text-[13.5px] font-normal text-muted">{ls.map((l) => l.name).join(sep(lang))}{ls.length === 1 && ls[0].road ? <>{sep(lang)}{tx(`${num(ls[0].road.km, "en", 0)} km`, `${num(ls[0].road.km, lang, 0)} كم`)}</> : null}</span>}</>}>
      {ls.length > 0 ? <LineMap ls={ls} mine={mine} /> : <div className="h-[420px]" />}
      {r.direction === "out" && <p className="mt-1 text-[13px] text-muted">{tx("On the way home the bus passes the same stations in the opposite order.", "في الانصراف تمر السيارة بالمحطات نفسها بالترتيب العكسي.")}</p>}
    </Dialog>
  );
}
