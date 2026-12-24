"use client";

// One trip, live and afterwards: what was planned, what happened, where, and
// who changed what. The speed chart, the stops, the timeline and the map all
// point at the same moment: touch one and the others follow.

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bus as Plate, Chip, Dot, ErrorNote, Ic, PageHeader, Section, Sk, cx, num, telHref, type Tone } from "@/components/ui";
import SpeedChart from "@/components/trips/SpeedChart";
import { useT } from "@/lib/i18n";
import { fmtSpan, fmtTime } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { act, clock, dayName, phoneShow, type LiveState, type Row } from "@/lib/transport";
import type { TripTrack } from "@/lib/trips";
import { CoverSheet } from "@/components/transport/cover";
import FleetMap, { type Fit, type MapBus, type MapLine, type MapStop } from "@/components/transport/map";
import { useGet, useTransport } from "@/components/transport/store";
import { DirMark, PROBLEM, after, delayText, dirWord, minutes, stopsN } from "@/components/transport/words";

type Stop = { id: string; name: string; lat: number; lng: number; planned: string | null; arrived: string | null; left: string | null; delta_s: number | null; stood_s: number | null; status: string | null; added: boolean; by?: string; expected?: string | null };
type Ep = { at: string; s: number; peak: number; limit?: number; road?: string | null; lat?: number; lng?: number; peak_at?: string };
type Stand = { at: string; s: number; lat: number; lng: number; near?: string | null; near_m?: number | null; road?: string | null };
type Ev = { at: string; kind: string; [k: string]: unknown };
type Merge = { id: string; status: string; plan_id: string; by: string | null; at: string; can_undo: boolean; helpers: { plan_id: string; line_id: string; driver_id: string; vehicle_id: string; stops: { id: string; name: string; new: number }[]; extra_min?: number; extra_km?: number }[] };
type Detail = {
  trip: Row & { code: string | null; source_gps: string | null; facts: Record<string, unknown> | null };
  now: string; running: boolean; stops: Stop[]; live: LiveState | null; merge?: Merge; route: [number, number][];
  speeding: Ep[]; off_route: Ep[]; stands: Stand[]; gaps: { at: string; s: number }[]; has_limits: boolean;
  totals: { km: number; dur_s: number; moving_s: number; top_kmh: number; top_at: string; avg_kmh: number | null } | null;
  track: { t0: string; t: number[]; lat: number[]; lng: number[]; kmh: number[]; limit: (number | null)[] } | null;
  timeline: Ev[]; near: { prev?: { id: string; plan_date: string } | null; next?: { id: string; plan_date: string } | null };
};

export default function TripPage() {
  const { tx, lang } = useT();
  const { refs, me } = useTransport();
  const { id } = useParams<{ id: string }>();
  const toast = useToast();
  const [live, setLive] = useState(true);
  const { data: d, error, reload } = useGet<Detail & { date?: string }>(`/trips/${id}`, live ? 6000 : 0);
  useEffect(() => { if (d) setLive(d.running || (!d.trip.ended_at && !d.trip.outcome && d.trip.status === "planned")); }, [d]);
  const [at, setAt] = useState<number | null>(null);       // the moment held by the replay or a tap
  const [hover, setHover] = useState<number | null>(null);
  const [play, setPlay] = useState(false);
  const [cover, setCover] = useState(false);
  const [busy, setBusy] = useState(false);
  const [focus, setFocus] = useState<Fit | null>(null);
  const mapBox = useRef<HTMLDivElement>(null);

  const track = useMemo<TripTrack | null>(() => {
    if (!d?.track || d.track.t.length < 2) return null;
    const t0 = new Date(d.track.t0).getTime();
    return { trip_id: id, count: d.track.t.length, total_fixes: d.track.t.length, t: d.track.t.map((x) => t0 + x * 1000), lat: d.track.lat, lng: d.track.lng, kmh: d.track.kmh, limit: d.track.limit, heading: [], gap_ms: 60000, limit_basis: "road", cap_kmh: null, cap_source: null };
  }, [d, id]);
  const spot = useCallback((ms: number) => {
    if (!track) return null;
    let lo = 0, hi = track.t.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (track.t[m] < ms) lo = m + 1; else hi = m; }
    const j = Math.max(1, lo), a = j - 1, w = Math.min(1, Math.max(0, (ms - track.t[a]) / Math.max(1, track.t[j] - track.t[a])));
    const lat = track.lat[a] + (track.lat[j] - track.lat[a]) * w, lng = track.lng[a] + (track.lng[j] - track.lng[a]) * w;
    // heading over the next stretch long enough to have one
    let k = j; while (k < track.t.length - 1 && Math.abs(track.lat[k] - track.lat[a]) + Math.abs(track.lng[k] - track.lng[a]) < 0.0002) k++;
    const hd = (Math.atan2((track.lng[k] - track.lng[a]) * Math.cos((lat * Math.PI) / 180), track.lat[k] - track.lat[a]) * 180) / Math.PI;
    return { lat, lng, hd: (hd + 360) % 360, kmh: track.kmh[lo] ?? 0 };
  }, [track]);

  // replay: the whole trip in about forty seconds
  const pace = track ? Math.max(20, (track.t[track.t.length - 1] - track.t[0]) / 40000) : 30;
  useEffect(() => {
    if (!play || !track) return;
    let raf = 0, last = performance.now();
    const end = track.t[track.t.length - 1];
    const step = (t: number) => {
      const dt = t - last;
      if (dt > 45) { last = t; setAt((x) => { const n = (x ?? track.t[0]) + dt * pace; if (n >= end) { setPlay(false); return end; } return n; }); }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [play, track, pace]);

  const r = d?.trip;
  const cur = hover ?? at ?? (track ? (d!.running ? track.t[track.t.length - 1] : null) : null);
  const line = refs.line.get(r?.line_id ?? ""), client = refs.client.get(r?.client_id ?? ""), driver = refs.driver.get(r?.driver_id ?? ""), bus = refs.bus.get(r?.vehicle_id ?? "");
  const buses = useMemo<MapBus[]>(() => {
    if (!d || !track) return [];
    const p = spot(cur ?? track.t[track.t.length - 1]);
    return p ? [{ id: "me", no: bus?.no ?? "", lat: p.lat, lng: p.lng, hd: p.kmh > 2 ? p.hd : null, tone: "ok", on: true }] : [];
  }, [d, track, cur, spot, bus]);
  const lines = useMemo<MapLine[]>(() => {
    if (!d) return [];
    const out: MapLine[] = [{ id: "plan", coords: d.route.length ? d.route : d.stops.map((s) => [s.lng, s.lat] as [number, number]), tone: "soft", width: track ? 6 : 5 }];
    if (track) {
      out.push({ id: "went", coords: track.t.map((_, i) => [track.lng[i], track.lat[i]] as [number, number]), tone: "main", width: 3 });
      for (const [i, e] of d.speeding.entries()) {
        const a = new Date(e.at).getTime(), b = a + e.s * 1000, c: [number, number][] = [];
        track.t.forEach((t, k) => { if (t >= a - 1500 && t <= b + 1500) c.push([track.lng[k], track.lat[k]]); });
        out.push({ id: `s${i}`, coords: c, tone: "bad", width: 5 });
      }
    }
    return out;
  }, [d, track]);
  const marks = useMemo<MapStop[]>(() => (!d ? [] : [
    ...d.stops.map((s, i) => ({ id: s.id, lat: s.lat, lng: s.lng, label: s.name, big: i === 0 || i === d.stops.length - 1, tone: (s.added ? "add" : s.arrived ? "done" : s.status === "skipped" ? "bad" : "main") as MapStop["tone"] })),
    ...d.stands.filter((s) => s.s >= 120).map((s, i) => ({ id: `w${i}`, lat: s.lat, lng: s.lng, label: tx(`Stood ${minutes(s.s / 60, "en")}`, `توقف ${minutes(s.s / 60, lang)}`), tone: "late" as const })),
  ]), [d, tx, lang]);
  const fit = useMemo<Fit | null>(() => focus ?? (d ? { key: `${id}`, pts: [...d.stops.map((s) => [s.lng, s.lat] as [number, number]), ...(track ? track.t.filter((_, i) => i % 12 === 0).map((_, i) => [track.lng[i * 12], track.lat[i * 12]] as [number, number]) : [])], pad: 50, max: 14 } : null), [d, track, id, focus]);

  const show = (iso?: string | null, lat?: number, lng?: number, scroll = true) => {
    if (iso && track) { setPlay(false); setAt(new Date(iso).getTime()); }
    if (lat != null && lng != null) setFocus({ key: `${iso}${lat}`, pts: [[lng - 0.006, lat - 0.004], [lng + 0.006, lat + 0.004]], max: 15 });
    if (scroll && mapBox.current && mapBox.current.getBoundingClientRect().bottom < 200) mapBox.current.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const undo = async () => {
    if (!d?.merge) return;
    setBusy(true);
    try { await act(`/merges/${d.merge.id}/undo`); toast.success(tx("The merge was undone. Both drivers were told.", "تم التراجع عن الدمج، وأُبلغ السائقان.")); await reload(); } catch (e) { toast.error((e as Error).message); }
    setBusy(false);
  };

  if (error && !d) return <><PageHeader title={tx("Trip", "الرحلة")} back={{ href: "/transport/trips", label: tx("Trips", "الرحلات") }} /><ErrorNote onRetry={() => void reload()}>{error}</ErrorNote></>;
  if (!d || !r) return <div className="space-y-6 pt-4"><Sk w={320} h={26} /><Sk w={480} /><div className="grid gap-6 xl:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)]"><Sk w="100%" h={420} /><Sk w="100%" h={420} /></div></div>;

  const day = (d as unknown as { trip: { plan_date?: string } }).trip.plan_date ?? "";
  const res = result(d, tx, lang);
  const T = d.totals, comma = lang === "ar" ? "، " : ", ";
  const planEnd = r.depart_min + r.duration_min;
  const near = (x: { id: string; plan_date: string } | null | undefined, label: string, back: boolean) => <Link href={x ? `/transport/trips/${x.id}` : "#"} aria-disabled={!x} title={x ? dayName(x.plan_date, lang) : undefined} className={cx("btn btn-line", !x && "pointer-events-none opacity-40")}>{back && <Ic n="back" size={15} />}{label}{!back && <Ic n="next" size={15} />}</Link>;
  return (
    <>
      <PageHeader back={{ href: "/transport/trips", label: tx("Trips", "الرحلات") }}
        title={<span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">{r.name ?? line?.name}<Chip tone={res.tone} live={d.running}>{res.word}</Chip></span>}
        meta={<>{dirWord(r.direction, tx)}{comma}{day ? dayName(day, lang) : ""}{client ? <>{comma}{client.name}</> : null}{r.code ? <>{comma}<bdi className="tnum">{r.code}</bdi></> : null}</>}
        actions={<span className="flex flex-wrap items-center gap-2 print:hidden">{near(d.near.prev, tx("Day before", "اليوم السابق"), true)}{near(d.near.next, tx("Day after", "اليوم التالي"), false)}<button className="btn btn-icon btn-line" onClick={() => window.print()} aria-label={tx("Print", "طباعة")} title={tx("Print", "طباعة")}><Ic n="print" size={16} /></button>
          {me.can_edit && r.status === "planned" && !r.ended_at && !r.outcome && <button className="btn btn-line" onClick={() => setCover(true)}>{tx("Replace the driver", "استبدال السائق")}</button>}</span>} />

      <p className="t-lead mb-4 !text-[21px]">{res.sentence}</p>

      <dl className="mb-6 grid grid-cols-2 gap-x-7 gap-y-4 border-y border-line py-4 text-[14px] sm:grid-cols-3 xl:grid-cols-6">
        <Kv k={tx("Driver", "السائق")}>{driver ? <><bdi className="block truncate">{driver.name}</bdi>{telHref(driver.phone) ? <a className="link block text-[12.5px] tnum" dir="ltr" href={telHref(driver.phone)!}>{phoneShow(driver.phone)}</a> : null}</> : tx("No driver", "بلا سائق")}</Kv>
        <Kv k={tx("Bus", "الحافلة")}>{bus ? <span className="flex items-center gap-2"><Plate n={bus.no} /><bdi className="truncate text-[12.5px] text-muted">{bus.plate}</bdi></span> : tx("No bus", "بلا حافلة")}<span className="block text-[12.5px] text-muted">{d.live?.source === "device" || r.source_gps === "device" ? tx("Tracked by the bus device", "التتبع من جهاز الحافلة") : r.source_gps ? tx("Tracked by the driver's phone", "التتبع من هاتف السائق") : ""}</span></Kv>
        <Kv k={tx("Departure", "التحرك")}><Two plan={clock(r.depart_min, lang)} real={r.started_at ? fmtTime((d.stops[0]?.arrived && d.stops[0].left) || r.started_at, lang) : null} /></Kv>
        <Kv k={tx("Arrival", "الوصول")}><Two plan={clock(planEnd, lang)} real={r.ended_at ? fmtTime(d.stops[d.stops.length - 1]?.arrived ?? r.ended_at, lang) : d.live?.end_eta ? fmtTime(d.live.end_eta, lang) : null} soon={!r.ended_at && !!d.live?.end_eta} /></Kv>
        <Kv k={tx("Time and distance", "المدة والمسافة")}>{T ? <span className="tnum">{fmtSpan(T.dur_s, lang)}<span className="block text-[12.5px] text-muted">{num(T.km, lang, 1)} {tx("km", "كم")}{T.avg_kmh ? `${comma}${tx(`average ${T.avg_kmh} km/h`, `بمتوسط ${num(T.avg_kmh, lang)} كم/س`)}` : ""}</span></span> : <span className="text-muted">{minutes(r.duration_min, lang)} {tx("planned", "في الخطة")}</span>}</Kv>
        <Kv k={tx("Top speed", "أعلى سرعة")}>{T ? <button className="text-start tnum hover:underline" onClick={() => { const p = spot(new Date(T.top_at).getTime()); show(T.top_at, p?.lat, p?.lng); }}>{num(T.top_kmh, lang)} {tx("km/h", "كم/س")}<span className="block text-[12.5px] text-muted">{fmtTime(T.top_at, lang)}</span></button> : "–"}</Kv>
      </dl>

      {d.merge && <MergeNote d={d} undo={me.can_edit ? undo : undefined} busy={busy} />}

      <div className="grid gap-x-7 gap-y-8 xl:grid-cols-[minmax(0,1.75fr)_minmax(320px,1fr)]">
        <div className="min-w-0">
          <div ref={mapBox} className="relative h-[430px] scroll-mt-4 overflow-hidden rounded-[8px] border border-line print:h-[320px]">
            <FleetMap buses={buses} lines={lines} stops={marks} fit={fit} glide={d.running && at === null && hover === null ? 5500 : 0.001} switcher />
            {focus && <button className="map-card absolute start-3 top-3 z-10 px-2.5 py-1.5 text-[12.5px] text-body hover:text-fg print:hidden" onClick={() => setFocus({ ...(fit as Fit), key: `all${Date.now()}`, pts: d.stops.map((s) => [s.lng, s.lat]), pad: 50, max: 14 })}>{tx("Whole line", "الخط كاملًا")}</button>}
            {track && cur != null && <div className="map-card absolute bottom-3 start-3 z-10 px-3 py-2 text-[13px] print:hidden"><span className="font-medium tnum text-fg">{fmtTime(new Date(cur), lang, true)}</span><span className="mx-2 text-line-strong">|</span><span className="tnum">{num(Math.round(spot(cur)?.kmh ?? 0), lang)} {tx("km/h", "كم/س")}</span></div>}
          </div>
          {track ? (
            <div className="mt-4">
              <div className="mb-1 flex flex-wrap items-center gap-x-5 gap-y-1.5">
                <h2 className="t-sec">{tx("Speed", "السرعة")}</h2>
                <button className="btn btn-line btn-sm print:hidden" onClick={() => { if (play) { setPlay(false); return; } const end = track.t[track.t.length - 1]; if (at === null || at >= end - 1000) setAt(track.t[0]); setPlay(true); }}><Ic n="play" size={14} />{play ? tx("Pause", "إيقاف مؤقت") : tx("Replay the trip", "إعادة عرض الرحلة")}</button>
                {at !== null && !play && <button className="link text-[12.5px] print:hidden" onClick={() => setAt(null)}>{d.running ? tx("Back to now", "العودة إلى الآن") : tx("Clear", "مسح")}</button>}
                <span className="ms-auto flex flex-wrap gap-x-4 text-[12.5px] text-muted"><Key c="bg-accent-solid" t={tx("Speed", "السرعة")} /><Key c="bg-bad-solid" t={tx("Above the limit", "أعلى من الحد")} /><Key c="bg-warn-solid" dash t={d.has_limits ? tx("Road limit", "حد الطريق") : tx("Road limit unknown here", "حد الطريق غير معروف هنا")} /></span>
              </div>
              <SpeedChart track={track} cursor={hover ?? at} onSeek={(ms) => { setPlay(false); setAt(ms); }} onHover={(ms) => !play && setHover(ms)} height={190} marks={d.stops.filter((s) => s.arrived).map((s) => ({ at: new Date(s.arrived!).getTime(), color: "rgb(var(--accent-solid))" }))} />
            </div>
          ) : <p className="mt-4 border-y border-line py-5 text-muted">{noTrack(d, tx)}</p>}
        </div>

        <aside className="min-w-0"><Timeline ev={d.timeline} onShow={(e) => show(e.at, e.lat as number | undefined, e.lng as number | undefined)} hasTrack={!!track} /></aside>
      </div>

      <Section title={tx("Stops", "المحطات")} count={d.stops.length} className="mt-9">
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr><th className="w-[30px]" /><th>{tx("Stop", "المحطة")}</th><th>{tx("Planned", "المخطط")}</th><th>{tx("Arrived", "الوصول الفعلي")}</th><th>{tx("Difference", "الفرق")}</th><th>{tx("Stood there", "مدة الوقوف")}</th></tr></thead>
          <tbody>{d.stops.map((s, i) => {
            const eta = !s.arrived && d.live?.next && i >= d.live.next.k ? (d.live.next.id === s.id ? d.live.next.eta : null) : null;
            const tone: Tone = s.arrived ? ((s.delta_s ?? 0) > 600 ? "bad" : (s.delta_s ?? 0) > 300 ? "warn" : "good") : s.status === "skipped" ? "bad" : "none";
            return (
              <tr key={s.id} className={s.arrived && track ? "cursor-pointer" : ""} onClick={() => s.arrived && show(s.arrived, s.lat, s.lng)}>
                <td className="tnum text-faint">{num(i + 1, lang)}</td>
                <td><span className="font-medium text-fg">{s.name}</span>{s.added && <span className="ms-2 text-[12.5px] text-info">{tx("added from another line", "أُضيفت من خط آخر")}</span>}{s.by && <Link className="link ms-2 text-[12.5px]" href={`/transport/trips/${s.by}`} onClick={(e) => e.stopPropagation()}>{tx("by the other bus", "بالحافلة الأخرى")}</Link>}</td>
                <td className="tnum">{s.planned ? fmtTime(s.planned, lang) : "–"}</td>
                <td className="tnum">{s.arrived ? <span className="text-fg">{fmtTime(s.arrived, lang)}{i === 0 && s.left && <span className="ms-2 text-[12.5px] text-muted">{tx(`left ${fmtTime(s.left, "en")}`, `تحركت ${fmtTime(s.left, lang)}`)}</span>}</span> : eta ? <span className="text-muted">{tx("about ", "نحو ")}{fmtTime(eta, lang)}</span> : s.status === "skipped" && !d.running ? <span className="text-bad">{tx("Not served", "لم تصل إليها")}</span> : <span className="text-faint">–</span>}</td>
                <td><span className="inline-flex items-center gap-2">{(s.arrived || s.status === "skipped") && s.delta_s != null ? <><Dot tone={tone} /><span className={tone === "bad" ? "text-bad" : tone === "warn" ? "text-warn" : "text-body"}>{delayText(s.delta_s, tx, lang, 60)}</span></> : <span className="text-faint">–</span>}</span></td>
                <td className="tnum">{s.stood_s != null ? fmtSpan(s.stood_s, lang) : <span className="text-faint">–</span>}</td>
              </tr>
            );
          })}</tbody>
        </table></div>
      </Section>

      <div className="mt-9 grid gap-x-10 gap-y-9 lg:grid-cols-2">
        <Section title={tx("Unplanned stops", "توقفات غير مخططة")} count={d.stands.length || undefined}>
          {d.stands.length ? <ul>{d.stands.map((s, i) => <Item key={i} onClick={track ? () => show(s.at, s.lat, s.lng) : undefined} time={fmtTime(s.at, lang)} main={place(s, tx, lang)} end={fmtSpan(s.s, lang)} />)}</ul> : <p className="border-t border-line py-4 text-muted">{T ? tx("The bus did not stand anywhere between its stops.", "لم تتوقف الحافلة في أي مكان بين محطاتها.") : tx("Known once the bus moves.", "تظهر عند تحرك الحافلة.")}</p>}
        </Section>
        <Section title={tx("Above the speed limit", "تجاوز حد السرعة")} count={d.speeding.length || undefined}>
          {d.speeding.length ? <ul>{d.speeding.map((s, i) => <Item key={i} onClick={() => { const p = spot(new Date(s.peak_at ?? s.at).getTime()); show(s.peak_at ?? s.at, p?.lat, p?.lng); }} time={fmtTime(s.at, lang)} main={<><span className="font-medium tnum text-bad">{num(Math.round(s.peak), lang)} {tx("km/h", "كم/س")}</span> <span className="text-muted">{tx(`where the limit is ${s.limit}`, `والحد ${num(s.limit, lang)}`)}{s.road ? `${comma}${s.road}` : ""}</span></>} end={fmtSpan(s.s, lang)} />)}</ul> : <p className="border-t border-line py-4 text-muted">{!T ? tx("Known once the bus moves.", "تظهر عند تحرك الحافلة.") : d.has_limits ? (track && track.kmh.some((v, i) => v != null && track.limit[i] != null && v > track.limit[i]!) ? tx("No speeding recorded. The few seconds shown in red are too short to count.", "لا تجاوز محسوب. الثواني القليلة الظاهرة بالأحمر أقصر من أن تُحسب.") : tx("The bus stayed within the road's limit.", "التزمت الحافلة بحد السرعة على الطريق.")) : tx("The limits of these roads are not known yet, so speeding is not judged.", "حدود السرعة على هذه الطرق غير معروفة بعد، لذلك لا نحكم على التجاوز.")}</p>}
        </Section>
      </div>
      {cover && <CoverSheet row={{ ...r, base: r.base }} why={tx("Replace the driver", "استبدال السائق")} onClose={() => { setCover(false); void reload(); }} onDone={() => void reload()} />}
    </>
  );
}

const Kv = ({ k, children }: { k: string; children: React.ReactNode }) => <div className="min-w-0"><dt className="mb-0.5 text-[12.5px] text-muted">{k}</dt><dd className="min-w-0 text-fg">{children}</dd></div>;
const Key = ({ c, t, dash }: { c: string; t: string; dash?: boolean }) => <span className="inline-flex items-center gap-1.5"><span className={cx("h-[2.5px] w-4 rounded", c, dash && "opacity-70")} />{t}</span>;
function Two({ plan, real, soon }: { plan: string; real: string | null; soon?: boolean }) {
  const { tx } = useT();
  return <span className="tnum">{real ? <>{soon && <span className="text-muted">{tx("about ", "نحو ")}</span>}{real}</> : plan}<span className="block text-[12.5px] text-muted">{real ? <>{tx("planned ", "المخطط ")}{plan}</> : tx("planned", "في الخطة")}</span></span>;
}
function Item({ time, main, end, onClick }: { time: string; main: React.ReactNode; end: string; onClick?: () => void }) {
  return <li className="border-t border-line last:border-b"><button type="button" disabled={!onClick} onClick={onClick} className="flex w-full items-baseline gap-4 py-2.5 text-start text-[14px] enabled:hover:bg-hover"><span className="w-[74px] shrink-0 text-muted tnum">{time}</span><span className="min-w-0 flex-1">{main}</span><span className="shrink-0 tnum text-fg">{end}</span></button></li>;
}
function place(s: Stand, tx: (e: string, a: string) => string, lang: string): string {
  const near = s.near ? (s.near_m != null && s.near_m > 80 ? tx(`${num(Math.round(s.near_m / 10) * 10, "en")} m from ${s.near}`, `على بعد ${num(Math.round(s.near_m / 10) * 10, lang)} متر من ${s.near}`) : tx(`Near ${s.near}`, `بالقرب من ${s.near}`)) : "";
  return [s.road, near].filter(Boolean).join(lang === "ar" ? "، " : ", ") || tx("On the road", "على الطريق");
}
function noTrack(d: Detail, tx: (e: string, a: string) => string): string {
  if (d.trip.status === "merged") return tx("This line's people were carried by another bus. Its path is on that trip's page.", "نُقل موظفو هذا الخط بحافلة أخرى، ومسارها في صفحة تلك الرحلة.");
  if (d.trip.status === "cancelled") return tx("The trip was cancelled.", "أُلغيت الرحلة.");
  if (d.trip.outcome === "missed") return tx("The trip did not run, so there is no path to show.", "لم تتم الرحلة، فلا يوجد مسار لعرضه.");
  if (d.trip.started_at) return tx("The trip started, but no position has arrived yet.", "بدأت الرحلة، ولم يصل أي موقع بعد.");
  return tx("The path and the speed appear here as soon as the bus moves.", "يظهر المسار والسرعة هنا فور تحرك الحافلة.");
}

function result(d: Detail, tx: (e: string, a: string) => string, lang: string): { tone: Tone; word: string; sentence: string } {
  const r = d.trip, last = d.stops[d.stops.length - 1], f = (r.facts ?? {}) as { delay_s?: number | null };
  if (r.status === "cancelled") return { tone: "none", word: tx("Cancelled", "ملغاة"), sentence: r.cancel_reason ? tx(`Cancelled: ${r.cancel_reason}`, `أُلغيت: ${r.cancel_reason}`) : tx("This trip was cancelled.", "أُلغيت هذه الرحلة.") };
  if (r.status === "merged") return { tone: "info", word: tx("Carried by another line", "نقلها خط آخر"), sentence: tx("Another line's bus served these stops.", "وصلت حافلة خط آخر إلى هذه المحطات.") };
  if (r.outcome === "missed") return { tone: "bad", word: tx("Did not run", "لم تتم"), sentence: tx("Nobody drove this trip.", "لم يقم أحد بهذه الرحلة.") };
  if (r.ended_at || r.outcome) {
    const s = last?.delta_s ?? f.delay_s ?? null, late = r.outcome === "late";
    const to = last?.name ?? "", when = last?.arrived ? fmtTime(last.arrived, lang) : fmtTime(r.ended_at, lang);
    return { tone: late ? "warn" : "good", word: late ? tx("Arrived late", "وصلت متأخرة") : tx("Arrived", "وصلت"), sentence: tx(`Reached ${to} at ${when}${s != null ? `, ${delayText(s, tx, "en").toLowerCase()}` : ""}.`, `وصلت إلى ${to} ${when}${s != null ? `، ${delayText(s, tx, lang)}` : ""}.`) };
  }
  if (d.running && d.live) {
    const n = d.live.next, late = d.live.late;
    if (d.live.lost) return { tone: "warn", word: tx("No signal", "انقطعت الإشارة"), sentence: tx(`No signal since ${fmtTime(d.live.at, "en")}.`, `انقطعت الإشارة منذ ${fmtTime(d.live.at, lang)}.`) };
    if (d.live.not_moving) return { tone: "warn", word: tx("Not moving", "لا تتحرك"), sentence: tx("The driver pressed start, but the bus has not moved.", "ضغط السائق بدء الرحلة، لكن الحافلة لم تتحرك.") };
    return { tone: late ? "warn" : "good", word: late ? tx("Late", "متأخرة") : tx("On the way", "في الطريق"), sentence: n ? tx(`${n.at_stop ? "At" : "Next:"} ${n.name}${n.eta && !n.at_stop ? ` at ${fmtTime(n.eta, "en")}` : ""}. ${delayText(d.live.delay_s, tx, "en")}.`, `${n.at_stop ? "عند" : "المحطة التالية"} ${n.name}${n.eta && !n.at_stop ? ` ${fmtTime(n.eta, lang)}` : ""}، ${delayText(d.live.delay_s, tx, lang)}.`) : tx("On the way.", "في الطريق.") };
  }
  if (r.started_at) return { tone: "good", word: tx("Started", "بدأت"), sentence: tx(`Started at ${fmtTime(r.started_at, "en")}.`, `بدأت ${fmtTime(r.started_at, lang)}.`) };
  return { tone: "none", word: tx("Not started", "لم تبدأ"), sentence: tx(`Leaves ${d.stops[0]?.name ?? ""} at ${clock(r.depart_min, "en")}, ${stopsN(d.stops.length, "en")}.`, `تتحرك من ${d.stops[0]?.name ?? ""} ${clock(r.depart_min, lang)}، وبها ${stopsN(d.stops.length, lang)}.`) };
}

function MergeNote({ d, undo, busy }: { d: Detail; undo?: () => void; busy: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const m = d.merge!, mine = m.plan_id === d.trip.id, gone = m.status === "undone";
  const own = m.helpers.find((h) => h.plan_id === d.trip.id);
  return (
    <div className={cx("note mb-6 items-start", gone ? "" : "note-info")}>
      <Ic n="route" size={18} className="mt-0.5" />
      <div className="min-w-0 flex-1 text-[14px]">
        <p className="font-medium">{gone ? tx("A merge with a nearby line was undone.", "تم التراجع عن دمج مع خط قريب.") : mine ? tx("The stops of this line were given to a nearby line.", "أُسندت محطات هذا الخط إلى خط قريب.") : tx(`This bus also serves ${stopsN(own?.stops.length ?? 0, "en")} of another line.`, `تصل هذه الحافلة أيضًا إلى ${after(stopsN(own?.stops.length ?? 0, lang))} من خط آخر.`)}</p>
        {!gone && <ul className="mt-1 text-body">{m.helpers.filter((h) => mine || h.plan_id === d.trip.id).map((h) => <li key={h.plan_id}>{mine ? <Link className="link" href={`/transport/trips/${h.plan_id}`}>{refs.line.get(h.line_id)?.name}</Link> : null}{mine ? `${lang === "ar" ? "، " : ", "}` : ""}{tx(`bus ${refs.bus.get(h.vehicle_id)?.no}, `, `الحافلة ${refs.bus.get(h.vehicle_id)?.no}، `)}<bdi>{refs.driver.get(h.driver_id)?.name}</bdi>: {h.stops.map((s) => `${s.name} ${clock(s.new, lang)}`).join(lang === "ar" ? "، " : ", ")}</li>)}</ul>}
        <p className="mt-1 text-[12.5px] text-muted">{m.by}{lang === "ar" ? "، " : ", "}{fmtTime(m.at, lang)}</p>
      </div>
      {undo && m.can_undo && <button className="btn btn-line btn-sm print:hidden" disabled={busy} onClick={undo}>{tx("Undo the merge", "تراجع عن الدمج")}</button>}
    </div>
  );
}

const ICON: Record<string, [Parameters<typeof Ic>[0]["n"], Tone]> = {
  planned: ["schedule", "none"], sent: ["mail", "none"], seen: ["eye", "none"], confirmed: ["check", "good"], problem: ["warn", "bad"], problem_done: ["check", "good"], covered: ["refresh", "good"], merged: ["route", "info"], added_stops: ["route", "info"], merge_undone: ["refresh", "none"],
  change_driver: ["person", "none"], change_bus: ["bus", "none"], change_time: ["clock", "none"], change_status: ["edit", "none"], started: ["play", "good"], driver_start: ["phone", "none"], arrived: ["locate", "good"], passed: ["locate", "none"], skipped: ["close", "bad"], speeding: ["wheel", "bad"], off_route: ["route", "warn"], stand: ["clock", "warn"], gap: ["mute", "warn"], ended: ["check", "good"], missed: ["close", "bad"], cancelled: ["close", "none"],
};
type Show = "all" | "stops" | "events" | "office";
const GROUP: Record<Show, string[] | null> = { all: null, stops: ["started", "arrived", "passed", "skipped", "ended"], events: ["speeding", "off_route", "stand", "gap", "problem", "problem_done", "missed"], office: ["planned", "sent", "seen", "confirmed", "covered", "merged", "added_stops", "merge_undone", "change_driver", "change_bus", "change_time", "change_status", "cancelled", "problem", "problem_done"] };

function Timeline({ ev, onShow, hasTrack }: { ev: Ev[]; onShow: (e: Ev) => void; hasTrack: boolean }) {
  const { tx, lang } = useT();
  const { refs } = useTransport();
  const [f, setF] = useState<Show>("all");
  const D = (x: unknown) => refs.driver.get(String(x ?? ""))?.name ?? tx("nobody", "لا أحد"), B = (x: unknown) => refs.bus.get(String(x ?? ""))?.no ?? "–", L = (x: unknown) => refs.line.get(String(x ?? ""))?.name ?? "";
  const by = (e: Ev) => (e.by ? tx(` by ${e.by}`, `، ${e.by}`) : "");
  const say = (e: Ev): [string, string?] => {
    switch (e.kind) {
      case "planned": return [tx("Planned", "أُدرجت في الخطة"), e.driver ? D(e.driver) : undefined];
      case "sent": return [tx("Sent to the driver", "أُرسلت إلى السائق"), e.driver ? D(e.driver) : undefined];
      case "seen": return [tx("Seen by the driver", "شاهدها السائق")];
      case "confirmed": return [e.how === "office" || e.how === "phone" ? tx("Confirmed by phone", "أكّدها السائق هاتفيًا") : tx("Confirmed by the driver", "أكّدها السائق")];
      case "problem": return [`${D(e.driver)}: ${tx(...(PROBLEM[String(e.problem)] ?? PROBLEM.other))}`, e.note ? String(e.note) : undefined];
      case "problem_done": return [tx("The problem was closed", "أُغلقت المشكلة"), e.by === "driver" ? tx("by the driver", "من السائق") : tx("by the office", "من المكتب")];
      case "covered": return [tx(`Covered: ${D(e.now)} instead of ${D(e.was)}`, `تغطية: ${D(e.now)} بدلًا من ${D(e.was)}`), e.by ? String(e.by) : undefined];
      case "merged": return [tx("Its stops were given to a nearby line", "أُسندت محطاتها إلى خط قريب"), `${((e.lines as string[]) ?? []).map(L).join(lang === "ar" ? "، " : ", ")}${by(e)}`];
      case "added_stops": return [tx(`${stopsN(Number(e.stops ?? 0), "en")} added from another line`, `أُضيفت ${stopsN(Number(e.stops ?? 0), lang)} من خط آخر`), `${L(e.line)}${by(e)}`];
      case "merge_undone": return [tx("The merge was undone", "تم التراجع عن الدمج")];
      case "change_driver": return [e.now ? tx(`Driver: ${D(e.now)} instead of ${D(e.was)}`, `السائق: ${D(e.now)} بدلًا من ${D(e.was)}`) : tx(`${D(e.was)} was removed`, `أُزيل ${D(e.was)}`), e.by ? String(e.by) : undefined];
      case "change_bus": return [tx(`Bus: ${B(e.now)} instead of ${B(e.was)}`, `الحافلة: ${B(e.now)} بدلًا من ${B(e.was)}`), e.by ? String(e.by) : undefined];
      case "change_time": return [tx(`Time: ${clock(Number(e.now), "en")} instead of ${clock(Number(e.was), "en")}`, `الموعد: ${clock(Number(e.now), lang)} بدلًا من ${clock(Number(e.was), lang)}`), e.by ? String(e.by) : undefined];
      case "change_status": return [e.now === "cancelled" ? tx("Cancelled", "أُلغيت") : tx("Back in the plan", "أُعيدت إلى الخطة"), e.by ? String(e.by) : undefined];
      case "started": return [tx("Left", "تحركت"), [e.delta_s != null ? delayText(Number(e.delta_s), tx, lang) : "", e.how === "movement" || e.how === "auto" ? tx("detected from movement", "رُصد من حركة الحافلة") : ""].filter(Boolean).join(lang === "ar" ? "، " : ", ") || undefined];
      case "driver_start": return [tx("The driver pressed start", "ضغط السائق بدء الرحلة")];
      case "arrived": return [String(e.stop), [e.delta_s != null ? delayText(Number(e.delta_s), tx, lang, 60) : "", e.stood_s ? tx(`stood ${fmtSpan(Number(e.stood_s), "en")}`, `وقفت ${fmtSpan(Number(e.stood_s), lang)}`) : "", e.added ? tx("added stop", "محطة مضافة") : ""].filter(Boolean).join(lang === "ar" ? "، " : ", ") || undefined];
      case "passed": return [String(e.stop), tx("passed without standing", "مرّت دون توقف")];
      case "skipped": return [String(e.stop), tx("not served", "لم تصل إليها")];
      case "speeding": return [tx(`${Math.round(Number(e.peak))} km/h, limit ${e.limit}`, `${num(Math.round(Number(e.peak)), lang)} كم/س والحد ${num(Number(e.limit), lang)}`), [e.road, fmtSpan(Number(e.s), lang)].filter(Boolean).join(lang === "ar" ? "، " : ", ")];
      case "off_route": return [tx("Left the planned road", "خرجت عن المسار المخطط"), fmtSpan(Number(e.s), lang)];
      case "stand": return [tx(`Stood ${fmtSpan(Number(e.s), "en")}`, `توقفت ${fmtSpan(Number(e.s), lang)}`), place(e as unknown as Stand, tx, lang)];
      case "gap": return [tx("No signal", "انقطعت الإشارة"), fmtSpan(Number(e.s), lang)];
      case "ended": return [tx("Trip finished", "انتهت الرحلة"), e.how === "movement" || e.how === "auto" ? tx("detected from movement", "رُصد من حركة الحافلة") : undefined];
      case "missed": return [tx("Departure passed and nobody drove it", "مرّ الموعد ولم يقم بها أحد")];
      case "cancelled": return [tx("Cancelled", "أُلغيت"), e.note ? String(e.note) : undefined];
      default: return [e.kind];
    }
  };
  const list = ev.filter((e) => !GROUP[f] || GROUP[f]!.includes(e.kind));
  const label: Record<Show, string> = { all: tx("All", "الكل"), stops: tx("Stops", "المحطات"), events: tx("Events", "الأحداث"), office: tx("Office", "المكتب") };
  return (
    <>
      <div className="mb-2 flex items-center justify-between gap-3"><h2 className="t-sec">{tx("Timeline", "سجل الرحلة")}</h2><div className="seg print:hidden" role="group">{(Object.keys(GROUP) as Show[]).map((k) => <button key={k} aria-pressed={f === k} onClick={() => setF(k)}>{label[k]}</button>)}</div></div>
      {!list.length ? <p className="border-t border-line py-5 text-muted">{tx("Nothing here.", "لا يوجد شيء هنا.")}</p> : <ol className="tr-line max-h-[640px] overflow-y-auto print:max-h-none">
        {list.map((e, i) => {
          const [t, sub] = say(e), [ic, tone] = ICON[e.kind] ?? ["info", "none"], can = hasTrack && ["started", "arrived", "passed", "speeding", "off_route", "stand", "gap", "ended"].includes(e.kind);
          return (
            <li key={i}><button type="button" disabled={!can} onClick={() => onShow(e)}>
              <span className={cx("ic", tone)}><Ic n={ic} size={13} /></span>
              <span className="min-w-0 flex-1"><span className="block text-fg">{t}</span>{sub && <span className={cx("block text-[12.5px]", tone === "bad" || tone === "warn" ? "text-body" : "text-muted")}>{sub}</span>}</span>
              <span className="shrink-0 pt-px text-[12.5px] text-muted tnum">{fmtTime(e.at, lang)}</span>
            </button></li>
          );
        })}
      </ol>}
    </>
  );
}
