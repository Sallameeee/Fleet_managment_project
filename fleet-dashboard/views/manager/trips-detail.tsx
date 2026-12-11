"use client";

// One trip, complete: who, when, how it went and how it ended — the replay of
// the planned and the driven path with every event pinned, the speed against
// the limit in force, the stops, the phone, the notes, and (for admins) the raw
// logs. Opened from the Trips list, an alert (?event=<id> jumps to it), a
// driver / bus / route page, or by its number (TR-1042).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Bus, Empty, ErrorNote, Ic, Menu, PageHeader, Segmented, Sk, Tabs } from "@/components/ui";
import { cachedManagerProfile, canAccess, setTripTest } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { fmtDate, fmtTime, localizeDigits } from "@/lib/time";
import { getTrack, getTrip, setReviewed, type PlanDetail, type TimelineItem, type TripDetail, type TripTrack } from "@/lib/trips";
import ReplayMap, { GAP, OVER, PATH, PLAN, type MapPin, type MapStop } from "@/components/trips/ReplayMap";
import SpeedChart from "@/components/trips/SpeedChart";
import Timeline, { timelineKey } from "@/components/trips/Timeline";
import { Figure, SEV, SeverityCounts, StatusPill, TripCode, fmtDelta, fmtDur, fmtNum, timesText, dot } from "@/components/trips/ui";
import { LogsTab, NotesTab, PhoneTab, PlanView, SpeedTab, StopsTab } from "@/components/trips/TripSections";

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
      <div>
        <PageHeader back={{ href: "/manager/trips", label: t("tr.back") }} title={decodeURIComponent(ref)} />
        <ErrorNote onRetry={load}>{error}</ErrorNote>
      </div>
    );
  if (!trip)
    return (
      <div aria-busy>
        <Sk w={160} h={14} />
        <Sk w={260} h={28} className="mt-3" />
        <Sk w={420} h={14} className="mt-2" />
        <Sk h={70} className="mt-6" />
        <Sk h={480} className="mt-6" />
      </div>
    );
  if (trip.kind === "plan") return <PlanView plan={trip} onChange={load} />;
  return <TripView trip={trip} reload={load} />;
}

function TripView({ trip, reload }: { trip: TripDetail; reload: () => void }) {
  const { t, tx, lang } = useT();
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
  const [highlight, setHighlight] = useState<{ from: number; to: number } | null>(null);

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
      // a stretch of driving (speeding, harsh run): show that stretch, the rest faded
      const end = it.end_at ? new Date(it.end_at).getTime() : null;
      setHighlight(it.cat === "driving" && end && end > ms ? { from: ms, to: end } : null);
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
  const sep = lang === "ar" ? "، " : " · ";
  const noteCount = trip.notes.filter((n) => n.kind === "note").length;

  return (
    <div>
      <PageHeader
        back={{ href: "/manager/trips", label: t("tr.back") }}
        title={
          <span className="flex flex-wrap items-center gap-3">
            <TripCode code={trip.code} copy size="lg" />
            <StatusPill status={trip.status} />
            {trip.is_test && (
              <span className="chip chip-line" title={(trip.test_reasons ?? []).map((r) => (lang === "ar" ? r.ar : r.en)).join(sep) || undefined}>
                {t("tr.test")}{trip.test_source === "auto" ? `${dot(lang)}${t("tr.testAuto")}` : ""}
              </span>
            )}
            {trip.reviewed_at && (
              <span className="chip chip-good">
                <Ic n="check" size={13} /> {t("tr.reviewed")}{trip.reviewed_by_name ? `${dot(lang)}${trip.reviewed_by_name}` : ""}
              </span>
            )}
          </span>
        }
        meta={
          <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-[3px] w-3 rounded-full" style={{ background: trip.route?.color || "rgb(var(--faint))" }} aria-hidden />
              <bdi className="font-medium text-fg">{trip.route?.name ? localizeDigits(trip.route.name, lang) : "–"}</bdi>
            </span>
            <span>{sep}{fmtDate(trip.started_at ?? trip.sched_start, lang)}{sep}</span>
            {trip.vehicle?.id ? <Link href={`/manager/trips?vehicle=${trip.vehicle.id}&preset=30d`} title={t("tr.vehicle")}><Bus n={trip.vehicle.bus_number} /></Link> : null}
            <span>
              {school ? t("tr.supervisor") : t("tr.driver")}{" "}
              {trip.driver?.id ? <Link href={`/manager/trips?driver=${trip.driver.id}&preset=30d`} className="link-quiet text-body"><bdi>{trip.driver.name ?? "–"}</bdi></Link> : "–"}
            </span>
            {school && trip.bus_driver && <span>{sep}{t("tr.busDriver")} <bdi className="text-body">{trip.bus_driver.name}</bdi></span>}
          </span>
        }
        actions={
          <>
            {canAct && trip.status !== "live" && !trip.reviewed_at && (
              <button onClick={toggleReviewed} disabled={busy} className="btn btn-primary">
                <Ic n="check" size={16} />
                {t("tr.markReviewed")}
              </button>
            )}
            <button onClick={() => router.push(`/manager/trips/${encodeURIComponent(trip.id)}/report`)} className="btn btn-line">
              <Ic n="report" size={16} />
              {t("tr.report")}
            </button>
            <Menu
              label={tx("More", "المزيد")}
              items={[
                trip.route?.id ? { label: t("tr.compareRoute"), icon: "route", href: `/manager/trips/compare?route=${trip.route.id}` } : null,
                canAct && trip.status !== "live" && !!trip.reviewed_at ? { label: t("tr.unmarkReviewed"), onClick: toggleReviewed } : null,
                canAct && !!trip.id ? { label: trip.is_test ? tx("Not a test trip", "ليست رحلة تجريبية") : tx("Mark as a test trip", "تحديد كرحلة تجريبية"), onClick: toggleTest, disabled: busy } : null,
                "line",
                { label: tx("Print", "طباعة"), icon: "print", onClick: () => setTimeout(() => window.print(), 50) },
              ]}
            />
          </>
        }
      />

      {/* the figures of the trip, each with what it is measured against */}
      <div className="grid grid-cols-2 gap-x-6 gap-y-5 border-y border-line py-4 sm:grid-cols-4 lg:grid-cols-7 [&>*]:border-s [&>*]:border-line [&>*]:ps-4">
        <Figure
          label={t("tr.start")}
          value={trip.started_at ? fmtTime(trip.started_at, lang) : "–"}
          sub={trip.sched_start ? <>{t("tr.scheduled")} {fmtTime(trip.sched_start, lang)}{delay && delay.tone !== "ok" ? <span className={delay.tone === "late" ? " text-warn" : " text-info"}>{dot(lang)}{delay.text}</span> : null}</> : undefined}
          tone={delay?.tone === "late" && (trip.start_delay_s ?? 0) > 600 ? "warn" : undefined}
        />
        <Figure label={t("tr.end")} value={trip.ended_at ? fmtTime(trip.ended_at, lang) : trip.status === "live" ? t("tr.ongoing") : "–"} sub={trip.ended_by ? `${t("tr.endedBy")}: ${t(`tr.by.${trip.ended_by}`)}` : undefined} />
        <Figure label={t("tr.duration")} value={fmtDur(s.duration_s, lang)} sub={s.untracked_s ? `${t("tr.untracked")} ${fmtDur(s.untracked_s, lang)}` : undefined} tone={s.untracked_s && s.untracked_s > 600 ? "warn" : undefined} />
        <Figure label={t("tr.distance")} value={s.distance_km != null ? `${fmtNum(s.distance_km, lang)} ${t("tr.km")}` : "–"} sub={trip.route?.total_km ? `${t("tr.planned")} ${fmtNum(trip.route.total_km, lang)}` : undefined} />
        <Figure
          label={t("tr.topSpeed")}
          value={s.top_speed_kmh != null ? `${fmtNum(s.top_speed_kmh, lang, 0)} ${t("tr.kmh")}` : "–"}
          sub={s.speeding_count ? `${timesText(s.speeding_count, lang)}${dot(lang)}${fmtDur(s.over_limit_s, lang)}` : undefined}
          tone={s.worst_speeding && (s.worst_speeding.peak ?? 0) - (s.worst_speeding.limit ?? 999) > 25 ? "bad" : s.speeding_count ? "warn" : undefined}
        />
        <Figure
          label={t("tr.stops")}
          value={s.stops.total ? localizeDigits(`${s.stops.served}/${s.stops.total}`, lang) : "–"}
          sub={s.stops.on_time_pct != null ? `${t("tr.onTime")} ${localizeDigits(String(Math.round(s.stops.on_time_pct)), lang)}%` : undefined}
          tone={s.stops.total && s.stops.served < s.stops.total && trip.status !== "live" ? "warn" : undefined}
        />
        <Figure label={t("tr.events")} value={<span className="text-[15px] font-medium"><SeverityCounts c={s.events} showGreen /></span>} />
      </div>
      {(endText || (s.coverage && s.coverage.pct != null) || (trip.is_test && trip.test_source === "auto" && (trip.test_reasons ?? []).length > 0)) && (
        <div className="mt-3 space-y-1 text-[13px] text-muted">
          {endText && <p className="text-body">{endText}</p>}
          {s.coverage && s.coverage.pct != null && (
            <p className={s.coverage.level === "low" ? "text-warn" : ""}>
              {t("tr.coverage")}: {localizeDigits(String(Math.round(s.coverage.pct)), lang)}% {t("tr.coverageOfTime")}
              {s.coverage.no_data_km >= 0.1 ? `${dot(lang)}${fmtNum(s.coverage.no_data_km, lang)} ${t("tr.km")} ${t("tr.coverageNoData")}` : ""}
              {s.coverage.level === "low" ? `${dot(lang)}${t("tr.coverageLow")}` : s.coverage.level === "partial" ? `${dot(lang)}${t("tr.coveragePartial")}` : ""}
            </p>
          )}
          {trip.is_test && trip.test_source === "auto" && (trip.test_reasons ?? []).length > 0 && (
            <p>{t("tr.testWhy")}: {(trip.test_reasons ?? []).map((r) => (lang === "ar" ? r.ar : r.en)).join(lang === "ar" ? "، " : ", ")}</p>
          )}
        </div>
      )}

      <Tabs
        className="mt-6 print:hidden"
        value={tab}
        onChange={setTab}
        tabs={tabs.map((k) => ({ value: k, label: t(`tr.tab.${k}`), n: k === "notes" && noteCount ? noteCount : undefined }))}
      />

      {tab === "overview" && (
        <div id="replay" className="mt-5 grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
          <div className="min-w-0">
            <div className="relative overflow-hidden rounded-[6px] border border-line">
              <ReplayMap
                track={track}
                geometry={trip.route?.geometry}
                stops={mapStops}
                pins={pins}
                cursor={cursor}
                focus={focus}
                follow={follow}
                highlight={highlight}
                className="h-[480px]"
                onPinClick={(eid) => {
                  const it = trip.timeline.find((x) => x.event_id === eid);
                  if (it) select(it);
                }}
                onPathClick={(ms) => setCursor(ms)}
              />
              <div className="pointer-events-none absolute bottom-8 start-3 z-10 space-y-1 rounded-[5px] border border-line bg-surface/95 px-2.5 py-2 text-[12px] text-body shadow-sm">
                <Legend color={PATH} label={t("tr.actual")} />
                <Legend color={PLAN} label={t("tr.planned")} dashed />
                <Legend color={OVER} label={t("tr.overLimit")} />
                <Legend color={GAP} label={t("tr.signalGap")} dotted />
              </div>
              {highlight && (
                <button onClick={() => setHighlight(null)} className="btn btn-line btn-sm absolute start-3 top-3 z-10 !bg-surface shadow-sm">
                  <Ic n="close" size={14} />
                  {tx("Show the whole trip", "عرض الرحلة كاملة")}
                </button>
              )}
            </div>

            {track && track.t.length > 1 ? (
              <div className="mt-4">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    onClick={() => {
                      if (!playing && cursor != null && cursor >= t1) setCursor(t0);
                      setPlaying((p) => !p);
                    }}
                    className="btn btn-primary btn-icon !h-9 !w-9 !rounded-full"
                    aria-label={playing ? t("tr.pause") : t("tr.play")}
                  >
                    {playing ? (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden><rect x="6" y="5" width="4" height="14" rx="1" /><rect x="14" y="5" width="4" height="14" rx="1" /></svg>
                    ) : (
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden><path d="M7 4.5v15l12-7.5z" /></svg>
                    )}
                  </button>
                  <span className="text-[15px] font-semibold text-fg tnum" dir="ltr">{cursor != null ? fmtTime(new Date(cursor), lang, true) : "–"}</span>
                  <SpeedAt track={track} cursor={cursor} />
                  <div className="ms-auto flex items-center gap-3">
                    <Segmented label={tx("Replay speed", "سرعة الإعادة")} value={String(speedX)} onChange={(v) => setSpeedX(Number(v))} options={SPEEDS.map((x) => ({ value: String(x), label: `${localizeDigits(String(x), lang)}×` }))} />
                    <label className="inline-flex cursor-pointer items-center gap-1.5 text-[13px] text-body">
                      <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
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
                  className="range mt-3 w-full"
                  aria-label={t("tr.timeline")}
                />
                <div className="mt-2">
                  <SpeedChart track={track} cursor={cursor} marks={marks} onSeek={(ms) => { setPlaying(false); setCursor(ms); }} height={150} />
                  <p className="mt-1 text-[12px] text-muted">{routeLimit}{dot(lang)}{t("tr.speedNote")}</p>
                </div>
              </div>
            ) : track ? (
              <Empty className="mt-4" title={t("tr.noData")} />
            ) : (
              <div className="mt-4 space-y-2"><Sk h={36} /><Sk h={150} /></div>
            )}
          </div>

          <aside className="min-w-0 xl:sticky xl:top-4 xl:max-h-[calc(100vh-32px)] xl:self-start xl:overflow-y-auto">
            <h2 className="t-sec mb-3">{t("tr.timeline")}</h2>
            {!trip.events_enabled && <p className="mb-3 text-[13px] text-muted">{t("tr.eventsOff")}</p>}
            <Timeline items={trip.timeline} activeKey={active} onSelect={select} />
          </aside>
        </div>
      )}

      <div className="mt-5">
        {tab === "stops" && <StopsTab trip={trip} onPick={(st) => { if (st.lat != null && st.lng != null) { setHighlight(null); setFocus({ lat: st.lat, lng: st.lng, key: st.stop_id }); if (st.arrival && track?.t.length) setCursor(Math.min(Math.max(new Date(st.arrival).getTime(), t0), t1)); setTab("overview"); } }} />}
        {tab === "speed" && <SpeedTab trip={trip} track={track} cursor={cursor} onSeek={(ms) => setCursor(ms)} onSelect={select} />}
        {tab === "phone" && <PhoneTab trip={trip} onSelect={select} />}
        {tab === "notes" && <NotesTab trip={trip} canAct={canAct} onChange={reload} />}
        {tab === "logs" && isAdmin && <LogsTab trip={trip} />}
      </div>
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
  if (inGap) return <span className="chip chip-line">{t("tr.signalGap")}</span>;
  const v = track.kmh[lo];
  const l = track.limit[lo];
  if (v == null) return null;
  const over = l != null && v > l;
  return (
    <span className={"chip tnum " + (over ? "chip-bad" : "chip-line")}>
      {localizeDigits(String(Math.round(v)), lang)} {t("tr.kmh")}
      {l != null && <span className="text-muted"> / {localizeDigits(String(Math.round(l)), lang)}</span>}
    </span>
  );
}
