"use client";

// One-trip incident report, laid out for paper: the browser's print dialog
// saves it as a PDF ("Save as PDF"). Same data as the trip page — the summary,
// a map of the planned and the driven path with the serious events, the speed
// against the limit, the important events, the stops, notes and review.

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { cachedManagerProfile } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { MAPBOX_TOKEN } from "@/lib/mapbox";
import { fmtDate, fmtDateTime, fmtTime, localizeDigits } from "@/lib/time";
import { getTrack, getTrip, type TripDetail, type TripTrack } from "@/lib/trips";
import SpeedChart from "@/classic/components/trips/SpeedChart";
import { SEV, SeverityCounts, fmtDelta, fmtDur, fmtNum, timesText, dot } from "@/classic/components/trips/ui";

/** Google encoded polyline (precision 5) — what the Mapbox Static Images API takes. */
function encode(points: [number, number][]): string {
  let out = "", plat = 0, plng = 0;
  const enc = (v: number) => {
    v = v < 0 ? ~(v << 1) : v << 1;
    let s = "";
    while (v >= 0x20) {
      s += String.fromCharCode((0x20 | (v & 0x1f)) + 63);
      v >>= 5;
    }
    return s + String.fromCharCode(v + 63);
  };
  for (const [lng, lat] of points) {
    const la = Math.round(lat * 1e5), ln = Math.round(lng * 1e5);
    out += enc(la - plat) + enc(ln - plng);
    plat = la;
    plng = ln;
  }
  return out;
}
function thin<T>(a: T[], max: number): T[] {
  if (a.length <= max) return a;
  const step = (a.length - 1) / (max - 1);
  return Array.from({ length: max }, (_, i) => a[Math.round(i * step)]);
}

function staticMap(trip: TripDetail, track: TripTrack | null): string | null {
  if (!MAPBOX_TOKEN) return null;
  const overlays: string[] = [];
  const plan = trip.route?.geometry?.coordinates;
  if (plan && plan.length > 1) overlays.push(`path-4+60a5fa-0.6(${encodeURIComponent(encode(thin(plan, 180)))})`);
  if (track && track.t.length > 1) {
    const pts = track.t.map((_, i) => [track.lng[i], track.lat[i]] as [number, number]);
    overlays.push(`path-4+3AA76D-0.95(${encodeURIComponent(encode(thin(pts, 260)))})`);
  }
  for (const s of trip.stops.slice(0, 20)) {
    if (s.lat == null || s.lng == null) continue;
    const served = s.status === "visited" || s.status === "reached_end";
    overlays.push(`pin-s${s.order != null && s.order < 100 ? `-${s.order}` : ""}+${served ? "3AA76D" : "f59e0b"}(${s.lng.toFixed(5)},${s.lat.toFixed(5)})`);
  }
  for (const e of trip.events.filter((x) => x.severity === "red").slice(0, 12)) {
    const lat = e.peak_lat ?? e.lat, lng = e.peak_lng ?? e.lng;
    if (lat == null || lng == null) continue;
    overlays.push(`pin-s+ef4444(${lng.toFixed(5)},${lat.toFixed(5)})`);
  }
  if (!overlays.length) return null;
  return `https://api.mapbox.com/styles/v1/mapbox/light-v11/static/${overlays.join(",")}/auto/1000x520@2x?padding=40&access_token=${MAPBOX_TOKEN}`;
}

export default function TripReportPage() {
  const { id } = useParams<{ id: string }>();
  const { t, lang } = useT();
  const [trip, setTrip] = useState<TripDetail | null>(null);
  const [track, setTrack] = useState<TripTrack | null>(null);
  const [error, setError] = useState<string | null>(null);
  const org = useMemo(() => cachedManagerProfile()?.org_name ?? "", []);

  useEffect(() => {
    const ref = decodeURIComponent(id);
    getTrip(ref)
      .then((d) => {
        if (d.kind !== "trip") throw new Error(t("tr.noData"));
        setTrip(d);
        return getTrack(d.id, 4000).then(setTrack).catch(() => setTrack(null));
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  if (error) return <p className="text-sm text-red-300">{error}</p>;
  if (!trip) return <p className="text-sm text-slate-500">{t("common.loading")}</p>;

  const s = trip.summary;
  const school = trip.module === "school";
  const map = staticMap(trip, track);
  const important = trip.timeline.filter((i) => i.sev === "red" || i.sev === "yellow");
  const delay = fmtDelta(trip.start_delay_s, lang, t, 120);
  const endText = trip.end_text ? (lang === "ar" ? trip.end_text[1] : trip.end_text[0]) : null;

  return (
    <div className="mx-auto max-w-[980px] space-y-6 text-slate-200 print:max-w-none print:text-black">
      <div className="flex items-center justify-between print:hidden">
        <Link href={`/manager/trips/${encodeURIComponent(trip.id)}`} className="text-sm text-slate-400 hover:text-white">← {trip.code}</Link>
        <div className="flex items-center gap-3">
          <span className="text-xs text-slate-500">{t("tr.rep.printHint")}</span>
          <button onClick={() => window.print()} className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white hover:bg-brand-sage">{t("tr.rep.print")}</button>
        </div>
      </div>

      <article className="rounded-2xl border border-ink-800 bg-ink-900/40 p-8 print:border-0 print:bg-white print:p-0">
        <header className="flex items-start justify-between gap-6 border-b border-ink-800 pb-5 print:border-slate-300">
          <div>
            <p className="text-xs uppercase tracking-[0.18em] text-slate-500">{org || "RouteMind Fleet"}{dot(lang)}{t("tr.rep.title")}</p>
            <h1 className="mt-2 font-mono text-3xl font-semibold text-white print:text-black" dir="ltr">{trip.code ?? "—"}</h1>
            <p className="mt-1 text-sm text-slate-400 print:text-slate-700">
              {trip.route?.name ?? "—"}{dot(lang)}{fmtDate(trip.started_at, lang)}{dot(lang)}{t(`tr.status.${trip.status}`)}
            </p>
          </div>
          <div className="text-end text-xs text-slate-500 print:text-slate-600">
            <div>{t("tr.rep.generated")} {fmtDateTime(new Date(), lang, { alwaysDate: true })}</div>
            {trip.reviewed_at && <div className="mt-1">✓ {t("tr.reviewedBy")} {trip.reviewed_by_name ?? "—"}</div>}
          </div>
        </header>

        <section className="mt-5">
          <h2 className="mb-3 text-sm font-semibold text-white print:text-black">{t("tr.rep.summary")}</h2>
          <dl className="grid grid-cols-2 gap-x-8 gap-y-2.5 text-sm sm:grid-cols-3 print:grid-cols-3">
            <Row k={school ? t("tr.supervisor") : t("tr.driver")} v={trip.driver?.name ?? "—"} />
            {school && trip.bus_driver && <Row k={t("tr.busDriver")} v={trip.bus_driver.name} />}
            <Row k={t("tr.vehicle")} v={trip.vehicle?.bus_number ?? "—"} />
            <Row k={t("tr.scheduled")} v={trip.sched_start ? fmtTime(trip.sched_start, lang) : "—"} />
            <Row k={t("tr.start")} v={`${fmtTime(trip.started_at, lang) || "—"}${delay && delay.tone !== "ok" ? ` (${delay.text})` : ""}`} />
            <Row k={t("tr.end")} v={`${fmtTime(trip.ended_at, lang) || "—"}${trip.ended_by ? `${dot(lang)}${t(`tr.by.${trip.ended_by}`)}` : ""}`} />
            <Row k={t("tr.duration")} v={fmtDur(s.duration_s, lang)} />
            <Row k={t("tr.distance")} v={s.distance_km != null ? `${fmtNum(s.distance_km, lang)} ${t("tr.km")}` : "—"} />
            <Row k={t("tr.topSpeed")} v={s.top_speed_kmh != null ? `${fmtNum(s.top_speed_kmh, lang, 0)} ${t("tr.kmh")}` : "—"} />
            <Row k={t("tr.overLimitTime")} v={`${fmtDur(s.over_limit_s, lang)}${dot(lang)}${timesText(s.speeding_count, lang)}`} />
            <Row k={t("tr.untracked")} v={fmtDur(s.untracked_s, lang)} />
            {s.coverage?.pct != null && <Row k={t("tr.coverage")} v={`${localizeDigits(String(Math.round(s.coverage.pct)), lang)}%${s.coverage.no_data_km >= 0.1 ? `${dot(lang)}${fmtNum(s.coverage.no_data_km, lang)} ${t("tr.km")} ${t("tr.coverageNoData")}` : ""}`} />}
            <Row k={t("tr.stops")} v={s.stops.total ? localizeDigits(`${s.stops.served}/${s.stops.total}`, lang) : "—"} />
            <Row k={t("tr.events")} v={<SeverityCounts c={s.events} />} />
          </dl>
          {endText && <p className="mt-3 text-xs text-slate-400 print:text-slate-600">{endText}</p>}
        </section>

        {map && (
          <section className="mt-6 break-inside-avoid">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={map} alt={trip.code ?? "map"} className="w-full rounded-lg border border-ink-800 print:border-slate-300" />
            <p className="mt-1.5 text-[11px] text-slate-500">
              <span style={{ color: "#3AA76D" }}>━</span> {t("tr.actual")}{dot(lang)}<span style={{ color: "#60a5fa" }}>━</span> {t("tr.planned")}{dot(lang)}<span style={{ color: "#ef4444" }}>●</span> {t("tr.sev.red")}
            </p>
          </section>
        )}

        {track && track.t.length > 1 && (
          <section className="mt-6 break-inside-avoid">
            <h2 className="mb-2 text-sm font-semibold text-white print:text-black">{t("tr.tab.speed")}</h2>
            <SpeedChart track={track} height={170} />
          </section>
        )}

        <section className="mt-6">
          <h2 className="mb-2 text-sm font-semibold text-white print:text-black">{t("tr.rep.important")}</h2>
          {important.length === 0 ? (
            <p className="text-sm text-slate-500">{t("tr.noEvents")}</p>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {important.map((it, i) => (
                  <tr key={i} className="break-inside-avoid border-t border-ink-800 align-top print:border-slate-200">
                    <td className="w-20 py-2 pe-3 font-mono text-xs tabular-nums text-slate-400" dir="ltr">{fmtTime(it.at, lang)}</td>
                    <td className="w-4 py-2.5"><span className="block h-2 w-2 rounded-full" style={{ background: SEV[it.sev]?.hex }} /></td>
                    <td className="py-2">
                      <div className="font-medium text-white print:text-black">{localizeDigits(lang === "ar" ? it.title_ar : it.title_en, lang)}</div>
                      <div className="text-xs text-slate-400 print:text-slate-600">{localizeDigits(lang === "ar" ? it.text_ar : it.text_en, lang)}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        {trip.stops.length > 0 && (
          <section className="mt-6 break-inside-avoid">
            <h2 className="mb-2 text-sm font-semibold text-white print:text-black">{t("tr.stops")}</h2>
            <table className="w-full text-sm">
              <tbody>
                {trip.stops.map((st) => (
                  <tr key={st.stop_id} className="border-t border-ink-800 print:border-slate-200">
                    <td className="w-8 py-1.5 tabular-nums text-slate-500">{st.order ?? "—"}</td>
                    <td className="py-1.5">{st.name}</td>
                    <td className="py-1.5 text-xs text-slate-400 print:text-slate-600">{t(`tr.stopStatus.${st.status}`)}</td>
                    <td className="py-1.5 text-end tabular-nums">{st.arrival ? fmtTime(st.arrival, lang) : "—"}</td>
                    <td className="py-1.5 text-end tabular-nums text-slate-400">{st.dwell_s != null ? fmtDur(st.dwell_s, lang) : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        {trip.notes.length > 0 && (
          <section className="mt-6 break-inside-avoid">
            <h2 className="mb-2 text-sm font-semibold text-white print:text-black">{t("tr.notes")}</h2>
            <ul className="space-y-2 text-sm">
              {trip.notes.map((n) => (
                <li key={n.id}>
                  <span className="text-xs text-slate-500">{n.author_name ?? "—"}{dot(lang)}{fmtDateTime(n.created_at, lang, { alwaysDate: true })}{n.kind !== "note" ? `${dot(lang)}${t(`tr.note.${n.kind}`)}` : ""}</span>
                  {n.body && <p className="whitespace-pre-wrap">{n.body}</p>}
                </li>
              ))}
            </ul>
          </section>
        )}
      </article>
    </div>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 border-b border-ink-800/60 pb-1.5 print:border-slate-200">
      <dt className="text-slate-500 print:text-slate-600">{k}</dt>
      <dd className="text-end font-medium tabular-nums text-white print:text-black">{v}</dd>
    </div>
  );
}
