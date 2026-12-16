"use client";

// One alert, opened in place: what happened in one line, the figures that
// matter, what to do about it, where it happened (start, worst moment, end, the
// path really driven and the planned route), the speed against the limit in
// force, the alert's own steps, the cause of a silence, what the trip was doing
// at that moment, this driver's and this place's history, and everything that
// was done about it. One click opens the trip page at that very moment.

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { alertLabel } from "@/lib/alertText";
import { fmtTime, fmtDateTime, localizeDigits } from "@/lib/time";
import { getTrack, tripHref, type TripTrack } from "@/lib/trips";
import {
  getAlertContext,
  resolveAlert,
  noteAlert,
  calledDriver,
  notifyRiders,
  feedbackAlert,
  applyTuning,
  type Alert,
  type AlertContext,
  type TuningSuggestion,
  type Resolution,
} from "@/lib/alerts";
import ReplayMap, { type MapPin, type MapStop } from "@/components/trips/ReplayMap";
import SpeedChart from "@/components/trips/SpeedChart";
import RouteDistanceChart from "./RouteDistanceChart";
import { fmtDur, fmtNum, dot, countAr } from "@/components/trips/ui";
import DeliveryList from "@/components/notify/DeliveryList";
import { markSeen } from "@/lib/push";
import { fill, useNow, lastedS, worstText, limitText, SEV_HEX, SevChip, LivePill, alertsWord, driversWord, schoolT } from "./util";

const SILENCE = ["connection_lost", "gps_lost", "offline"];
const NO_SPEED = ["connection_lost", "gps_lost", "offline", "trip_started", "trip_ended", "trip_not_started", "connection_restored", "off_route"];
// off the route: the evidence is the distance from the planned line, not the speed
const ROUTE_DIST = ["off_route"];
const DELAY = ["running_late", "trip_not_started"];
const PAD_MS = 90_000;

function slice(tr: TripTrack, a: number, b: number): TripTrack {
  const idx: number[] = [];
  for (let i = 0; i < tr.t.length; i++) if (tr.t[i] >= a && tr.t[i] <= b) idx.push(i);
  const pick = <T,>(arr: T[]) => idx.map((i) => arr[i]);
  return { ...tr, count: idx.length, t: pick(tr.t), lat: pick(tr.lat), lng: pick(tr.lng), kmh: pick(tr.kmh), limit: pick(tr.limit), heading: pick(tr.heading) };
}

const ms = (iso: string | null | undefined) => (iso ? new Date(iso).getTime() : null);

export default function AlertDetail({
  alert: a,
  onClose,
  onChanged,
  onFilter,
  canAct,
  canSettings,
  isSchool,
}: {
  alert: Alert;
  onClose: () => void;
  onChanged: (patch: Partial<Alert> & { id: string }) => void;
  onFilter: (f: { driver_id?: string; type?: string }) => void;
  canAct: boolean;
  canSettings: boolean;
  isSchool: boolean;
}) {
  const { t: t0, lang } = useT();
  const t = useMemo(() => schoolT(t0, isSchool), [t0, isSchool]);
  const toast = useToast();
  const now = useNow(1000);
  const [ctx, setCtx] = useState<AlertContext | null>(null);
  const [track, setTrack] = useState<TripTrack | null>(null);
  const [cursor, setCursor] = useState<number | null>(ms(a.peak_at) ?? ms(a.started_at));
  const [note, setNote] = useState("");
  const [extraNote, setExtraNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [notifyOpen, setNotifyOpen] = useState(false);
  const [suggestion, setSuggestion] = useState<TuningSuggestion | null>(null);
  const [feedbackSent, setFeedbackSent] = useState(false);
  const ongoing = a.status === "ongoing";
  const typeLabel = alertLabel(t, lang, a.type, { type_label: a.type_label, type_label_ar: a.type_label_ar });

  const loadCtx = useCallback(async () => {
    try {
      setCtx(await getAlertContext(a.id));
    } catch {
      /* the alert itself still shows */
    }
  }, [a.id]);

  useEffect(() => {
    setCtx(null);
    setTrack(null);
    setNote("");
    setNotifyOpen(false);
    setSuggestion(null);
    setFeedbackSent(false);
    setCursor(ms(a.peak_at) ?? ms(a.started_at));
    loadCtx();
    // opening an urgent alert acknowledges it: stops the email safety net and the escalation
    if (canAct && a.severity === "red") markSeen(a.id).then((r) => {
        if (r?.ok) loadCtx();
      });
    if (a.trip_id && !["trip_not_started"].includes(a.type)) getTrack(a.trip_id, 9000).then(setTrack).catch(() => setTrack(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [a.id]);

  // While it is still going on: the path, the figures and the context keep up.
  useEffect(() => {
    if (!ongoing) return;
    const id = window.setInterval(() => {
      loadCtx();
      if (a.trip_id) getTrack(a.trip_id, 9000).then(setTrack).catch(() => undefined);
    }, 15_000);
    return () => window.clearInterval(id);
  }, [ongoing, a.trip_id, loadCtx]);

  const startMs = ms(a.started_at) ?? 0;
  // still going on: everything recorded since it started (the path grows with each refresh)
  const endMs = ms(a.ended_at) ?? (ongoing ? Number.MAX_SAFE_INTEGER - PAD_MS : ms(a.last_seen_at) ?? startMs);
  const part = useMemo(() => (track ? slice(track, startMs - PAD_MS, endMs + PAD_MS) : null), [track, startMs, endMs]);

  const pins: MapPin[] = useMemo(() => {
    const p: MapPin[] = [];
    if (a.lat != null && a.lng != null) p.push({ id: "start", lat: a.lat, lng: a.lng, color: "#cbd5e1", title: t("al.d.pin.start") });
    if (a.peak_lat != null && a.peak_lng != null && a.kind === "episode") p.push({ id: "peak", lat: a.peak_lat, lng: a.peak_lng, color: SEV_HEX[a.severity], title: t("al.d.pin.peak") });
    if (a.end_lat != null && a.end_lng != null && !ongoing) p.push({ id: "end", lat: a.end_lat, lng: a.end_lng, color: "#64748b", title: t("al.d.pin.end") });
    if (!p.length && a.lat != null && a.lng != null) p.push({ id: "here", lat: a.lat, lng: a.lng, color: SEV_HEX[a.severity], title: typeLabel });
    return p;
  }, [a, ongoing, t, typeLabel]);

  const fitTo = useMemo(() => {
    const pts: [number, number][] = pins.map((p) => [p.lng, p.lat]);
    if (part) for (let i = 0; i < part.t.length; i++) pts.push([part.lng[i], part.lat[i]]);
    return pts;
  }, [pins, part]);

  const stops: MapStop[] = useMemo(
    () =>
      (ctx?.trip?.stops ?? []).map((s) => ({
        id: s.stop_id,
        lat: s.lat,
        lng: s.lng,
        order: s.order,
        name: s.name,
        tone: s.removed ? "removed" : s.served ? "served" : "pending",
      })),
    [ctx],
  );

  const showSpeed = !!part && part.t.length >= 3 && !NO_SPEED.includes(a.type) && part.kmh.some((v) => v != null);
  const routeLine = (ctx?.trip?.route?.geometry?.coordinates ?? null) as [number, number][] | null;
  const showDist = !!part && part.t.length >= 2 && ROUTE_DIST.includes(a.type) && !!routeLine && routeLine.length > 1;
  const marks = [
    { at: startMs, color: "#cbd5e1" },
    ...(ms(a.peak_at) ? [{ at: ms(a.peak_at) as number, color: SEV_HEX[a.severity] }] : []),
    ...(!ongoing && ms(a.ended_at) ? [{ at: ms(a.ended_at) as number, color: "#64748b" }] : []),
  ];

  async function act(kind: Resolution | "reopen") {
    setBusy(kind);
    try {
      const r = await resolveAlert(a.id, kind, kind === "reopen" ? undefined : note);
      onChanged({ id: a.id, ...r, is_read: true });
      setNote("");
      toast.success(t("toast.saved"));
      loadCtx();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function saveNote() {
    if (!extraNote.trim()) return;
    setBusy("note");
    try {
      await noteAlert(a.id, extraNote.trim());
      setExtraNote("");
      loadCtx();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function sendNotice(again: boolean) {
    setBusy("notify");
    try {
      const r = await notifyRiders(a.id, { again });
      toast.success(fill(t("al.a.sentTo"), { n: localizeDigits(String(r.recipients), lang) }));
      setNotifyOpen(false);
      loadCtx();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function notUseful() {
    setBusy("feedback");
    try {
      const r = await feedbackAlert(a.id, false);
      setFeedbackSent(true);
      setSuggestion(r.suggestion);
      if (!r.suggestion) toast.success(t("al.a.thanks"));
      loadCtx();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  async function apply(s: TuningSuggestion) {
    setBusy("apply");
    try {
      await applyTuning(s.type, s.severity);
      toast.success(t("al.a.applied"));
      setSuggestion(null);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  const text = localizeDigits((lang === "ar" ? a.message_ar : a.message_en) || a.message_en || typeLabel, lang);
  const worst = worstText(a, lang);
  const limit = limitText(a, lang, t);
  const lasted = lastedS(a, now);
  const driver = ctx?.trip?.people?.driver ?? null;
  const busDriver = ctx?.trip?.people?.bus_driver ?? null;
  const notified = (ctx?.actions ?? []).filter((x) => x.kind === "riders_notified");
  const resolvedTone = a.resolution === "handled" ? "border-accent-line bg-accent-soft text-accent" : "border-line-strong bg-hover text-body";

  // the alert's own steps
  const steps: { at: string; label: string; color: string; sub?: string }[] = [];
  if (a.started_at) steps.push({ at: a.started_at, label: t("al.d.tl.start"), color: "#cbd5e1" });
  if (a.levels?.yellow?.at) steps.push({ at: a.levels.yellow.at, label: t("al.d.tl.yellow"), color: SEV_HEX.yellow });
  if (a.levels?.red?.at) steps.push({ at: a.levels.red.at, label: t("al.d.tl.red"), color: SEV_HEX.red });
  if (a.peak_at && a.kind === "episode" && worst) steps.push({ at: a.peak_at, label: t("al.d.tl.peak"), color: SEV_HEX[a.severity], sub: worst });
  if (!ongoing && a.ended_at && a.kind === "episode") steps.push({ at: a.ended_at, label: t("al.d.tl.end"), color: "#64748b" });
  steps.sort((x, y) => (ms(x.at) ?? 0) - (ms(y.at) ?? 0));

  const cause = ctx?.cause ?? null;
  const ev = (cause?.evidence ?? {}) as { last_beat?: string; next_beat?: string; no_beat_s?: number; queues_offline?: boolean };
  const why = cause ? (lang === "ar" ? cause.text_ar : cause.text_en)?.replace(/^(cause: |السبب: )/, "") : null;

  const trip = ctx?.trip ?? null;
  const hist = ctx?.driver_history ?? null;
  const spot = ctx?.hotspot ?? null;

  return (
    <div className="flex h-full flex-col">
      {/* header */}
      <div className="flex items-start gap-3 border-b border-line px-5 pb-4 pt-5" style={{ boxShadow: `inset 0 3px 0 ${SEV_HEX[a.severity]}` }}>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="t-sec">{typeLabel}</h2>
            <SevChip s={a.severity} t={t} />
            {ongoing ? <LivePill t={t} /> : <span className="text-xs text-muted">{t("ev.ended")}</span>}
            {a.resolution && (
              <span className={"chip " + resolvedTone}>{t(`al.f.${a.resolution}`)}</span>
            )}
          </div>
          <p className="mt-2 text-[15px] leading-relaxed text-fg">{text}</p>
        </div>
        <button onClick={onClose} aria-label={t("al.d.close")} title={t("al.d.close")} className="rounded-lg p-1.5 text-muted transition-colors hover:bg-hover hover:text-fg">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
        </button>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
        {/* figures */}
        <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4">
          <Fig label={t("al.d.when")} value={a.started_at ? fmtTime(a.started_at, lang) : "—"} sub={a.started_at ? fmtDateTime(a.started_at, lang, { alwaysDate: true }).replace(fmtTime(a.started_at, lang), "").trim().replace(/[,،]$/, "") : undefined} />
          {a.kind === "episode" && (
            <Fig
              label={t("al.d.lasted")}
              value={fmtDur(lasted, lang)}
              sub={ongoing ? t("al.d.soFar") : a.ended_at ? `${fmtTime(a.started_at, lang)} – ${fmtTime(a.ended_at, lang)}` : undefined}
              tone={ongoing ? "live" : undefined}
            />
          )}
          {worst && <Fig label={t("al.d.worst")} value={worst} tone={a.severity === "red" ? "bad" : a.severity === "yellow" ? "warn" : undefined} />}
          {limit && <Fig label={t("al.d.limit")} value={limit.split(/[,،] /)[0]} sub={limit.split(/[,،] /)[1]} />}
          {!worst && (
            <Fig
              label={t("al.d.who")}
              value={a.driver_name ?? "—"}
              sub={[a.vehicle_bus_number ? localizeDigits(a.vehicle_bus_number, lang) : null, a.route_name].filter(Boolean).join(dot(lang)) || undefined}
            />
          )}
        </div>
        {worst && (
          <div className="-mt-1 text-sm text-muted">
            <span className="text-fg">{a.driver_name ?? "—"}</span>
            {[a.vehicle_bus_number ? localizeDigits(a.vehicle_bus_number, lang) : null, a.route_name].filter(Boolean).map((x) => (
              <span key={x as string}>
                {dot(lang)}
                {x}
              </span>
            ))}
          </div>
        )}

        {/* act */}
        <section className="border-t border-line pt-4">
          <h3 className="mb-3 text-[13px] font-semibold text-fg">{t("al.a.title")}</h3>
          {!canAct ? (
            <p className="text-sm text-muted">{t("al.a.readOnly")}</p>
          ) : a.resolution ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="text-sm text-body">
                {a.resolution === "handled" ? fill(t("al.row.handledBy"), { n: a.resolved_by_name ?? "—" }) : t(`al.f.${a.resolution}`)}
                {a.resolved_at && <span className="text-muted">{dot(lang)}{fmtDateTime(a.resolved_at, lang, { alwaysDate: true })}</span>}
                {a.resolution_note && <div className="mt-1 text-muted">“{a.resolution_note}”</div>}
              </div>
              <button disabled={!!busy} onClick={() => act("reopen")} className="btn btn-line btn-sm disabled:opacity-50">
                {t("al.a.reopen")}
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && act("handled")}
                  placeholder={t("al.a.notePh")}
                  maxLength={1000}
                  className="field min-w-0 flex-1"
                />
                <button disabled={!!busy} onClick={() => act("handled")} className="btn btn-primary disabled:opacity-60">
                  {t("al.a.handle")}
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button disabled={!!busy} onClick={() => act("false_alarm")} className="btn btn-line btn-sm disabled:opacity-50">
                  {t("al.a.false")}
                </button>
                <button disabled={!!busy} onClick={() => act("test")} className="btn btn-line btn-sm disabled:opacity-50">
                  {t("al.a.test")}
                </button>
                <span className="text-xs text-muted">{t("al.a.falseHint")}</span>
              </div>
            </div>
          )}

          {canAct && (
            <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-4">
              {[driver, busDriver].filter(Boolean).map((p, i) =>
                p?.phone ? (
                  <a
                    key={i}
                    href={`tel:${p.phone}`}
                    onClick={() => calledDriver(a.id, i === 0 ? "driver" : "bus_driver").then(loadCtx).catch(() => undefined)}
                    className="btn btn-line btn-sm inline-flex items-center gap-2"
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.18 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.1 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z" /></svg>
                    {fill(t("al.a.call"), { n: p.name ?? "" })}
                    <span dir="ltr" className="tnum text-xs text-muted">{p.phone}</span>
                  </a>
                ) : null,
              )}
              {driver && !driver.phone && <span className="text-xs text-muted">{t("al.a.noPhone")}</span>}
              {DELAY.includes(a.type) && a.route_id && (
                <button
                  onClick={() => setNotifyOpen((o) => !o)}
                  className="inline-flex items-center gap-2 rounded-lg border border-warn-line px-3 py-1.5 text-sm text-warn transition-colors hover:bg-warn-soft"
                >
                  {isSchool ? t("al.a.notifyParents") : t("al.a.notifyRiders")}
                  {notified.length > 0 && <span className="text-xs text-warn">✓ {fmtTime(notified[notified.length - 1].created_at, lang)}</span>}
                </button>
              )}
            </div>
          )}

          {notifyOpen && (
            <div className="note note-warn mt-3">
              <p className="text-body">{isSchool ? t("al.a.notifyParentsHint") : t("al.a.notifyRidersHint")}</p>
              <NoticePreview a={a} lang={lang} route={a.route_name} />
              <div className="mt-3 flex justify-end gap-2">
                <button onClick={() => setNotifyOpen(false)} className="btn btn-line btn-sm">{t("common.cancel")}</button>
                <button disabled={busy === "notify"} onClick={() => sendNotice(notified.length > 0)} className="rounded-lg bg-warn-solid px-4 py-1.5 text-sm font-medium text-faint hover:bg-warn-solid/90 disabled:opacity-60">
                  {notified.length > 0 ? t("al.a.sendAgain") : t("al.a.send")}
                </button>
              </div>
            </div>
          )}
        </section>

        {/* where */}
        {(part || pins.length > 0) && (
          <section>
            <SectionTitle>{t("al.d.map")}</SectionTitle>
            <div className="overflow-hidden rounded-[6px] border border-line">
              <ReplayMap
                key={a.id}
                track={part && part.t.length > 1 ? part : null}
                geometry={trip?.route?.geometry ?? null}
                stops={stops}
                pins={pins}
                cursor={cursor}
                fitTo={fitTo}
                onPathClick={setCursor}
                className="h-[300px]"
              />
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-muted">
              <Legend color="#cbd5e1" dotted={false} round label={t("al.d.pin.start")} />
              {pins.some((p) => p.id === "peak") && <Legend color={SEV_HEX[a.severity]} round label={t("al.d.pin.peak")} />}
              {pins.some((p) => p.id === "end") && <Legend color="#64748b" round label={t("al.d.pin.end")} />}
              {part && part.t.length > 1 && <Legend color="#3AA76D" label={t("al.d.lg.path")} />}
              {a.type === "speeding" && <Legend color="#ef4444" label={t("al.d.lg.over")} />}
              {trip?.route?.geometry && <Legend color="#60a5fa" dashed label={t("al.d.lg.plan")} />}
              {part && part.t.length > 1 && part.t.some((v, i) => i > 0 && v - part.t[i - 1] > part.gap_ms) && <Legend color="#94a3b8" dotted label={t("al.d.lg.gap")} />}
            </div>
            {SILENCE.includes(a.type) && track && (!part || part.t.length < 2) && <p className="mt-2 text-xs text-muted">{t("al.d.noPath")}</p>}
          </section>
        )}

        {/* speed */}
        {showSpeed && part && (
          <section>
            <SectionTitle>{t("al.d.speed")}</SectionTitle>
            <div className="border-t border-line pt-4">
              <SpeedChart track={part} cursor={cursor} onSeek={setCursor} height={170} marks={marks} />
            </div>
          </section>
        )}

        {/* distance from the planned route (off route) */}
        {showDist && part && routeLine && (
          <section>
            <SectionTitle>{t("al.d.offDist")}</SectionTitle>
            <div className="border-t border-line pt-4">
              <RouteDistanceChart track={part} line={routeLine} allowed={a.limit_value} cursor={cursor} onSeek={setCursor} />
            </div>
          </section>
        )}

        {/* why (a silence) */}
        {SILENCE.includes(a.type) && cause && (
          <section className="border-t border-line pt-4">
            <div className="flex flex-wrap items-center gap-2">
              <SectionTitle inline>{t("al.d.why")}</SectionTitle>
              <span className="rounded-full border border-line-strong bg-canvas px-2 py-0.5 text-[12px] font-medium text-fg">{lang === "ar" ? cause.label_ar : cause.label_en}</span>
            </div>
            {why && <p className="mt-2 text-sm leading-relaxed text-body">{localizeDigits(why, lang)}</p>}
            {(ev.last_beat || ev.next_beat || ev.no_beat_s) && (
              <dl className="mt-3 grid grid-cols-3 gap-3 text-sm">
                {ev.last_beat && <Fact k={t("al.d.ev.lastBeat")} v={fmtTime(ev.last_beat, lang, true)} />}
                {ev.no_beat_s != null && <Fact k={t("al.d.ev.noBeat")} v={fmtDur(ev.no_beat_s, lang)} />}
                {ev.next_beat && <Fact k={t("al.d.ev.nextBeat")} v={fmtTime(ev.next_beat, lang, true)} />}
              </dl>
            )}
            {ev.queues_offline && cause.code === "app_closed" && <p className="mt-3 text-xs leading-relaxed text-muted">{t("al.d.ev.queued")}</p>}
            {cause.basis && t(`al.d.basis.${cause.basis}`) !== `al.d.basis.${cause.basis}` && <p className="mt-2 text-[12px] text-muted">{t(`al.d.basis.${cause.basis}`)}</p>}
          </section>
        )}

        <div className="grid gap-5 lg:grid-cols-2">
          {/* steps */}
          {steps.length > 0 && (
            <section>
              <SectionTitle>{t("al.d.steps")}</SectionTitle>
              <ol className="relative space-y-3 border-s border-line ps-4">
                {steps.map((s, i) => (
                  <li key={i} className="relative">
                    <span className="absolute -start-[21px] top-1.5 h-2.5 w-2.5 rounded-full ring-2 ring-line-strong" style={{ background: s.color }} />
                    <button onClick={() => setCursor(ms(s.at))} className="text-start">
                      <div className="text-sm text-fg">
                        {s.label}
                        {s.sub && <span className="text-muted">{dot(lang)}{s.sub}</span>}
                      </div>
                      <div className="text-xs tabular-nums text-muted">{fmtTime(s.at, lang, true)}</div>
                    </button>
                  </li>
                ))}
                {ongoing && (
                  <li className="relative">
                    <span className="absolute -start-[21px] top-1.5 h-2.5 w-2.5 animate-pulse rounded-full bg-info-solid ring-2 ring-line-strong" />
                    <div className="text-sm text-info">{t("al.d.tl.still")}</div>
                  </li>
                )}
              </ol>
            </section>
          )}

          {/* context */}
          <section className="space-y-4">
            {trip && (
              <div>
                <SectionTitle>{t("al.d.moment")}</SectionTitle>
                <dl className="space-y-2 text-sm">
                  {trip.before_first_stop ? (
                    <Row k={t("al.d.lastStop")} v={t("al.d.beforeFirst")} />
                  ) : trip.last_stop ? (
                    <Row
                      k={t("al.d.lastStop")}
                      v={stopName(trip.last_stop.name, trip.last_stop.order, lang)}
                      sub={trip.last_stop.arrival ? fill(t("al.d.reachedAt"), { t: fmtTime(trip.last_stop.arrival, lang) }) : undefined}
                    />
                  ) : null}
                  {trip.next_stop && (
                    <Row
                      k={t("al.d.nextStop")}
                      v={stopName(trip.next_stop.name, trip.next_stop.order, lang)}
                      sub={[
                        trip.next_stop.planned_at ? fill(t("al.d.dueAt"), { t: fmtTime(trip.next_stop.planned_at, lang) }) : null,
                        trip.next_stop.arrival ? fill(t("al.d.reachedAt"), { t: fmtTime(trip.next_stop.arrival, lang) }) : null,
                      ]
                        .filter(Boolean)
                        .join(dot(lang))}
                    />
                  )}
                  {trip.stops_total > 0 && (
                    <Row k={t("al.d.stopsDone")} v={localizeDigits(`${trip.stops_served_by_then} / ${trip.stops_total}`, lang)} />
                  )}
                  {trip.running_late?.minutes != null && trip.running_late.minutes > 0 && (
                    <Row
                      k={t("tr.late")}
                      v={<span className="text-warn">{fill(t("al.d.lateBy"), { d: fmtDur(trip.running_late.minutes * 60, lang) })}</span>}
                      sub={trip.running_late.stop ? fill(t("al.d.lateAt"), { s: trip.running_late.stop }) : undefined}
                    />
                  )}
                  {trip.riders && (trip.riders.module === "school" || trip.riders.on_route > 0) && (
                    <Row k={t("al.d.riders")} v={ridersText(trip.riders, lang)} />
                  )}
                </dl>
              </div>
            )}
            {hist && a.driver_id && (
              <div>
                <SectionTitle>{t("al.d.driverHist")}</SectionTitle>
                <p className="text-sm text-body">{historyText(hist, typeLabel, lang, isSchool)}</p>
                <p className="mt-1 text-xs text-muted">{history30Text(hist, lang)}</p>
                <button onClick={() => onFilter({ driver_id: a.driver_id as string })} className="mt-1.5 text-xs text-accent hover:underline">
                  {t("al.s.show")} {lang === "ar" ? "←" : "→"}
                </button>
              </div>
            )}
            {spot && a.lat != null && (
              <div>
                <SectionTitle>
                  {t("al.d.place")}
                  {spot.is_hotspot && <span className="ms-2 rounded-full bg-bad-soft px-1.5 py-px text-[11.5px] font-medium text-bad">{t("al.d.hotspot")}</span>}
                </SectionTitle>
                <p className="text-sm text-body">{placeText(spot, lang, t)}</p>
              </div>
            )}
          </section>
        </div>

        {/* who was notified */}
        <section>
          <SectionTitle>{t("nt.who.title")}</SectionTitle>
          {!ctx ? (
            <p className="text-sm text-muted">{t("common.loading")}</p>
          ) : (
            <WhoWasNotified d={ctx.delivery ?? null} severity={a.severity} t={t} lang={lang} canSettings={canSettings} />
          )}
        </section>

        {/* what was done */}
        <section>
          <SectionTitle>{t("al.a.done")}</SectionTitle>
          {!ctx ? (
            <p className="text-sm text-muted">{t("common.loading")}</p>
          ) : ctx.actions.length === 0 ? (
            <p className="text-sm text-muted">{t("al.a.nothing")}</p>
          ) : (
            <ul className="space-y-2">
              {ctx.actions.map((x) => (
                <li key={x.id} className="flex items-start gap-3 text-sm">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-faint" />
                  <div className="min-w-0">
                    <span className="text-fg">{t(`al.act.${x.kind}`)}</span>
                    {x.kind === "riders_notified" && typeof x.meta?.recipients === "number" && (
                      <span className="text-muted">{dot(lang)}{fill(t("al.a.sentTo"), { n: localizeDigits(String(x.meta.recipients), lang) })}</span>
                    )}
                    <span className="text-muted">
                      {dot(lang)}
                      {x.actor_name ?? "—"}
                      {dot(lang)}
                      {fmtDateTime(x.created_at, lang, { alwaysDate: true })}
                    </span>
                    {x.note && <div className="text-muted">“{x.note}”</div>}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {canAct && (
            <div className="mt-3 flex gap-2">
              <input
                value={extraNote}
                onChange={(e) => setExtraNote(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && saveNote()}
                placeholder={t("al.a.addNote")}
                maxLength={1000}
                className="field field-sm min-w-0 flex-1"
              />
              <button disabled={!extraNote.trim() || busy === "note"} onClick={saveNote} className="btn btn-line btn-sm disabled:opacity-40">
                {t("common.save")}
              </button>
            </div>
          )}
          {canAct && a.severity !== "green" && (
            <div className="mt-4">
              {!feedbackSent ? (
                <button disabled={busy === "feedback"} onClick={notUseful} className="text-xs text-muted underline-offset-2 hover:text-fg hover:underline">
                  {t("al.a.notUseful")}
                </button>
              ) : suggestion ? (
                <div className="rounded-[6px] bg-sunken p-3 text-sm">
                  <p className="text-body">{tuningText(suggestion, lang, t)}</p>
                  {canSettings && (
                    <button disabled={busy === "apply"} onClick={() => apply(suggestion)} className="btn btn-primary btn-sm mt-2 disabled:opacity-60">
                      {t("al.a.apply")}
                    </button>
                  )}
                </div>
              ) : (
                <p className="text-xs text-muted">{t("al.a.thanks")}</p>
              )}
            </div>
          )}
        </section>
      </div>

      {/* footer: the trip at that moment */}
      {a.trip_id && (
        <div className="flex items-center justify-between gap-3 border-t border-line px-5 py-3">
          <span dir="ltr" className="tnum text-xs text-muted">{a.trip_code ?? ""}</span>
          <Link href={tripHref(a.trip_id, a.id)} className="btn btn-line btn-sm inline-flex items-center gap-1.5">
            {t("al.d.openTrip")}
            <span aria-hidden>{lang === "ar" ? "←" : "→"}</span>
          </Link>
        </div>
      )}
    </div>
  );
}

function WhoWasNotified({
  d,
  severity,
  t,
  lang,
  canSettings,
}: {
  d: import("@/lib/push").EventDelivery | null;
  severity: string;
  t: (k: string) => string;
  lang: string;
  canSettings: boolean;
}) {
  const rows = d?.rows ?? [];
  const when = (iso: string) => fmtDateTime(iso, lang, { alwaysDate: true });
  let empty: string | null = null;
  if (!rows.length) empty = severity === "green" ? t("nt.who.green") : severity === "yellow" ? t("nt.who.yellow") : d?.planned_at ? t("nt.who.none") : t("nt.who.old");
  return (
    <div className="space-y-2 text-sm">
      {d?.acked_at && (
        <p className="text-accent">
          {localizeDigits(fill(t("nt.who.acked"), { name: d.acked_by_name ?? "—", t: when(d.acked_at) }), lang)}
          {d.acked_via && t(`nt.who.via.${d.acked_via}`) !== `nt.who.via.${d.acked_via}` && <span className="text-muted"> {t(`nt.who.via.${d.acked_via}`)}</span>}
        </p>
      )}
      {d?.escalated_at && <p className="text-warn">{localizeDigits(fill(t("nt.who.escalated"), { t: when(d.escalated_at) }), lang)}</p>}
      {empty ? <p className="text-muted">{empty}</p> : <DeliveryList rows={rows} showKind />}
      {canSettings && (
        <Link href="/manager/notifications" className="inline-block text-xs text-muted underline-offset-2 hover:text-fg hover:underline">
          {t("nt.who.settings")}
        </Link>
      )}
    </div>
  );
}

function SectionTitle({ children, inline = false }: { children: React.ReactNode; inline?: boolean }) {
  return <h3 className={"text-[12px] font-semibold uppercase tracking-wider text-muted " + (inline ? "" : "mb-2")}>{children}</h3>;
}

function Fig({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "bad" | "warn" | "live" }) {
  const c = tone === "bad" ? "text-bad" : tone === "warn" ? "text-warn" : tone === "live" ? "text-info" : "text-fg";
  return (
    <div className="min-w-0">
      <div className="text-[12px] font-medium text-muted">{label}</div>
      <div className={"mt-0.5 truncate text-lg font-semibold tabular-nums " + c}>{value}</div>
      {sub ? <div className="truncate text-xs text-muted">{sub}</div> : null}
    </div>
  );
}

function Fact({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <dt className="text-[12px] text-muted">{k}</dt>
      <dd className="mt-0.5 font-medium tabular-nums text-fg">{v}</dd>
    </div>
  );
}

function Row({ k, v, sub }: { k: string; v: React.ReactNode; sub?: string }) {
  return (
    <div className="flex gap-3">
      <dt className="w-32 shrink-0 text-muted">{k}</dt>
      <dd className="min-w-0 text-fg">
        {v}
        {sub ? <div className="text-xs text-muted">{sub}</div> : null}
      </dd>
    </div>
  );
}

function Legend({ color, label, dashed, dotted, round }: { color: string; label: string; dashed?: boolean; dotted?: boolean; round?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      {round ? (
        <span className="h-2.5 w-2.5 rounded-full border border-white/70" style={{ background: color }} />
      ) : (
        <span className="h-0 w-4 border-t-[3px]" style={{ borderColor: color, borderStyle: dashed ? "dashed" : dotted ? "dotted" : "solid" }} />
      )}
      {label}
    </span>
  );
}

function NoticePreview({ a, lang, route }: { a: Alert; lang: string; route: string | null }) {
  const n = a.type === "running_late" ? (a.peak_value != null ? Math.round(a.peak_value) : null) : a.duration_s ? Math.round(a.duration_s / 60) : null;
  const text =
    lang === "ar"
      ? `حافلتك${route ? ` على المسار ${route}` : ""} متأخرة${n ? ` نحو ${localizeDigits(String(n), "ar")} دقيقة` : ""}. نعتذر عن الانتظار، ويمكنك متابعتها مباشرة في التطبيق.`
      : `Your bus${route ? ` on route ${route}` : ""} is running${n ? ` about ${n} min` : ""} late. Sorry for the wait — you can follow it live in the app.`;
  return <p className="mt-2 rounded-md border border-line-strong bg-canvas px-3 py-2 text-fg">{text}</p>;
}

function stopName(name: string | null, order: number | null, lang: string): string {
  const o = order != null ? localizeDigits(String(order), lang) : "";
  return [o ? `${o}.` : "", name ?? ""].join(" ").trim() || "—";
}

function ridersText(r: NonNullable<NonNullable<AlertContext["trip"]>["riders"]>, lang: string): string {
  const ar = lang === "ar";
  if (r.module === "school") {
    const b = r.boarded_by_then ?? 0;
    const of = localizeDigits(String(r.on_route), lang);
    if (!b) return ar ? `لم يصعد أي طالب بعد، من ${of} على المسار` : `No student on board yet, of ${r.on_route} on the route`;
    if (ar) return `${countAr(b, "طالب واحد", "طالبان", "طلاب", "طالبًا")} في الحافلة، من ${of} على المسار`;
    return `${b} ${b === 1 ? "student" : "students"} on board, of ${r.on_route} on the route`;
  }
  const n = r.on_route;
  return ar ? `${countAr(n, "راكب واحد", "راكبان", "ركاب", "راكبًا")} على هذا المسار` : `${n} ${n === 1 ? "rider" : "riders"} on this route`;
}

function historyText(h: NonNullable<AlertContext["driver_history"]>, typeLabel: string, lang: string, isSchool: boolean): string {
  if (lang === "ar") {
    const w = h.serious ? "تحذير" : "تنبيه";
    const who = isSchool ? "لهذا المشرف" : "لهذا السائق";
    if (h.this_in_week <= 1) return `أول ${w} من نوع «${typeLabel}» ${who} هذا الأسبوع.`;
    return `ال${w} ${h.ordinal_ar} من نوع «${typeLabel}» ${who} هذا الأسبوع.`;
  }
  const w = h.serious ? "warning" : "alert";
  const who = isSchool ? "this supervisor" : "this driver";
  if (h.this_in_week <= 1) return `First ${typeLabel.toLowerCase()} ${w} for ${who} this week.`;
  return `The ${h.ordinal_en} ${typeLabel.toLowerCase()} ${w} for ${who} this week.`;
}

function history30Text(h: NonNullable<AlertContext["driver_history"]>, lang: string): string {
  if (lang === "ar") return `خلال آخر ٣٠ يومًا: ${localizeDigits(String(h.red_30d), "ar")} عاجل، و${localizeDigits(String(h.yellow_30d), "ar")} يحتاج انتباهًا.`;
  return `Last 30 days: ${h.red_30d} urgent, ${h.yellow_30d} needing attention.`;
}

function placeText(s: NonNullable<AlertContext["hotspot"]>, lang: string, t: (k: string) => string): string {
  const m = localizeDigits(String(Math.round(s.radius_m)), lang);
  const d = localizeDigits(String(s.window_days), lang);
  if (!s.others) return fill(t("al.d.firstHere"), { m, d });
  if (lang === "ar")
    return `${alertsWord(s.count, lang)} في نطاق ${m} م خلال آخر ${d} يومًا، من ${driversWord(s.drivers, lang)}${s.red ? `، منها ${localizeDigits(String(s.red), "ar")} عاجل` : ""}.`;
  return `${alertsWord(s.count, lang)} within ${m} m in the last ${d} days, by ${driversWord(s.drivers, lang)}${s.red ? `, ${s.red} urgent` : ""}.`;
}

export function tuningText(s: TuningSuggestion, lang: string, t: (k: string) => string): string {
  return fill(t("al.s.tuningLine"), {
    type: lang === "ar" ? s.label_ar : s.label,
    sev: t(`sev.${s.severity}`),
    n: lang === "ar" ? countAr(s.marked, "مرة واحدة", "مرتين", "مرات", "مرة") : String(s.marked),
    q: fmtNum(s.would_be_quieter, lang, 0),
    m: fmtNum(s.alerts_at_level, lang, 0),
    d: fmtNum(s.last_days, lang, 0),
  });
}
