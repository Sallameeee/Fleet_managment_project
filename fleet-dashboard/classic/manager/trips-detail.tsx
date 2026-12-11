"use client";

// One trip, complete: who, when, how it went and how it ended — the replay of
// the planned and the driven path with every event pinned, the speed against
// the limit in force, the stops, the phone, the notes, and (for admins) the raw
// logs. Opened from the Trips list, an alert (?event=<id> jumps to it), a
// driver / bus / route page, or by its number (TR-1042).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { cachedManagerProfile, canAccess, setTripTest } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { fmtDate, fmtTime, localizeDigits } from "@/lib/time";
import { getTrack, getTrip, setReviewed, type PlanDetail, type TimelineItem, type TripDetail, type TripTrack } from "@/lib/trips";
import ReplayMap, { type MapPin, type MapStop } from "@/classic/components/trips/ReplayMap";
import SpeedChart from "@/classic/components/trips/SpeedChart";
import Timeline, { timelineKey } from "@/classic/components/trips/Timeline";
import { Figure, SEV, SeverityCounts, StatusPill, TripCode, fmtDelta, fmtDur, fmtNum, timesText, dot } from "@/classic/components/trips/ui";
import { LogsTab, NotesTab, PhoneTab, PlanView, SpeedTab, StopsTab } from "@/classic/components/trips/TripSections";

type Tab = "overview" | "stops" | "speed" | "phone" | "notes" | "logs";
const SPEEDS = [30, 60, 120, 300];

export default function TripPage() {
  const { id } = useParams<{ id: string }>();
  const ref = decodeURIComponent(id);
  const { t } = useT();
  const [trip, setTrip] = useState<TripDetail | PlanDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getTrip(ref)
      .then((d) => {
        setTrip(d);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref]);

  useEffect(() => {
    load();
  }, [load]);

  // a live trip refreshes itself
  useEffect(() => {
    if (!trip || trip.kind !== "trip" || trip.status !== "live") return;
    const h = setInterval(load, 30000);
    return () => clearInterval(h);
  }, [trip, load]);

  if (error)
    return (
      <div className="space-y-4">
        <BackLink />
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-6 text-sm text-red-200">{error}</div>
      </div>
    );
  if (!trip)
    return (
      <div className="space-y-4">
        <BackLink />
        <div className="h-28 animate-pulse rounded-xl bg-ink-900/60" />
        <div className="h-[460px] animate-pulse rounded-xl bg-ink-900/40" />
      </div>
    );
  if (trip.kind === "plan") return <PlanView plan={trip} onChange={load} />;
  return <TripView trip={trip} reload={load} />;
}

function BackLink() {
  const { t } = useT();
  return (
    <Link href="/manager/trips" className="inline-flex items-center gap-1 text-sm text-slate-400 hover:text-white print:hidden">
      <span aria-hidden className="rtl:rotate-180">←</span> {t("tr.back")}
    </Link>
  );
}

function TripView({ trip, reload }: { trip: TripDetail; reload: () => void }) {
  const { t, lang } = useT();
  const router = useRouter();
  const profile = useMemo(() => cachedManagerProfile(), []);
  const canAct = !!profile && canAccess(profile, "manage_trips");
  const isAdmin = !!profile && canAccess(profile, "manage_settings");
  const school = trip.module === "school";

  const [tab, setTab] = useState<Tab>("overview");
  const [track, setTrack] = useState<TripTrack | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speedX, setSpeedX] = useState(60);
  const [follow, setFollow] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ lat: number; lng: number; key: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getTrack(trip.id)
      .then((tr) => {
        setTrack(tr);
        setCursor((c) => c ?? (tr.t.length ? tr.t[0] : null));
      })
      .catch(() => setTrack({ trip_id: trip.id, count: 0, total_fixes: 0, t: [], lat: [], lng: [], kmh: [], limit: [], heading: [], gap_ms: 120000, limit_basis: "caps", cap_kmh: null, cap_source: null }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trip.id, trip.summary.points]);

  const t0 = track?.t[0] ?? 0;
  const t1 = track && track.t.length ? track.t[track.t.length - 1] : 0;

  // replay clock
  const raf = useRef<number | null>(null);
  useEffect(() => {
    if (!playing || !track || !track.t.length) return;
    let last = performance.now();
    const step = (now: number) => {
      const dt = now - last;
      last = now;
      setCursor((c) => {
        const next = (c ?? t0) + dt * speedX;
        if (next >= t1) {
          setPlaying(false);
          return t1;
        }
        return next;
      });
      raf.current = requestAnimationFrame(step);
    };
    raf.current = requestAnimationFrame(step);
    return () => {
      if (raf.current) cancelAnimationFrame(raf.current);
    };
  }, [playing, speedX, track, t0, t1]);

  const select = useCallback(
    (it: TimelineItem) => {
      const key = timelineKey(it);
      setActive(key);
      const ms = new Date(it.at).getTime();
      if (track && track.t.length) setCursor(Math.min(Math.max(ms, t0), t1));
      if (it.lat != null && it.lng != null) setFocus({ lat: it.lat, lng: it.lng, key });
      setTab("overview");
    },
    [track, t0, t1],
  );

  // ?event=<id> (from an alert) opens the trip at that event
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !track) return;
    const ev = new URLSearchParams(window.location.search).get("event");
    if (!ev) return;
    const it = trip.timeline.find((x) => x.event_id === ev);
    if (it) {
      opened.current = true;
      select(it);
      document.getElementById("replay")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [track, trip.timeline, select]);

  const pins: MapPin[] = useMemo(
    () =>
      trip.events
        .filter((e) => e.type !== "trip_started" && e.type !== "trip_ended" && e.type !== "stop_arrival" && e.type !== "stop_departure")
        .map((e) => {
          const lat = e.peak_lat ?? e.lat;
          const lng = e.peak_lng ?? e.lng;
          if (lat == null || lng == null) return null;
          return { id: e.id, lat, lng, color: SEV[e.severity]?.hex ?? "#64748b", title: (lang === "ar" ? e.type_label_ar : e.type_label) ?? e.type, minor: e.severity === "green" };
        })
        .filter(Boolean) as MapPin[],
    [trip.events, lang],
  );
  const mapStops: MapStop[] = useMemo(
    () =>
      trip.stops
        .filter((s) => s.lat != null && s.lng != null)
        .map((s) => ({
          id: s.stop_id,
          lat: s.lat!,
          lng: s.lng!,
          order: s.order,
          name: s.name,
          tone: s.removed ? "removed" : s.status === "visited" || s.status === "reached_end" ? "served" : s.status === "upcoming" ? "pending" : "missed",
        })),
    [trip.stops],
  );
  const marks = useMemo(
    () => trip.events.filter((e) => e.severity !== "green").map((e) => ({ at: new Date(e.started_at).getTime(), color: SEV[e.severity].hex })),
    [trip.events],
  );

  async function toggleTest() {
    setBusy(true);
    try {
      await setTripTest(trip.id, !trip.is_test);
      reload();
    } finally {
      setBusy(false);
    }
  }

  async function toggleReviewed() {
    setBusy(true);
    try {
      await setReviewed(trip.id, !trip.reviewed_at);
      reload();
    } finally {
      setBusy(false);
    }
  }

  const s = trip.summary;
  const delay = fmtDelta(trip.start_delay_s, lang, t, 120);
  const routeLimit = track?.limit_basis === "road" ? t("tr.limitRoad") : `${t("tr.limitDefault")} ${track?.cap_kmh ? localizeDigits(String(Math.round(track.cap_kmh)), lang) : ""}`;
  const tabs: Tab[] = ["overview", "stops", "speed", "phone", "notes", ...(isAdmin ? (["logs"] as Tab[]) : [])];
  const endText = trip.end_text ? (lang === "ar" ? trip.end_text[1] : trip.end_text[0]) : null;

  return (
    <div className="space-y-5">
      <BackLink />

      {/* ── header ───────────────────────────────────────────── */}
      <header className="rounded-2xl border border-ink-800 bg-ink-900/50 p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <TripCode code={trip.code} copy size="lg" />
              <StatusPill status={trip.status} />
              {trip.is_test && (
                <span
                  className="rounded-full border border-slate-500/40 px-2 py-0.5 text-[11px] text-slate-400"
                  title={(trip.test_reasons ?? []).map((r) => (lang === "ar" ? r.ar : r.en)).join(" · ") || undefined}
                >
                  {t("tr.test")}{trip.test_source === "auto" ? `${dot(lang)}${t("tr.testAuto")}` : ""}
                </span>
              )}
              {trip.reviewed_at && (
                <span className="rounded-full border border-brand/40 bg-brand/10 px-2 py-0.5 text-[11px] text-brand-sage">
                  ✓ {t("tr.reviewed")}{trip.reviewed_by_name ? `${dot(lang)}${trip.reviewed_by_name}` : ""}
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-slate-300">
              <span className="inline-flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: trip.route?.color || "#64748b" }} />
                <span className="font-medium text-white">{trip.route?.name ? localizeDigits(trip.route.name, lang) : "—"}</span>
              </span>
              <span className="text-slate-400">{fmtDate(trip.started_at ?? trip.sched_start, lang)}</span>
              <span>
                <span className="text-slate-500">{school ? t("tr.supervisor") : t("tr.driver")}: </span>
                {trip.driver?.id ? <Link href={`/manager/trips?driver=${trip.driver.id}&preset=30d`} className="hover:text-brand-sage">{trip.driver.name ?? "—"}</Link> : "—"}
              </span>
              {school && trip.bus_driver && <span><span className="text-slate-500">{t("tr.busDriver")}: </span>{trip.bus_driver.name}</span>}
              <span>
                <span className="text-slate-500">{t("tr.vehicle")}: </span>
                {trip.vehicle?.id ? <Link href={`/manager/trips?vehicle=${trip.vehicle.id}&preset=30d`} className="hover:text-brand-sage">{trip.vehicle.bus_number ?? "—"}</Link> : "—"}
              </span>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 print:hidden">
            {canAct && trip.status !== "live" && (
              <button onClick={toggleReviewed} disabled={busy} className={"rounded-lg border px-3 py-2 text-sm transition-colors disabled:opacity-50 " + (trip.reviewed_at ? "border-ink-700 text-slate-300 hover:text-white" : "border-brand/60 bg-brand/10 text-brand-sage hover:bg-brand/20")}>
                {trip.reviewed_at ? t("tr.unmarkReviewed") : t("tr.markReviewed")}
              </button>
            )}
            {canAct && trip.id && (
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-ink-700 px-3 py-2 text-sm text-slate-300 hover:text-white" title={t("eta.testTripHint")}>
                <input type="checkbox" checked={trip.is_test} disabled={busy} onChange={toggleTest} className="h-3.5 w-3.5 rounded border-ink-700 accent-amber-500" />
                {t("tr.test")}
              </label>
            )}
            {trip.route?.id && (
              <Link href={`/manager/trips/compare?route=${trip.route.id}`} className="rounded-lg border border-ink-700 px-3 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">
                {t("tr.compareRoute")}
              </Link>
            )}
            <button onClick={() => router.push(`/manager/trips/${encodeURIComponent(trip.id)}/report`)} className="rounded-lg bg-brand px-3 py-2 text-sm font-medium text-white hover:bg-brand-sage">
              {t("tr.report")}
            </button>
          </div>
        </div>

        <div className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 border-t border-ink-800 pt-4 sm:grid-cols-4 lg:grid-cols-7">
          <Figure
            label={t("tr.start")}
            value={trip.started_at ? fmtTime(trip.started_at, lang) : "—"}
            sub={trip.sched_start ? <>{t("tr.scheduled")} {fmtTime(trip.sched_start, lang)}{delay && delay.tone !== "ok" ? <span className={delay.tone === "late" ? " text-amber-300" : " text-sky-300"}>{dot(lang)}{delay.text}</span> : null}</> : undefined}
            tone={delay?.tone === "late" && (trip.start_delay_s ?? 0) > 600 ? "warn" : undefined}
          />
          <Figure label={t("tr.end")} value={trip.ended_at ? fmtTime(trip.ended_at, lang) : trip.status === "live" ? t("tr.ongoing") : "—"} sub={trip.ended_by ? `${t("tr.endedBy")}: ${t(`tr.by.${trip.ended_by}`)}` : undefined} />
          <Figure label={t("tr.duration")} value={fmtDur(s.duration_s, lang)} sub={s.untracked_s ? `${t("tr.untracked")} ${fmtDur(s.untracked_s, lang)}` : undefined} tone={s.untracked_s && s.untracked_s > 600 ? "warn" : undefined} />
          <Figure label={t("tr.distance")} value={s.distance_km != null ? `${fmtNum(s.distance_km, lang)} ${t("tr.km")}` : "—"} sub={trip.route?.total_km ? `${t("tr.planned")} ${fmtNum(trip.route.total_km, lang)}` : undefined} />
          <Figure
            label={t("tr.topSpeed")}
            value={s.top_speed_kmh != null ? `${fmtNum(s.top_speed_kmh, lang, 0)} ${t("tr.kmh")}` : "—"}
            sub={s.speeding_count ? `${timesText(s.speeding_count, lang)}${dot(lang)}${fmtDur(s.over_limit_s, lang)}` : undefined}
            tone={s.worst_speeding && (s.worst_speeding.peak ?? 0) - (s.worst_speeding.limit ?? 999) > 25 ? "bad" : s.speeding_count ? "warn" : undefined}
          />
          <Figure
            label={t("tr.stops")}
            value={s.stops.total ? localizeDigits(`${s.stops.served}/${s.stops.total}`, lang) : "—"}
            sub={s.stops.on_time_pct != null ? `${t("tr.onTime")} ${localizeDigits(String(Math.round(s.stops.on_time_pct)), lang)}%` : undefined}
            tone={s.stops.total && s.stops.served < s.stops.total && trip.status !== "live" ? "warn" : undefined}
          />
          <Figure label={t("tr.events")} value={<SeverityCounts c={s.events} />} />
        </div>
        {s.coverage && s.coverage.pct != null && (
          <p className={"mt-4 text-xs " + (s.coverage.level === "low" ? "text-amber-300" : "text-slate-400")}>
            <span className="text-slate-500">{t("tr.coverage")}: </span>
            {localizeDigits(String(Math.round(s.coverage.pct)), lang)}% {t("tr.coverageOfTime")}
            {s.coverage.no_data_km >= 0.1 ? `${dot(lang)}${fmtNum(s.coverage.no_data_km, lang)} ${t("tr.km")} ${t("tr.coverageNoData")}` : ""}
            {s.coverage.level === "low" ? `${dot(lang)}${t("tr.coverageLow")}` : s.coverage.level === "partial" ? `${dot(lang)}${t("tr.coveragePartial")}` : ""}
          </p>
        )}
        {trip.is_test && trip.test_source === "auto" && (trip.test_reasons ?? []).length > 0 && (
          <p className="mt-2 text-xs text-slate-400">
            <span className="text-slate-500">{t("tr.testWhy")}: </span>
            {(trip.test_reasons ?? []).map((r) => (lang === "ar" ? r.ar : r.en)).join(lang === "ar" ? "، " : ", ")}
          </p>
        )}
        {endText && <p className="mt-4 text-xs text-slate-400">{endText}</p>}
      </header>

      {/* ── tabs ─────────────────────────────────────────────── */}
      <nav className="-mb-1 flex gap-1 overflow-x-auto border-b border-ink-800 print:hidden">
        {tabs.map((k) => (
          <button
            key={k}
            onClick={() => setTab(k)}
            className={"relative whitespace-nowrap px-3.5 py-2.5 text-sm transition-colors " + (tab === k ? "text-white" : "text-slate-400 hover:text-white")}
          >
            {t(`tr.tab.${k}`)}
            {k === "notes" && trip.notes.length > 0 && <span className="ms-1.5 text-xs text-slate-500">{localizeDigits(String(trip.notes.filter((n) => n.kind === "note").length), lang)}</span>}
            {tab === k && <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-brand" />}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <div id="replay" className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
          <div className="min-w-0 space-y-3">
            <div className="relative overflow-hidden rounded-xl border border-ink-800">
              <ReplayMap
                track={track}
                geometry={trip.route?.geometry}
                stops={mapStops}
                pins={pins}
                cursor={cursor}
                focus={focus}
                follow={follow}
                onPinClick={(eid) => {
                  const it = trip.timeline.find((x) => x.event_id === eid);
                  if (it) select(it);
                }}
                onPathClick={(ms) => setCursor(ms)}
              />
              <div className="pointer-events-none absolute bottom-3 start-3 z-10 space-y-1 rounded-lg border border-ink-700 bg-ink-900/90 px-2.5 py-2 text-[11px] text-slate-300 backdrop-blur">
                <Legend color="#3AA76D" label={t("tr.actual")} />
                <Legend color="#60a5fa" label={t("tr.planned")} dashed />
                <Legend color="#ef4444" label={t("tr.overLimit")} />
                <Legend color="#94a3b8" label={t("tr.signalGap")} dotted />
              </div>
            </div>

            {track && track.t.length > 1 ? (
              <div className="rounded-xl border border-ink-800 bg-ink-900/40 p-3">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    onClick={() => {
                      if (!playing && cursor != null && cursor >= t1) setCursor(t0);
                      setPlaying((p) => !p);
                    }}
                    className="flex h-9 w-9 items-center justify-center rounded-full bg-brand text-white hover:bg-brand-sage"
                    aria-label={playing ? t("tr.pause") : t("tr.play")}
                  >
                    {playing ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></svg>
                    ) : (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden><path d="M7 5v14l11-7z" /></svg>
                    )}
                  </button>
                  <span className="font-mono text-sm tabular-nums text-white" dir="ltr">{cursor != null ? fmtTime(new Date(cursor), lang, true) : "—"}</span>
                  <SpeedAt track={track} cursor={cursor} />
                  <div className="ms-auto flex items-center gap-1 text-xs">
                    {SPEEDS.map((x) => (
                      <button key={x} onClick={() => setSpeedX(x)} className={"rounded-md px-2 py-1 tabular-nums " + (speedX === x ? "bg-ink-800 text-white" : "text-slate-500 hover:text-white")}>
                        {localizeDigits(String(x), lang)}×
                      </button>
                    ))}
                    <label className="ms-2 inline-flex cursor-pointer items-center gap-1.5 text-slate-400">
                      <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} className="h-3.5 w-3.5 accent-[#3AA76D]" />
                      {t("tr.follow")}
                    </label>
                  </div>
                </div>
                <input
                  type="range"
                  min={t0}
                  max={t1}
                  step={1000}
                  value={cursor ?? t0}
                  onChange={(e) => {
                    setPlaying(false);
                    setCursor(Number(e.target.value));
                  }}
                  dir="ltr"
                  className="mt-3 w-full accent-[#3AA76D]"
                  aria-label={t("tr.timeline")}
                />
                <div className="mt-2">
                  <SpeedChart track={track} cursor={cursor} marks={marks} onSeek={(ms) => { setPlaying(false); setCursor(ms); }} height={150} />
                  <p className="mt-1 text-[11px] text-slate-500">{routeLimit}{dot(lang)}{t("tr.speedNote")}</p>
                </div>
              </div>
            ) : track ? (
              <div className="rounded-xl border border-ink-800 bg-ink-900/40 px-4 py-6 text-center text-sm text-slate-500">{t("tr.noData")}</div>
            ) : null}
          </div>

          <aside className="min-w-0 rounded-xl border border-ink-800 bg-ink-900/40 p-4 xl:max-h-[calc(100vh-180px)] xl:overflow-y-auto">
            <h2 className="mb-3 text-[13px] font-semibold text-slate-200">{t("tr.timeline")}</h2>
            {!trip.events_enabled && <p className="mb-3 text-xs text-slate-500">{t("tr.eventsOff")}</p>}
            <Timeline items={trip.timeline} activeKey={active} onSelect={select} />
          </aside>
        </div>
      )}

      {tab === "stops" && <StopsTab trip={trip} onPick={(st) => { if (st.lat != null && st.lng != null) { setFocus({ lat: st.lat, lng: st.lng, key: st.stop_id }); if (st.arrival && track?.t.length) setCursor(Math.min(Math.max(new Date(st.arrival).getTime(), t0), t1)); setTab("overview"); } }} />}
      {tab === "speed" && <SpeedTab trip={trip} track={track} cursor={cursor} onSeek={(ms) => setCursor(ms)} onSelect={select} />}
      {tab === "phone" && <PhoneTab trip={trip} onSelect={select} />}
      {tab === "notes" && <NotesTab trip={trip} canAct={canAct} onChange={reload} />}
      {tab === "logs" && isAdmin && <LogsTab trip={trip} />}
    </div>
  );
}

function Legend({ color, label, dashed, dotted }: { color: string; label: string; dashed?: boolean; dotted?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span className="inline-block w-5" style={{ borderTop: `3px ${dotted ? "dotted" : dashed ? "dashed" : "solid"} ${color}` }} />
      {label}
    </div>
  );
}

function SpeedAt({ track, cursor }: { track: TripTrack; cursor: number | null }) {
  const { t, lang } = useT();
  if (cursor == null || !track.t.length) return null;
  let lo = 0, hi = track.t.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (track.t[mid] <= cursor) lo = mid;
    else hi = mid;
  }
  const inGap = track.t[hi] - track.t[lo] > track.gap_ms && cursor > track.t[lo] && cursor < track.t[hi];
  if (inGap) return <span className="rounded-md bg-slate-500/15 px-2 py-0.5 text-xs text-slate-300">{t("tr.signalGap")}</span>;
  const v = track.kmh[lo];
  const l = track.limit[lo];
  if (v == null) return null;
  const over = l != null && v > l;
  return (
    <span className={"rounded-md px-2 py-0.5 text-xs tabular-nums " + (over ? "bg-red-500/15 text-red-200" : "bg-ink-800 text-slate-200")}>
      {localizeDigits(String(Math.round(v)), lang)} {t("tr.kmh")}
      {l != null && <span className="text-slate-500"> / {localizeDigits(String(Math.round(l)), lang)}</span>}
    </span>
  );
}
