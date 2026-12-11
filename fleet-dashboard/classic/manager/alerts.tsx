"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  listEvents,
  markEventRead,
  markAllEventsRead,
  listAlertRules,
  createAlertRule,
  updateAlertRule,
  deleteAlertRule,
  listVehicles,
  listDrivers,
  type AlertEvent,
  type Severity,
  type AlertRule,
  type ManagerVehicle,
  type ManagerDriver,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { alertLabel, ALL_ALERT_TYPES } from "@/lib/alertText";
import { fmtDateTime, localizeDigits } from "@/lib/time";
import { isNotificationSoundMuted, setNotificationSoundMuted, playNotificationSound } from "@/lib/notificationSound";
import Icon from "@/classic/components/Icon";
import { TYPE_STYLE, DEFAULT_STYLE } from "@/classic/components/EventList";
import { useToast } from "@/lib/toast";
import Button from "@/classic/components/Button";
import Input from "@/classic/components/Input";
import Modal from "@/classic/components/Modal";
import { TripLink } from "@/classic/components/trips/ui";
import { TRIPS_ON } from "@/lib/managerNav";
import { ALERTS_V2, type AlertQuery } from "@/lib/alerts";
import AlertsFeed from "@/classic/components/alerts/AlertsFeed";
import AlertsSummary from "@/classic/components/alerts/AlertsSummary";

// Types an alert RULE can be created for (limits per bus / driver).
const ALERT_TYPES = ["speeding", "off_route", "short_stop", "offline"];
// Every type that can appear in the alerts LIST (the filter offers all of them).
const EVENT_TYPES = ALL_ALERT_TYPES;

/** Severity colour of an event: row edge + dot + label (green / yellow / red). */
const SEV_STYLE: Record<Severity, { edge: string; dot: string; text: string }> = {
  red: { edge: "border-s-red-500", dot: "bg-red-500", text: "text-red-300" },
  yellow: { edge: "border-s-amber-400", dot: "bg-amber-400", text: "text-amber-300" },
  green: { edge: "border-s-emerald-500/70", dot: "bg-emerald-500", text: "text-emerald-300" },
};

/** "Ended by …" for a trip_ended event, from the reason the backend stored. */
function endedByKey(a: AlertEvent): string | null {
  if (a.type !== "trip_ended") return null;
  const r = (a.metrics as { reason?: string } | null | undefined)?.reason;
  if (!r) return null;
  if (r === "normal") return "alerts.endedBy.driver";
  if (r === "auto_completed") return "alerts.endedBy.auto";
  if (r === "cancelled" || r === "driver_deactivated") return "alerts.endedBy.manager";
  return "alerts.endedBy.system";
}
const THRESHOLD_LABEL: Record<string, string> = {
  speeding: "km/h",
  off_route: "meters",
  offline: "minutes",
  short_stop: "",
};

export default function ManagerAlertsPage() {
  // useSearchParams needs a Suspense boundary for Next's static build.
  return ALERTS_V2 ? (
    <Suspense fallback={null}>
      <AlertsV2 />
    </Suspense>
  ) : (
    <AlertsV1 />
  );
}

/** Task 5: the alerts list with everything around it, the summary, the rules. */
function AlertsV2() {
  const { t } = useT();
  const router = useRouter();
  const sp = useSearchParams();
  const tab = (sp.get("tab") as "alerts" | "summary" | "rules" | null) ?? "alerts";
  const [feedKey, setFeedKey] = useState(0);

  function go(next: "alerts" | "summary" | "rules", params?: Record<string, string>) {
    const p = new URLSearchParams(params ?? {});
    if (next !== "alerts") p.set("tab", next);
    const s = p.toString();
    router.replace(`/manager/alerts${s ? `?${s}` : ""}`, { scroll: false });
    if (next === "alerts") setFeedKey((k) => k + 1);
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold text-white">{t("nav.alerts")}</h1>
        <p className="text-sm text-slate-400">{t("al.subtitle")}</p>
      </div>
      <div className="flex gap-1 border-b border-ink-800">
        {(["alerts", "summary", "rules"] as const).map((key) => (
          <button
            key={key}
            onClick={() => go(key)}
            className={"rounded-t-lg px-4 py-2 text-sm font-medium transition-colors " + (tab === key ? "border-b-2 border-brand text-white" : "text-slate-400 hover:text-white")}
          >
            {key === "alerts" ? t("al.tab.list") : key === "summary" ? t("al.tab.summary") : t("alerts.tabRules")}
          </button>
        ))}
      </div>
      {tab === "alerts" && <AlertsFeed key={feedKey} />}
      {tab === "summary" && (
        <AlertsSummary
          onShow={(q: AlertQuery) => go("alerts", Object.fromEntries(Object.entries(q).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])))}
          onOpen={(id) => go("alerts", { alert: id, severity: "red,yellow" })}
        />
      )}
      {tab === "rules" && <RulesManager />}
    </div>
  );
}

function AlertsV1() {
  const { t, lang } = useT();
  const [tab, setTab] = useState<"alerts" | "rules">("alerts");

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold text-white">{t("nav.alerts")}</h1>
        <p className="text-sm text-slate-400">{t("alerts.subtitle")}</p>
      </div>

      {/* Tabs */}
      <div className="flex gap-1 border-b border-ink-800">
        {(["alerts", "rules"] as const).map((key) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={
              "rounded-t-lg px-4 py-2 text-sm font-medium transition-colors " +
              (tab === key
                ? "border-b-2 border-brand text-white"
                : "text-slate-400 hover:text-white")
            }
          >
            {key === "alerts" ? t("alerts.tabAlerts") : t("alerts.tabRules")}
          </button>
        ))}
      </div>

      {tab === "alerts" ? <Feed /> : <RulesManager />}
    </div>
  );
}

function Feed() {
  const { t, lang } = useT();
  const toast = useToast();
  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [muted, setMuted] = useState(false);
  useEffect(() => setMuted(isNotificationSoundMuted()), []);
  function toggleSound() {
    const next = !muted;
    setMuted(next);
    setNotificationSoundMuted(next);
    if (!next) playNotificationSound();
  }
  const [fType, setFType] = useState("");
  const [fRead, setFRead] = useState("");
  const [fDate, setFDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setAlerts(
        await listEvents({
          type: fType || undefined,
          is_read: fRead === "" ? undefined : fRead === "read",
          date: fDate || undefined,
        }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, [fType, fRead, fDate]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleMarkRead(id: string) {
    try {
      await markEventRead(id, true);
      setAlerts((a) => a.map((x) => (x.id === id ? { ...x, is_read: true } : x)));
      // Tell the layout to refresh the unread sidebar badge.
      window.dispatchEvent(new Event("fleet:alerts-changed"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  async function handleMarkAll() {
    try {
      await markAllEventsRead();
      setAlerts((a) => a.map((x) => ({ ...x, is_read: true })));
      window.dispatchEvent(new Event("fleet:alerts-changed"));
      toast.success(t("toast.saved"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  const hasUnread = alerts.some((a) => !a.is_read);

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <select value={fType} onChange={(e) => setFType(e.target.value)} className="rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 text-sm text-slate-100">
          <option value="">{t("alerts.allTypes")}</option>
          {EVENT_TYPES.map((ty) => <option key={ty} value={ty}>{alertLabel(t, lang, ty)}</option>)}
        </select>
        <select value={fRead} onChange={(e) => setFRead(e.target.value)} className="rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 text-sm text-slate-100">
          <option value="">{t("alerts.readAndUnread")}</option>
          <option value="unread">{t("alerts.unread")}</option>
          <option value="read">{t("alerts.read")}</option>
        </select>
        <input type="date" value={fDate} onChange={(e) => setFDate(e.target.value)} title={t("alerts.timeNote")} className="rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 text-sm text-slate-100" />
        <button
          onClick={toggleSound}
          title={muted ? t("ev.soundOff") : t("ev.soundOn")}
          aria-label={muted ? t("ev.soundOff") : t("ev.soundOn")}
          className={"ms-auto rounded-lg border border-ink-700 p-1.5 transition-colors hover:border-brand " + (muted ? "text-slate-500" : "text-brand-sage")}
        >
          {muted ? (
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><line x1="23" y1="9" x2="17" y2="15" /><line x1="17" y1="9" x2="23" y2="15" /></svg>
          ) : (
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><path d="M15.54 8.46a5 5 0 0 1 0 7.07" /><path d="M19.07 4.93a10 10 0 0 1 0 14.14" /></svg>
          )}
        </button>
        <button
          onClick={handleMarkAll}
          disabled={!hasUnread}
          className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 transition-colors hover:border-brand hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("alerts.markAllRead")}
        </button>
      </div>

      {error && <div className="mb-3 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}

      <div className="table-scroll rounded-xl border border-ink-800">
        <table className="w-full min-w-[760px] text-left text-sm">
          <thead className="bg-ink-900/70 text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th className="px-4 py-3">{t("common.type")}</th>
              <th className="px-4 py-3">{t("common.detail")}</th>
              <th className="px-4 py-3">{t("common.driver")}</th>
              <th className="px-4 py-3">{t("common.vehicle")}</th>
              {TRIPS_ON && <th className="px-4 py-3">{t("tr.code")}</th>}
              <th className="px-4 py-3" title={t("alerts.timeNote")}>{t("alerts.when")}</th>
              <th className="px-4 py-3 text-right">{t("alerts.read")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-800">
            {loading && <tr><td colSpan={TRIPS_ON ? 7 : 6} className="px-4 py-6 text-center text-slate-500">{t("common.loading")}</td></tr>}
            {!loading && alerts.length === 0 && <tr><td colSpan={TRIPS_ON ? 7 : 6} className="px-4 py-6 text-center text-slate-500">{t("alerts.noAlerts")}</td></tr>}
            {alerts.map((a) => {
              const st = TYPE_STYLE[a.type] ?? DEFAULT_STYLE;
              const sev = SEV_STYLE[a.severity] ?? SEV_STYLE.green;
              const ended = endedByKey(a);
              const text = (lang === "ar" ? a.message_ar : a.message_en) || a.message_en || "";
              return (
              <tr key={a.id} className={a.is_read ? "" : a.severity === "red" ? "bg-red-500/5" : "bg-amber-500/5"}>
                <td className={"border-s-4 px-4 py-3 " + sev.edge}>
                  <span className={"inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs " + st.cls}>
                    <Icon name={st.icon} />{alertLabel(t, lang, a.type, { type_label: a.type_label, type_label_ar: a.type_label_ar })}
                  </span>
                  <div className={"mt-1 flex items-center gap-1.5 text-[11px] " + sev.text}>
                    <span className={"h-2 w-2 shrink-0 rounded-full " + sev.dot} />
                    {t("sev." + a.severity)}
                    {a.kind === "episode" &&
                      (a.status === "ongoing" ? (
                        <span className="ms-1 inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-1.5 py-px text-sky-300">
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-400" />
                          {t("ev.ongoing")}
                        </span>
                      ) : (
                        <span className="ms-1 text-slate-500">· {t("ev.ended")}</span>
                      ))}
                  </div>
                  {ended && <div className="mt-1 text-[11px] text-slate-500">{t(ended)}</div>}
                </td>
                <td className="px-4 py-3 text-slate-300">
                  {localizeDigits(text, lang)}
                  {!!a.escalation_count && <span className="ms-1 whitespace-nowrap text-[11px] text-slate-500">· {t("ev.raised")}</span>}
                  {/* Task 4: speeding that also went above the fleet maximum is always flagged */}
                  {a.type === "speeding" && !["org", "default", "rule"].includes(a.limit_source ?? "") &&
                    (a.metrics as { over_fleet_max?: boolean } | null | undefined)?.over_fleet_max && (
                    <span className="ms-1.5 inline-flex whitespace-nowrap rounded-full border border-red-500/50 bg-red-500/10 px-1.5 py-px text-[10px] font-medium text-red-300">
                      {t("speed.fleetBadge")}
                    </span>
                  )}
                </td>
                <td className="px-4 py-3 text-slate-400">{a.driver_name ?? "—"}</td>
                <td className="px-4 py-3 text-slate-400">{a.vehicle_bus_number ? localizeDigits(a.vehicle_bus_number, lang) : "—"}</td>
                {TRIPS_ON && (
                  <td className="whitespace-nowrap px-4 py-3">
                    {a.trip_id && a.trip_code ? <TripLink id={a.trip_id} code={a.trip_code} event={a.id} /> : <span className="text-slate-600">—</span>}
                  </td>
                )}
                <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-500">{a.started_at ? fmtDateTime(a.started_at, lang, { alwaysDate: true }) : "—"}</td>
                <td className="px-4 py-3 text-right">
                  {a.is_read ? (
                    <span className="text-xs text-slate-500">{t("alerts.read")}</span>
                  ) : (
                    <button onClick={() => handleMarkRead(a.id)} className="rounded-md border border-ink-700 px-2.5 py-1 text-xs text-slate-300 hover:border-brand hover:text-white">{t("alerts.markRead")}</button>
                  )}
                </td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function RulesManager() {
  const { t, lang } = useT();
  const toast = useToast();
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [open, setOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [type, setType] = useState("speeding");
  const [threshold, setThreshold] = useState("");
  const [targetKind, setTargetKind] = useState<"all" | "vehicles" | "drivers">("all");
  const [targetIds, setTargetIds] = useState<string[]>([]);
  const [vehicles, setVehicles] = useState<ManagerVehicle[]>([]);
  const [drivers, setDrivers] = useState<ManagerDriver[]>([]);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setError(null);
    try {
      setRules(await listAlertRules());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  async function loadTargets() {
    try {
      const [v, d] = await Promise.all([listVehicles(), listDrivers()]);
      setVehicles(v); setDrivers(d);
    } catch { /* targets stay empty */ }
  }

  async function openCreate() {
    setEditingId(null);
    setName(""); setType("speeding"); setThreshold(""); setTargetKind("all"); setTargetIds([]); setCreateError(null);
    setOpen(true);
    await loadTargets();
  }

  async function openEdit(r: AlertRule) {
    setEditingId(r.id);
    setName(r.name);
    setType(r.type);
    setThreshold(r.threshold != null ? String(r.threshold) : "");
    setTargetKind(r.target_kind);
    setTargetIds(r.target_ids ?? []);
    setCreateError(null);
    setOpen(true);
    await loadTargets();
  }

  function toggleId(id: string) {
    setTargetIds((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true); setCreateError(null);
    try {
      const fields = {
        name: name.trim(), type,
        threshold: type === "short_stop" ? null : threshold ? Number(threshold) : null,
        target_kind: targetKind,
        target_ids: targetKind === "all" ? null : targetIds,
      };
      if (editingId) {
        await updateAlertRule(editingId, fields);
      } else {
        await createAlertRule({ ...fields, notify_panel: true, notify_email: false, notify_push: false, is_active: true });
      }
      setOpen(false);
      toast.success(editingId ? t("toast.saved") : t("toast.created"));
      await reload();
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  async function toggleRule(r: AlertRule) {
    try { await updateAlertRule(r.id, { is_active: !r.is_active }); await reload(); toast.success(t("toast.saved")); }
    catch (e) { toast.error(e instanceof Error ? e.message : t("common.failed")); }
  }
  async function removeRule(r: AlertRule) {
    if (!window.confirm(`${t("common.delete")} "${r.name}"?`)) return;
    try { await deleteAlertRule(r.id); await reload(); toast.success(t("toast.deleted")); }
    catch (e) { toast.error(e instanceof Error ? e.message : t("common.failed")); }
  }

  return (
    <section>
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-lg font-semibold text-white">{t("alerts.rulesTitle")}</h2>
        <button onClick={openCreate} className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-brand-sage">+ {t("alerts.newRule")}</button>
      </div>

      {error && <div className="mb-3 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}

      <div className="table-scroll rounded-xl border border-ink-800">
        <table className="w-full min-w-[760px] text-left text-sm">
          <thead className="bg-ink-900/70 text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th className="px-4 py-3">{t("common.name")}</th>
              <th className="px-4 py-3">{t("common.type")}</th>
              <th className="px-4 py-3">{t("alerts.threshold")}</th>
              <th className="px-4 py-3">{t("alerts.target")}</th>
              <th className="px-4 py-3">{t("common.active")}</th>
              <th className="px-4 py-3 text-right">{t("common.actions")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-800">
            {rules.length === 0 && <tr><td colSpan={TRIPS_ON ? 7 : 6} className="px-4 py-6 text-center text-slate-500">{t("alerts.noRules")}</td></tr>}
            {rules.map((r) => (
              <tr key={r.id} className="hover:bg-ink-900/40">
                <td className="px-4 py-3 text-white">{r.name}</td>
                <td className="px-4 py-3 text-slate-300">{alertLabel(t, lang, r.type)}</td>
                <td className="px-4 py-3 text-slate-300">{r.threshold != null ? localizeDigits(String(r.threshold), lang) : "—"}</td>
                <td className="px-4 py-3 text-slate-400">{r.target_kind === "vehicles" ? t("alerts.targetVehicles") : r.target_kind === "drivers" ? t("alerts.targetDrivers") : t("alerts.targetAll")}{r.target_ids && r.target_ids.length ? ` (${r.target_ids.length})` : ""}</td>
                <td className="px-4 py-3">
                  <button onClick={() => toggleRule(r)} className={`rounded-full px-2.5 py-0.5 text-xs ${r.is_active ? "bg-brand/15 text-brand-sage" : "bg-ink-800 text-slate-400"}`}>
                    {r.is_active ? t("common.active") : t("alerts.ruleOff")}
                  </button>
                </td>
                <td className="px-4 py-3">
                  <div className="flex items-center justify-end gap-1.5">
                    <button onClick={() => openEdit(r)} title={t("alerts.editRule")} aria-label={t("alerts.editRule")} className="rounded-md border border-ink-700 p-1.5 text-slate-300 hover:border-brand hover:text-white">
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" /><path d="M18.5 2.5a2.12 2.12 0 0 1 3 3L12 15l-4 1 1-4Z" /></svg>
                    </button>
                    <button onClick={() => removeRule(r)} title={t("common.delete")} aria-label={t("common.delete")} className="rounded-md border border-red-500/40 p-1.5 text-red-300 hover:bg-red-500/10">
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="3 6 5 6 21 6" /><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg>
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <Modal open={open} onClose={() => setOpen(false)} title={editingId ? t("alerts.editRule") : t("alerts.newRule")}>
        <form onSubmit={handleSubmit} className="space-y-3">
          <Input label={`${t("common.name")} *`} value={name} onChange={(e) => setName(e.target.value)} required />
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-slate-300">{t("common.type")}</span>
              <select value={type} onChange={(e) => setType(e.target.value)} className="w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2.5 text-slate-100 focus:border-brand focus:outline-none">
                {ALERT_TYPES.map((ty) => <option key={ty} value={ty}>{alertLabel(t, lang, ty)}</option>)}
              </select>
            </label>
            {type !== "short_stop" && (
              <Input label={`${t("alerts.threshold")} (${t(`editlogs.unit.${THRESHOLD_LABEL[type]}`) === `editlogs.unit.${THRESHOLD_LABEL[type]}` ? THRESHOLD_LABEL[type] : t(`editlogs.unit.${THRESHOLD_LABEL[type]}`)})`} type="number" min={0} step="any" value={threshold} onChange={(e) => setThreshold(e.target.value)} required />
            )}
          </div>
          {type === "short_stop" && <p className="text-xs text-slate-500">{t("alerts.shortStopNote")}</p>}

          <label className="block">
            <span className="mb-1.5 block text-sm font-medium text-slate-300">{t("alerts.appliesTo")}</span>
            <select value={targetKind} onChange={(e) => { setTargetKind(e.target.value as typeof targetKind); setTargetIds([]); }} className="w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2.5 text-slate-100 focus:border-brand focus:outline-none">
              <option value="all">{t("alerts.targetAll")}</option>
              <option value="vehicles">{t("alerts.targetVehicles")}</option>
              <option value="drivers">{t("alerts.targetDrivers")}</option>
            </select>
          </label>

          {targetKind !== "all" && (
            <div className="max-h-36 overflow-auto rounded-lg border border-ink-800 p-2">
              {(targetKind === "vehicles" ? vehicles.map((v) => ({ id: v.id, label: v.bus_number })) : drivers.map((d) => ({ id: d.id, label: d.name }))).map((o) => (
                <label key={o.id} className="flex items-center gap-2 py-1 text-sm text-slate-300">
                  <input type="checkbox" checked={targetIds.includes(o.id)} onChange={() => toggleId(o.id)} className="h-4 w-4 accent-[#3AA76D]" />
                  {o.label}
                </label>
              ))}
            </div>
          )}

          <div>
            <span className="mb-1.5 block text-sm font-medium text-slate-300">{t("alerts.notifyVia")}</span>
            <div className="flex flex-wrap gap-4 text-sm">
              <label className="flex items-center gap-2 text-slate-300"><input type="checkbox" checked readOnly className="h-4 w-4 accent-[#3AA76D]" /> {t("alerts.panel")}</label>
              <label className="flex items-center gap-2 text-slate-500"><input type="checkbox" disabled className="h-4 w-4" /> {t("common.email")} <span className="text-xs">({t("alerts.comingSoon")})</span></label>
              <label className="flex items-center gap-2 text-slate-500"><input type="checkbox" disabled className="h-4 w-4" /> Push <span className="text-xs">({t("alerts.comingSoon")})</span></label>
            </div>
          </div>

          {createError && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-300">{createError}</div>}
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={() => setOpen(false)} className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">{t("common.cancel")}</button>
            <Button type="submit" loading={creating} className="w-auto px-6">{editingId ? t("common.save") : t("common.create")}</Button>
          </div>
        </form>
      </Modal>
    </section>
  );
}
