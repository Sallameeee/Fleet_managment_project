"use client";

// The trip page's tabs beyond the overview: stops (+ School attendance and trip
// log), speed, phone, notes and review, logs (admins) — and the page of a
// scheduled run that never started.

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { cachedManagerProfile, canAccess } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { fmtDate, fmtDateTime, fmtTime, localizeDigits } from "@/lib/time";
import {
  addNote,
  deleteNote,
  exportLog,
  getLogs,
  type LogPage,
  type PlanDetail,
  type TimelineItem,
  type TripDetail,
  type TripNote,
  type TripStop,
  type TripTrack,
  tripHref,
} from "@/lib/trips";
import SpeedChart from "./SpeedChart";
import Timeline from "./Timeline";
import { Figure, Panel, SEV, StatusPill, fmtDelta, fmtDur, fmtNum, timesText, dot, countAr } from "./ui";

// ── Stops ─────────────────────────────────────────────────────────────────────
const STOP_TONE: Record<TripStop["status"], string> = {
  visited: "text-brand-sage",
  reached_end: "text-brand-sage",
  passed: "text-amber-300",
  skipped: "text-amber-300",
  upcoming: "text-slate-400",
  not_reached: "text-red-300",
};

export function StopsTab({ trip, onPick }: { trip: TripDetail; onPick: (s: TripStop) => void }) {
  const { t, lang } = useT();
  const school = trip.module === "school";
  return (
    <div className="space-y-5">
      {school && trip.school_log && (
        <Panel title={`${t("tr.schoolLog")}${dot(lang)}${trip.school_log.session === "morning" ? t("tr.morning") : t("tr.afternoon")}`}>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            {trip.school_log.session === "morning" ? (
              <>
                <Figure label={t("tr.pickup")} value={fmtTime(trip.school_log.pickup_time, lang) || "—"} />
                <Figure label={t("tr.schoolArrival")} value={fmtTime(trip.school_log.school_arrival_time, lang) || "—"} />
              </>
            ) : (
              <Figure label={t("tr.homeArrival")} value={fmtTime(trip.school_log.home_arrival_time, lang) || "—"} />
            )}
          </div>
        </Panel>
      )}
      <Panel title={t("tr.stops")}>
        {trip.stops.length === 0 ? (
          <p className="py-4 text-center text-sm text-slate-500">{t("tr.stopsNone")}</p>
        ) : (
          <div className="table-scroll overflow-x-auto">
            <table className="w-full min-w-[760px] text-sm">
              <thead>
                <tr className="text-start text-[11px] uppercase tracking-wider text-slate-500">
                  <th className="pb-2 pe-3 text-start font-medium">#</th>
                  <th className="pb-2 pe-3 text-start font-medium">{t("tr.stops")}</th>
                  <th className="pb-2 pe-3 text-start font-medium">{t("tr.statusCol")}</th>
                  <th className="pb-2 pe-3 text-start font-medium">{t("tr.stopPlanned")}</th>
                  <th className="pb-2 pe-3 text-start font-medium">{t("tr.stopArrived")}</th>
                  <th className="pb-2 pe-3 text-start font-medium">{t("tr.stopLeft")}</th>
                  <th className="pb-2 text-start font-medium">{t("tr.stopWaited")}</th>
                </tr>
              </thead>
              <tbody>
                {trip.stops.map((s) => {
                  const d = fmtDelta(s.arrival_delta_s, lang, t, 120);
                  return (
                    <tr key={s.stop_id} onClick={() => onPick(s)} className="cursor-pointer border-t border-ink-800/70 hover:bg-ink-800/40">
                      <td className="py-2.5 pe-3 tabular-nums text-slate-500">{s.order != null ? localizeDigits(String(s.order), lang) : "—"}</td>
                      <td className="py-2.5 pe-3">
                        <span className={s.removed ? "text-slate-400" : "text-slate-100"}>{s.name ?? "—"}</span>
                        {s.removed && <span className="ms-2 text-[11px] text-slate-500">({t("tr.removedStop")})</span>}
                      </td>
                      <td className={"py-2.5 pe-3 text-xs " + STOP_TONE[s.status]}>
                        {t(`tr.stopStatus.${s.status}`)}
                        {s.status === "passed" && s.closest_m != null && <span className="text-slate-500">{dot(lang)}{localizeDigits(String(Math.round(s.closest_m)), lang)} m</span>}
                      </td>
                      <td className="py-2.5 pe-3 tabular-nums text-slate-400">{s.planned_at ? fmtTime(s.planned_at, lang) : "—"}</td>
                      <td className="py-2.5 pe-3 tabular-nums">
                        {s.arrival ? <span className="text-slate-100">{fmtTime(s.arrival, lang)}</span> : <span className="text-slate-600">—</span>}
                        {d && <span className={"ms-1.5 text-[11px] " + (d.tone === "late" ? "text-amber-300" : d.tone === "early" ? "text-sky-300" : "text-brand-sage")}>{d.text}</span>}
                      </td>
                      <td className="py-2.5 pe-3 tabular-nums text-slate-300">{s.departure ? fmtTime(s.departure, lang) : "—"}</td>
                      <td className="py-2.5 tabular-nums text-slate-300">
                        {s.dwell_s != null ? fmtDur(s.dwell_s, lang) : "—"}
                        {s.planned_dwell_s ? <span className="text-[11px] text-slate-500"> / {fmtDur(s.planned_dwell_s, lang)}</span> : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {school && trip.attendance && (
        <Panel title={`${t("tr.attendance")}${dot(lang)}${localizeDigits(`${trip.attendance.boarded}/${trip.attendance.marked}`, lang)}`}>
          {trip.attendance.students.length === 0 ? (
            <p className="py-3 text-center text-sm text-slate-500">{t("tr.noAttendance")}</p>
          ) : (
            <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {trip.attendance.students.map((st) => (
                <li key={st.student_id + (st.session ?? "")} className="flex items-center justify-between gap-2 rounded-lg border border-ink-800 px-3 py-2">
                  <span className="min-w-0">
                    <span className="block truncate text-sm text-slate-100">{st.name}</span>
                    {st.grade && <span className="text-[11px] text-slate-500">{st.grade}</span>}
                  </span>
                  <span className={"shrink-0 text-xs " + (st.boarded ? "text-brand-sage" : "text-amber-300")}>
                    {st.boarded ? t("tr.boarded") : t("tr.absent")}
                    {st.at && <span className="ms-1 text-slate-500">{fmtTime(st.at, lang)}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      )}
    </div>
  );
}

// ── Speed ─────────────────────────────────────────────────────────────────────
export function SpeedTab({ trip, track, cursor, onSeek, onSelect }: { trip: TripDetail; track: TripTrack | null; cursor: number | null; onSeek: (ms: number) => void; onSelect: (it: TimelineItem) => void }) {
  const { t, lang } = useT();
  const s = trip.summary;
  const sp = useMemo(() => trip.timeline.filter((i) => i.type === "speeding"), [trip.timeline]);
  const w = s.worst_speeding;
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-4 rounded-xl border border-ink-800 bg-ink-900/40 p-4 sm:grid-cols-4">
        <Figure label={t("tr.topSpeed")} value={s.top_speed_kmh != null ? `${fmtNum(s.top_speed_kmh, lang, 0)} ${t("tr.kmh")}` : "—"} sub={s.top_speed_at ? fmtTime(s.top_speed_at, lang) : undefined} />
        <Figure label={t("tr.overLimitTime")} value={fmtDur(s.over_limit_s, lang)} sub={timesText(s.speeding_count, lang)} tone={s.over_limit_s > 120 ? "warn" : undefined} />
        <Figure label={t("tr.worst")} value={w?.peak != null ? `${fmtNum(w.peak, lang, 0)} / ${fmtNum(w.limit, lang, 0)}` : "—"} sub={w?.duration_s ? fmtDur(w.duration_s, lang) : undefined} tone={w && (w.peak ?? 0) - (w.limit ?? 999) > 25 ? "bad" : undefined} />
        <Figure label={t("tr.movingAvg")} value={s.avg_moving_kmh != null ? `${fmtNum(s.avg_moving_kmh, lang, 0)} ${t("tr.kmh")}` : "—"} />
      </div>
      {track && (
        <Panel title={t("tr.tab.speed")}>
          <SpeedChart track={track} cursor={cursor} onSeek={onSeek} height={260} />
          <p className="mt-2 text-[11px] text-slate-500">
            {track.limit_basis === "road" ? t("tr.limitRoad") : `${t("tr.limitDefault")} ${track.cap_kmh ? localizeDigits(String(Math.round(track.cap_kmh)), lang) : ""}`}{dot(lang)}{t("tr.speedNote")}
          </p>
        </Panel>
      )}
      {sp.length > 0 && (
        <Panel title={`${t("tr.overLimit")}${dot(lang)}${timesText(s.speeding_count, lang)}${sp.length > s.speeding_count ? `${dot(lang)}${lang === "ar" ? `${countAr(sp.length - s.speeding_count, "قراءة لحظية واحدة", "قراءتان لحظيتان", "قراءات لحظية", "قراءة لحظية")} (أقل من ١٠ ثوانٍ، لا تُحتسب)` : t("tr.sp.momentary").replace("{n}", String(sp.length - s.speeding_count))}` : ""}`}>
          <Timeline items={sp} onSelect={onSelect} />
        </Panel>
      )}
    </div>
  );
}

// ── Phone ─────────────────────────────────────────────────────────────────────
const SILENCE_TYPES = new Set(["connection_lost", "gps_lost", "offline", "gps_gap", "heartbeat_gap", "system_closed", "reopened"]);

/** The phone's own location error text, in the reader's language when known. */
function gpsErrorText(msg: string | null | undefined, t: (k: string) => string): string {
  const m = (msg ?? "").toLowerCase();
  if (m.includes("location service") && m.includes("disabled")) return t("tr.ph.err.locOff");
  if (m.includes("permission") && (m.includes("denied") || m.includes("not granted"))) return t("tr.ph.err.permDenied");
  if (m.includes("timeout") || m.includes("timed out")) return t("tr.ph.err.timeout");
  return msg ?? "";
}

export function PhoneTab({ trip, onSelect }: { trip: TripDetail; onSelect: (it: TimelineItem) => void }) {
  const { t, lang } = useT();
  const p = trip.phone;
  const label = (k: string, fb: string) => (t(k) !== k ? t(k) : fb);
  const silences = useMemo(() => trip.timeline.filter((i) => SILENCE_TYPES.has(i.type) || i.cat === "tracking"), [trip.timeline]);
  const unknown = !p.app_version && !p.model && !p.heartbeats;
  const net = Object.entries(p.net_states || {});
  const perm = p.permission === "always" ? t("tr.ph.perm.always") : p.permission === "while_in_use" || p.permission === "whileInUse" ? t("tr.ph.perm.whileInUse") : p.permission;
  return (
    <div className="space-y-5">
      {unknown && <p className="rounded-lg border border-ink-800 bg-ink-900/40 px-4 py-3 text-sm text-slate-400">{t("tr.ph.unknown")}</p>}
      <div className="grid grid-cols-2 gap-4 rounded-xl border border-ink-800 bg-ink-900/40 p-4 sm:grid-cols-3 lg:grid-cols-6">
        <Figure label={t("tr.ph.app")} value={p.app_version ? localizeDigits(`${p.app_version}${p.app_build ? ` (${p.app_build})` : ""}`, lang) : "—"} />
        <Figure label={t("tr.ph.device")} value={[p.manufacturer, p.model].filter(Boolean).join(" ") || "—"} sub={p.os ? `${p.os}${p.os_version ? `${dot(lang)}${p.os_version}` : ""}` : undefined} />
        <Figure label={t("tr.ph.permission")} value={perm || "—"} tone={p.permission && p.permission !== "always" ? "warn" : undefined} />
        <Figure label={t("tr.ph.restarts")} value={localizeDigits(String(p.restarts ?? 0), lang)} tone={p.restarts > 2 ? "warn" : undefined} />
        <Figure label={t("tr.ph.battery")} value={p.battery_start != null ? localizeDigits(`${p.battery_start}% → ${p.battery_end ?? "—"}%`, lang) : "—"} sub={p.battery_min != null ? `${t("tr.ph.lowest")} ${localizeDigits(String(p.battery_min), lang)}%` : undefined} />
        <Figure
          label={t("tr.ph.network")}
          value={localizeDigits(String(p.heartbeats ?? 0), lang)}
          sub={net.length ? net.map(([k, v]) => `${t(`tr.ph.${k}`) !== `tr.ph.${k}` ? t(`tr.ph.${k}`) : k} ${localizeDigits(String(v), lang)}`).join(dot(lang)) : undefined}
        />
      </div>

      {p.battery_series?.length > 2 && <BatteryLine series={p.battery_series} />}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Panel title={t("tr.ph.silences")}>
          {silences.length ? <Timeline items={silences} onSelect={onSelect} /> : <p className="py-3 text-sm text-slate-500">{t("tr.ph.noSilence")}</p>}
        </Panel>
        <div className="space-y-5">
          <Panel title={t("tr.ph.check")}>
            {p.pre_trip_check ? (
              <>
                <p className="mb-3 text-xs text-slate-400">{fmtDateTime(p.pre_trip_check.at, lang, { alwaysDate: true })}</p>
                <ul className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                  {Object.entries(p.pre_trip_check.items || {}).map(([k, v]) => (
                    <li key={k} className="flex items-center justify-between gap-2 rounded-md bg-ink-850/60 px-2.5 py-1.5 text-xs">
                      <span className="text-slate-300">{label(`ready.item.${k}`, k.replace(/_/g, " "))}</span>
                      <span className={v === "ok" ? "text-brand-sage" : "text-amber-300"}>{v === "ok" ? "✓" : label(`ready.st.${v}`, String(v))}</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="text-sm text-slate-500">{p.check_skipped ? t("tr.ph.checkSkipped") : "—"}</p>
            )}
          </Panel>
          {p.gps_errors?.length > 0 && (
            <Panel title={t("tr.ph.gpsErrors")}>
              <ul className="space-y-1.5 text-xs">
                {p.gps_errors.map((g, i) => (
                  <li key={i} className="flex gap-3">
                    <span className="shrink-0 font-mono tabular-nums text-slate-500" dir="ltr">{fmtTime(g.at, lang, true)}</span>
                    <span className="text-slate-300">{gpsErrorText(g.message, t)}</span>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          {p.readiness && (
            <Panel title={t("tr.ph.readinessNow")}>
              <p className="text-sm text-slate-300">
                {fmtDateTime(p.readiness.checked_at, lang, { alwaysDate: true })}{dot(lang)}
                <span className={p.readiness.ready ? "text-brand-sage" : "text-amber-300"}>{p.readiness.ready ? t("tr.ph.ready") : "!"}</span>
                {p.readiness.warning_count ? <span className="text-slate-500">{dot(lang)}{lang === "ar" ? countAr(p.readiness.warning_count, "تحذير واحد", "تحذيران", "تحذيرات", "تحذيرًا") : `${p.readiness.warning_count} ${t("tr.ph.warnings")}`}</span> : null}
              </p>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}

function BatteryLine({ series }: { series: [string, number][] }) {
  const { t, lang } = useT();
  const pts = series.map(([at, v]) => [new Date(at).getTime(), v] as const);
  const a = pts[0][0], b = pts[pts.length - 1][0] || a + 1;
  const W = 600, H = 60;
  const d = pts.map(([x, v], i) => `${i ? "L" : "M"}${(((x - a) / Math.max(1, b - a)) * W).toFixed(1)},${(H - (v / 100) * H).toFixed(1)}`).join("");
  return (
    <Panel title={t("tr.ph.battery")}>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-16 w-full" style={{ direction: "ltr" }}>
        <path d={d} fill="none" stroke="#62C492" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="mt-1 flex justify-between text-[11px] text-slate-500" dir="ltr">
        <span>{fmtTime(series[0][0], lang)}</span>
        <span>{fmtTime(series[series.length - 1][0], lang)}</span>
      </div>
    </Panel>
  );
}

// ── Notes & review ────────────────────────────────────────────────────────────
export function NotesTab({ trip, canAct, onChange }: { trip: { ref: string; notes: TripNote[]; reviewed_at?: string | null; reviewed_by_name?: string | null }; canAct: boolean; onChange: () => void }) {
  const { t, lang } = useT();
  const toast = useToast();
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const me = useMemo(() => cachedManagerProfile(), []);
  const isAdmin = !!me && canAccess(me, "manage_settings");

  async function save() {
    if (!body.trim()) return;
    setBusy(true);
    try {
      await addNote(trip.ref, body.trim());
      setBody("");
      onChange();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  async function remove(id: string) {
    try {
      await deleteNote(id);
      onChange();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  }
  const list = [...trip.notes].sort((a, b) => b.created_at.localeCompare(a.created_at));
  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
      <Panel title={t("tr.notes")}>
        {canAct && (
          <div className="mb-4">
            <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={3} placeholder={t("tr.notePlaceholder")} className="w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-brand focus:outline-none" />
            <div className="mt-2 flex justify-end">
              <button onClick={save} disabled={busy || !body.trim()} className="rounded-lg bg-brand px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-sage disabled:opacity-50">{t("tr.addNote")}</button>
            </div>
          </div>
        )}
        {list.length === 0 ? (
          <p className="py-4 text-center text-sm text-slate-500">{t("tr.noNotes")}</p>
        ) : (
          <ul className="space-y-3">
            {list.map((n) => (
              <li key={n.id} className="rounded-lg border border-ink-800 px-3 py-2.5">
                <div className="flex items-center justify-between gap-2 text-xs text-slate-500">
                  <span>
                    <span className="font-medium text-slate-300">{n.author_name ?? "—"}</span>
                    {n.kind !== "note" && <span className={n.kind === "reviewed" ? " text-brand-sage" : ""}> {t(`tr.note.${n.kind}`)}</span>}
                    {dot(lang)}
                    {fmtDateTime(n.created_at, lang, { alwaysDate: true })}
                  </span>
                  {n.kind === "note" && (isAdmin || n.author_id === me?.id) && (
                    <button onClick={() => remove(n.id)} className="text-slate-500 hover:text-red-300">{t("common.delete")}</button>
                  )}
                </div>
                {n.body && <p className="mt-1 whitespace-pre-wrap text-sm text-slate-200">{n.body}</p>}
              </li>
            ))}
          </ul>
        )}
      </Panel>
      {"reviewed_at" in trip && (
        <Panel title={t("tr.reviewed")}>
          <p className="text-sm text-slate-300">
            {trip.reviewed_at ? (
              <>
                <span className="text-brand-sage">✓</span> {t("tr.reviewedBy")} {trip.reviewed_by_name ?? "—"}
                <span className="block text-xs text-slate-500">{fmtDateTime(trip.reviewed_at, lang, { alwaysDate: true })}</span>
              </>
            ) : (
              t("tr.notReviewed")
            )}
          </p>
        </Panel>
      )}
    </div>
  );
}

// ── Logs (administrators) ─────────────────────────────────────────────────────
export function LogsTab({ trip }: { trip: TripDetail }) {
  const { t, lang } = useT();
  const toast = useToast();
  const [kind, setKind] = useState<LogPage["kind"]>("decisions");
  const [page, setPage] = useState(1);
  const [verdict, setVerdict] = useState("");
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [data, setData] = useState<LogPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<number | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    getLogs(trip.id, kind, { page, page_size: 100, verdict: verdict || undefined, source: source || undefined, q: q || undefined })
      .then(setData)
      .catch((e) => toast.error(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trip.id, kind, page, verdict, source, q]);
  useEffect(() => {
    load();
  }, [load]);

  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const rows = data?.rows ?? [];
  const str = (v: unknown) => (v === null || v === undefined ? "" : String(v));

  return (
    <Panel
      title={t("tr.tab.logs")}
      action={
        <div className="flex items-center gap-3">
          <Link href={`/manager/trip-debug?trip=${trip.id}`} className="text-xs text-sky-400 hover:underline">{t("tr.log.deep")} →</Link>
          <button onClick={() => exportLog(trip.id, kind, { verdict: verdict || undefined, source: source || undefined, q: q || undefined }).catch((e) => toast.error(String(e)))} className="rounded-md border border-ink-700 px-2 py-1 text-xs text-slate-300 hover:border-brand hover:text-white">
            {t("tr.log.export")}
          </button>
        </div>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-lg border border-ink-700 p-0.5">
          {(["decisions", "gps", "heartbeats"] as const).map((k) => (
            <button key={k} onClick={() => { setKind(k); setPage(1); setVerdict(""); setSource(""); setQ(""); }} className={"rounded-md px-3 py-1 text-xs font-medium " + (kind === k ? "bg-brand text-white" : "text-slate-400 hover:text-white")}>
              {t(`tr.log.${k}`)}
            </button>
          ))}
        </div>
        {kind === "gps" && (
          <select value={verdict} onChange={(e) => { setVerdict(e.target.value); setPage(1); }} className="rounded-lg border border-ink-700 bg-ink-850 px-2 py-1 text-xs text-slate-200">
            <option value="">{t("tr.log.all")}</option>
            <option value="accepted">{t("tr.log.accepted")}</option>
            <option value="rejected">{t("tr.log.rejected")}</option>
          </select>
        )}
        {kind === "decisions" && (
          <>
            <select value={source} onChange={(e) => { setSource(e.target.value); setPage(1); }} className="rounded-lg border border-ink-700 bg-ink-850 px-2 py-1 text-xs text-slate-200">
              <option value="">{t("tr.log.all")}</option>
              <option value="app">{t("tr.log.app")}</option>
              <option value="server">{t("tr.log.server")}</option>
            </select>
            <input value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder={t("tr.log.filter")} className="w-56 rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1 text-xs text-slate-100 placeholder:text-slate-500 focus:border-brand focus:outline-none" />
          </>
        )}
        <span className="ms-auto text-xs tabular-nums text-slate-500">{data ? localizeDigits(String(data.total), lang) : ""}</span>
      </div>
      {kind === "decisions" && data?.types && data.types.length > 0 && !q && (
        <div className="mb-3 flex flex-wrap gap-1">
          {data.types.slice(0, 16).map(([k, n]) => (
            <button key={k} onClick={() => { setQ(k.split(":")[1] ?? k); setPage(1); }} className="rounded-full border border-ink-700 px-2 py-0.5 font-mono text-[10px] text-slate-400 hover:text-white" dir="ltr">
              {k} <span className="text-slate-600">{n}</span>
            </button>
          ))}
        </div>
      )}
      <div className="table-scroll max-h-[560px] overflow-auto rounded-lg border border-ink-800">
        <table className="w-full min-w-[720px] text-xs">
          <thead className="sticky top-0 bg-ink-900">
            <tr className="text-start text-[10px] uppercase tracking-wider text-slate-500">
              <th className="px-3 py-2 text-start font-medium">{t("tr.log.time")}</th>
              {kind === "decisions" && <><th className="px-3 py-2 text-start font-medium">{t("tr.log.source")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.type")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.message")}</th></>}
              {kind === "gps" && <><th className="px-3 py-2 text-start font-medium">{t("tr.kmh")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.accuracy")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.delay")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.ph.battery")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.reason")}</th></>}
              {kind === "heartbeats" && <><th className="px-3 py-2 text-start font-medium">{t("tr.ph.battery")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.ph.network")}</th><th className="px-3 py-2 text-start font-medium">{t("tr.log.delay")}</th></>}
            </tr>
          </thead>
          <tbody className={loading ? "opacity-50" : ""}>
            {rows.map((r, i) => {
              const at = str(r.occurred_at ?? r.recorded_at ?? r.sent_at);
              return (
                <tr key={str(r.id) + i} className="border-t border-ink-800/70 align-top">
                  <td className="whitespace-nowrap px-3 py-1.5 font-mono tabular-nums text-slate-400" dir="ltr">{fmtTime(at, lang, true)}</td>
                  {kind === "decisions" && (
                    <>
                      <td className="px-3 py-1.5 text-slate-500">{str(r.source)}</td>
                      <td className="px-3 py-1.5 font-mono text-slate-300" dir="ltr">{str(r.type)}</td>
                      <td className="px-3 py-1.5 text-slate-300">
                        <button onClick={() => setOpen(open === i ? null : i)} className="text-start hover:text-white">{str(r.text ?? r.message) || "…"}</button>
                        {open === i && <pre className="mt-1 max-h-60 overflow-auto rounded bg-ink-950 p-2 text-[10px] text-slate-400" dir="ltr">{JSON.stringify(r.payload, null, 2)}</pre>}
                      </td>
                    </>
                  )}
                  {kind === "gps" && (
                    <>
                      <td className="px-3 py-1.5 tabular-nums text-slate-200">{r.kmh != null ? Math.round(Number(r.kmh)) : "—"}</td>
                      <td className="px-3 py-1.5 tabular-nums text-slate-400">{r.accuracy != null ? `${Math.round(Number(r.accuracy))} m` : "—"}</td>
                      <td className="px-3 py-1.5 tabular-nums text-slate-400">{r.lag_s != null ? fmtDur(Number(r.lag_s), lang) : "—"}</td>
                      <td className="px-3 py-1.5 tabular-nums text-slate-400">{r.battery != null ? `${str(r.battery)}%` : "—"}</td>
                      <td className={"px-3 py-1.5 " + (r.accepted ? "text-slate-500" : "text-amber-300")}>{r.accepted ? t("tr.log.accepted") : str(r.reject_reason) || t("tr.log.rejected")}</td>
                    </>
                  )}
                  {kind === "heartbeats" && (
                    <>
                      <td className="px-3 py-1.5 tabular-nums text-slate-300">{r.battery != null ? `${str(r.battery)}%` : "—"}</td>
                      <td className="px-3 py-1.5 text-slate-300">{str(r.net_state)}</td>
                      <td className="px-3 py-1.5 tabular-nums text-slate-400">{r.lag_s != null ? fmtDur(Number(r.lag_s), lang) : "—"}</td>
                    </>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="mt-3 flex items-center justify-between text-xs text-slate-500">
        <span>{t("tr.log.retention").replace("{n}", localizeDigits(String(trip.log_retention_days), lang))}</span>
        {pages > 1 && (
          <div className="flex items-center gap-2">
            <button disabled={page <= 1} onClick={() => setPage(page - 1)} className="rounded-md border border-ink-700 px-2 py-1 disabled:opacity-40">{t("tr.prev")}</button>
            <span className="tabular-nums">{localizeDigits(`${page} / ${pages}`, lang)}</span>
            <button disabled={page >= pages} onClick={() => setPage(page + 1)} className="rounded-md border border-ink-700 px-2 py-1 disabled:opacity-40">{t("tr.next")}</button>
          </div>
        )}
      </div>
    </Panel>
  );
}

// ── A scheduled run that never started ────────────────────────────────────────
export function PlanView({ plan, onChange }: { plan: PlanDetail; onChange: () => void }) {
  const { t, lang } = useT();
  const me = useMemo(() => cachedManagerProfile(), []);
  const canAct = !!me && canAccess(me, "manage_trips");
  const school = plan.module === "school";
  const msg = plan.status === "not_started" ? t("tr.plan.notStarted") : plan.status === "late_start" ? t("tr.plan.late") : t("tr.plan.upcoming");
  const tone = plan.status === "not_started" ? "border-red-500/40 bg-red-500/[0.07] text-red-100" : plan.status === "late_start" ? "border-amber-400/40 bg-amber-400/[0.07] text-amber-100" : "border-ink-800 bg-ink-900/40 text-slate-300";
  return (
    <div className="space-y-5">
      <Link href="/manager/trips" className="inline-flex items-center gap-1 text-sm text-slate-400 hover:text-white">
        <span aria-hidden className="rtl:rotate-180">←</span> {t("tr.back")}
      </Link>
      <header className="rounded-2xl border border-ink-800 bg-ink-900/50 p-5">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold text-white">{t("tr.plan.title")}</h1>
          <StatusPill status={plan.status} />
        </div>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-300">
          <span className="inline-flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: plan.route?.color || "#64748b" }} />
            <span className="font-medium text-white">{plan.route?.name ?? "—"}</span>
          </span>
          <span>{fmtDate(plan.assignment.trip_date, lang)}</span>
          {plan.assignment.shift_label && <span className="text-slate-400">{plan.assignment.shift_label}</span>}
          <span><span className="text-slate-500">{school ? t("tr.supervisor") : t("tr.driver")}: </span>{plan.driver?.name ?? "—"}</span>
          <span><span className="text-slate-500">{t("tr.vehicle")}: </span>{plan.vehicle?.bus_number ?? "—"}</span>
        </div>
        <div className="mt-5 grid grid-cols-2 gap-4 border-t border-ink-800 pt-4 sm:grid-cols-4">
          <Figure label={t("tr.scheduled")} value={plan.sched_start ? fmtTime(plan.sched_start, lang) : "—"} sub={plan.sched_end ? `→ ${fmtTime(plan.sched_end, lang)}` : undefined} />
          <Figure label={t("tr.stops")} value={localizeDigits(String(plan.stops.length), lang)} />
          <Figure
            label={t("tr.plan.readiness")}
            value={plan.readiness ? (plan.readiness.ready ? t("tr.ph.ready") : "!") : "—"}
            sub={plan.readiness ? fmtDateTime(plan.readiness.checked_at, lang) : undefined}
            tone={plan.readiness && !plan.readiness.ready ? "warn" : undefined}
          />
          {plan.driver?.phone && <Figure label={t("tr.plan.callDriver")} value={<a href={`tel:${plan.driver.phone}`} className="hover:text-brand-sage" dir="ltr">{plan.driver.phone}</a>} />}
        </div>
      </header>
      <div className={"rounded-xl border px-4 py-3 text-sm " + tone}>
        {msg}
        {plan.started_trip && (
          <Link href={tripHref(plan.started_trip.id)} className="ms-2 font-medium underline">
            {t("tr.plan.started")} {plan.started_trip.trip_no ? `TR-${plan.started_trip.trip_no}` : ""}
          </Link>
        )}
      </div>
      {plan.events.length > 0 && (
        <Panel title={t("tr.events")}>
          <ul className="space-y-2">
            {plan.events.map((e) => (
              <li key={e.id} className="flex items-start gap-2 text-sm">
                <span className={"mt-1.5 h-2 w-2 shrink-0 rounded-full " + SEV[e.severity].dot} />
                <span className="text-slate-200">{(lang === "ar" ? e.message_ar : e.message_en) || e.type_label}</span>
              </li>
            ))}
          </ul>
        </Panel>
      )}
      <NotesTab trip={{ ref: plan.ref, notes: plan.notes }} canAct={canAct} onChange={onChange} />
    </div>
  );
}
