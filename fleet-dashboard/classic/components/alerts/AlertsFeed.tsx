"use client";

// The alerts list (Task 5). Glanceable rows (what, how serious, who, where,
// when, still going on), what is happening right now at the top with live
// durations, quick views and saved views, filters, sorts, grouping by trip or
// driver, bulk actions, export with the filters in force, and live updates
// without a reload. Opening a row shows the alert in place (AlertDetail).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { useIsSchool } from "@/lib/module";
import { alertLabel, ALL_ALERT_TYPES } from "@/lib/alertText";
import { fmtTime, localizeDigits } from "@/lib/time";
import { cachedManagerProfile, canAccess, listDrivers, listVehicles, listRoutes, type Severity } from "@/lib/manager";
import { listAlerts, getAlert, bulkAlerts, exportAlerts, type Alert, type AlertQuery } from "@/lib/alerts";
import { TripLink, dot, fmtDur, SeverityCounts } from "@/classic/components/trips/ui";
import { isNotificationSoundMuted, setNotificationSoundMuted, playNotificationSound } from "@/lib/notificationSound";
import AlertDetail from "./AlertDetail";
import { fill, useNow, ago, lastedS, worstText, SEV_HEX, SevChip, LivePill, schoolT } from "./util";

type Group = "none" | "trip" | "driver";
type View = { id: string; name?: string; q: AlertQuery; group?: Group; builtIn?: boolean };

const POLL_MS = 10_000;
const PAGE = 100;
const VIEWS_KEY = "fleet_alert_views";
const RANK: Record<Severity, number> = { red: 0, yellow: 1, green: 2 };

const cairoDay = (d: Date | string) => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo" }).format(new Date(d));

function builtInViews(): View[] {
  const today = cairoDay(new Date());
  return [
    { id: "attention", builtIn: true, q: { severity: "red,yellow", resolution: "open" } },
    { id: "todayRed", builtIn: true, q: { severity: "red", resolution: "open", date_from: today, date_to: today } },
    { id: "now", builtIn: true, q: { status: "ongoing" } },
    { id: "handled", builtIn: true, q: { resolution: "handled" } },
    { id: "dismissed", builtIn: true, q: { resolution: "dismissed" } },
    { id: "all", builtIn: true, q: {} },
  ];
}

const FILTER_KEYS: (keyof AlertQuery)[] = ["severity", "type", "status", "resolution", "driver_id", "vehicle_id", "route_id", "date_from", "date_to", "q", "sort"];

function sameQuery(a: AlertQuery, b: AlertQuery): boolean {
  return FILTER_KEYS.filter((k) => k !== "sort").every((k) => (a[k] ?? "") === (b[k] ?? ""));
}

/** The list filters, applied to one row (live updates arrive unfiltered). */
function matches(a: Alert, q: AlertQuery): boolean {
  if (q.severity && !q.severity.split(",").includes(a.severity)) return false;
  if (q.type && !q.type.split(",").includes(a.type)) return false;
  if (q.status && a.status !== q.status) return false;
  const r = a.resolution ?? null;
  if (q.resolution === "open" && r) return false;
  if (q.resolution === "closed" && !r) return false;
  if (q.resolution === "dismissed" && r !== "false_alarm" && r !== "test") return false;
  if (q.resolution && !["open", "closed", "dismissed"].includes(q.resolution) && r !== q.resolution) return false;
  if (q.driver_id && a.driver_id !== q.driver_id) return false;
  if (q.vehicle_id && a.vehicle_id !== q.vehicle_id) return false;
  if (q.route_id && a.route_id !== q.route_id) return false;
  const day = a.started_at ? cairoDay(a.started_at) : "";
  if (q.date_from && day < q.date_from) return false;
  if (q.date_to && day > q.date_to) return false;
  if (q.q) {
    const n = /(\d{3,})/.exec(q.q)?.[1];
    if (n && String(a.trip_no ?? "") !== n) return false;
  }
  return true;
}

function sortRows(rows: Alert[], sort: AlertQuery["sort"]): Alert[] {
  const ts = (a: Alert) => (a.started_at ? new Date(a.started_at).getTime() : 0);
  const out = [...rows];
  if (sort === "oldest") out.sort((a, b) => ts(a) - ts(b));
  else if (sort === "severity") out.sort((a, b) => RANK[a.severity] - RANK[b.severity] || ts(b) - ts(a));
  else if (sort === "longest") out.sort((a, b) => (lastedS(b) ?? 0) - (lastedS(a) ?? 0));
  else out.sort((a, b) => ts(b) - ts(a));
  return out;
}

export default function AlertsFeed() {
  const { t: t0, lang } = useT();
  const toast = useToast();
  const isSchool = useIsSchool();
  const t = useMemo(() => schoolT(t0, isSchool), [t0, isSchool]);
  const router = useRouter();
  const sp = useSearchParams();
  const now = useNow(1000);
  const profile = cachedManagerProfile();
  const canAct = !!profile && canAccess(profile, "manage_trips");
  const canSettings = !!profile && canAccess(profile, "manage_settings");

  const views = useMemo(builtInViews, []);
  const [saved, setSaved] = useState<View[]>([]);
  useEffect(() => {
    try {
      setSaved(JSON.parse(localStorage.getItem(VIEWS_KEY) || "[]"));
    } catch {
      setSaved([]);
    }
  }, []);

  // filters: from the URL first (shareable), else the "Needs action" view
  const initial = useMemo<AlertQuery>(() => {
    const fromUrl: AlertQuery = {};
    for (const k of FILTER_KEYS) {
      const v = sp.get(k);
      if (v) (fromUrl as Record<string, string>)[k] = v;
    }
    if (Object.keys(fromUrl).length) return fromUrl;
    const v = views.find((x) => x.id === (sp.get("view") || "attention"));
    return v ? { ...v.q } : { ...views[0].q };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [q, setQ] = useState<AlertQuery>(initial);
  const [group, setGroup] = useState<Group>((sp.get("group") as Group) || "none");
  const [rows, setRows] = useState<Alert[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [ongoing, setOngoing] = useState<Alert[]>([]);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [openId, setOpenId] = useState<string | null>(sp.get("alert"));
  const [opened, setOpened] = useState<Alert | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [muted, setMuted] = useState(false);
  const [lists, setLists] = useState<{ drivers: { id: string; name: string }[]; vehicles: { id: string; name: string }[]; routes: { id: string; name: string }[] }>({ drivers: [], vehicles: [], routes: [] });
  const lastSync = useRef<string>(new Date().toISOString());
  const qRef = useRef(q);
  qRef.current = q;

  useEffect(() => setMuted(isNotificationSoundMuted()), []);
  useEffect(() => {
    Promise.all([listDrivers().catch(() => []), listVehicles().catch(() => []), listRoutes().catch(() => [])]).then(([d, v, r]) =>
      setLists({
        drivers: d.map((x) => ({ id: x.id, name: x.name })).sort((a, b) => a.name.localeCompare(b.name)),
        vehicles: v.map((x) => ({ id: x.id, name: x.bus_number })).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })),
        routes: r.map((x) => ({ id: x.id, name: x.name })).sort((a, b) => a.name.localeCompare(b.name)),
      }),
    );
  }, []);
  useEffect(() => {
    if (q.driver_id || q.vehicle_id || q.route_id || q.date_from || q.date_to) setMoreOpen(true);
  }, [q.driver_id, q.vehicle_id, q.route_id, q.date_from, q.date_to]);

  // keep the URL in step (shareable, survives a reload)
  useEffect(() => {
    const p = new URLSearchParams();
    for (const k of FILTER_KEYS) if (q[k]) p.set(k, String(q[k]));
    if (group !== "none") p.set("group", group);
    if (openId) p.set("alert", openId);
    const tab = sp.get("tab");
    if (tab) p.set("tab", tab);
    const s = p.toString();
    router.replace(`/manager/alerts${s ? `?${s}` : ""}`, { scroll: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, group, openId]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setSelected(new Set());
    const started = new Date().toISOString();
    try {
      const r = await listAlerts(q, { limit: PAGE });
      setRows(r.events);
      setHasMore(r.has_more);
      lastSync.current = started;
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, [q, t]);
  useEffect(() => {
    load();
  }, [load]);

  async function loadMore() {
    try {
      const r = await listAlerts(q, { limit: PAGE, offset: rows.length });
      setRows((x) => [...x, ...r.events.filter((e) => !x.some((y) => y.id === e.id))]);
      setHasMore(r.has_more);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }

  const loadOngoing = useCallback(async () => {
    try {
      const r = await listAlerts({ status: "ongoing", severity: "red,yellow", sort: "severity" }, { limit: 30 });
      setOngoing(r.events);
    } catch {
      /* keep the last */
    }
  }, []);

  // live: everything that changed since the last look, merged in place
  const poll = useCallback(async () => {
    const since = new Date(new Date(lastSync.current).getTime() - 15_000).toISOString();
    const started = new Date().toISOString();
    try {
      const r = await listAlerts({}, { limit: 300, updated_since: since });
      lastSync.current = started;
      if (!r.events.length) return;
      const cur = qRef.current;
      const changed = new Map(r.events.map((e) => [e.id, e]));
      const newIds: string[] = [];
      setRows((list) => {
        const known = new Set(list.map((x) => x.id));
        const kept = list
          .map((x) => changed.get(x.id) ?? x)
          .filter((x) => !changed.has(x.id) || matches(x, cur));
        const added = r.events.filter((e) => !known.has(e.id) && matches(e, cur));
        added.forEach((e) => newIds.push(e.id));
        return added.length || kept.length !== list.length || r.events.some((e) => known.has(e.id)) ? [...added, ...kept] : list;
      });
      setOpened((o) => (o && changed.has(o.id) ? { ...o, ...changed.get(o.id) } : o));
      if (newIds.length) {
        setFresh((f) => new Set([...f, ...newIds]));
        window.setTimeout(() => setFresh((f) => new Set([...f].filter((id) => !newIds.includes(id)))), 6000);
      }
      window.dispatchEvent(new Event("fleet:alerts-changed"));
    } catch {
      /* next tick */
    }
  }, []);

  useEffect(() => {
    loadOngoing();
    const id = window.setInterval(() => {
      if (document.hidden) return;
      poll();
      loadOngoing();
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [poll, loadOngoing]);

  // the opened alert: from the list, else fetched (a link from elsewhere)
  useEffect(() => {
    if (!openId) {
      setOpened(null);
      return;
    }
    const inList = rows.find((x) => x.id === openId) ?? ongoing.find((x) => x.id === openId);
    if (inList) {
      setOpened(inList);
      return;
    }
    if (opened?.id === openId) return;
    getAlert(openId)
      .then(setOpened)
      .catch(() => setOpenId(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openId]);

  // a link from elsewhere on the page (the urgent pop-up) opens that alert
  const urlAlert = sp.get("alert");
  useEffect(() => {
    if (urlAlert && urlAlert !== openId) setOpenId(urlAlert);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlAlert]);

  useEffect(() => {
    if (!openId) return;
    const h = (e: KeyboardEvent) => e.key === "Escape" && setOpenId(null);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [openId]);

  function open(a: Alert) {
    setOpenId(a.id);
    setOpened(a);
  }

  function patchRow(p: Partial<Alert> & { id: string }) {
    setRows((list) => list.map((x) => (x.id === p.id ? { ...x, ...p } : x)).filter((x) => x.id !== p.id || matches(x, qRef.current) || x.id === openId));
    setOngoing((list) => list.map((x) => (x.id === p.id ? { ...x, ...p } : x)));
    setOpened((o) => (o && o.id === p.id ? { ...o, ...p } : o));
    window.dispatchEvent(new Event("fleet:alerts-changed"));
  }

  async function bulk(action: "read" | "handled" | "false_alarm" | "test" | "reopen") {
    const ids = [...selected];
    if (!ids.length) return;
    try {
      const r = await bulkAlerts(ids, action);
      toast.success(fill(t("al.bulk.done"), { n: localizeDigits(String(r.updated), lang) }));
      setSelected(new Set());
      await load();
      window.dispatchEvent(new Event("fleet:alerts-changed"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  function setFilter(patch: Partial<AlertQuery>) {
    setQ((cur) => {
      const next = { ...cur, ...patch };
      for (const k of Object.keys(next) as (keyof AlertQuery)[]) if (next[k] === "" || next[k] === undefined) delete next[k];
      return next;
    });
  }

  function applyView(v: View) {
    setQ({ ...v.q, sort: q.sort });
    if (v.group) setGroup(v.group);
  }

  function saveView() {
    const name = window.prompt(t("al.view.namePrompt"));
    if (!name?.trim()) return;
    const v: View = { id: `v${Date.now()}`, name: name.trim(), q: { ...q }, group };
    const next = [...saved, v];
    setSaved(next);
    localStorage.setItem(VIEWS_KEY, JSON.stringify(next));
  }

  function removeView(id: string) {
    const next = saved.filter((v) => v.id !== id);
    setSaved(next);
    localStorage.setItem(VIEWS_KEY, JSON.stringify(next));
  }

  const activeView = [...views, ...saved].find((v) => sameQuery(v.q, q))?.id ?? null;
  const sorted = useMemo(() => sortRows(rows, q.sort), [rows, q.sort]);
  const sev = (q.severity ?? "").split(",").filter(Boolean) as Severity[];

  const groups = useMemo(() => {
    if (group === "none") return null;
    const m = new Map<string, { key: string; title: string; trip?: Alert; rows: Alert[] }>();
    for (const a of sorted) {
      const key = group === "trip" ? a.trip_id ?? "—" : a.driver_id ?? "—";
      const title =
        group === "trip"
          ? a.trip_code ?? t("al.group.noTrip")
          : a.driver_name ?? t("al.group.noDriver");
      if (!m.has(key)) m.set(key, { key, title, trip: a, rows: [] });
      m.get(key)!.rows.push(a);
    }
    return [...m.values()];
  }, [sorted, group, t]);

  const selectCls = "rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 text-sm text-slate-100 focus:border-brand focus:outline-none";
  const anySelected = selected.size > 0;

  function toggle(id: string) {
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  }

  const renderRow = (a: Alert) => (
    <AlertRow
      key={a.id}
      a={a}
      now={now}
      active={openId === a.id}
      fresh={fresh.has(a.id)}
      checked={selected.has(a.id)}
      selecting={anySelected}
      canAct={canAct}
      onToggle={() => toggle(a.id)}
      onOpen={() => open(a)}
    />
  );

  return (
    <section className="space-y-4">
      {/* happening now */}
      {ongoing.length > 0 && (
        <div className="rounded-xl border border-ink-800 bg-ink-900/50 p-3">
          <div className="mb-2 flex items-center gap-2 px-1">
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-400 opacity-50" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-red-500" />
            </span>
            <h2 className="text-[13px] font-semibold text-slate-200">{t("al.now")}</h2>
            <span className="text-xs text-slate-500">{localizeDigits(String(ongoing.length), lang)}</span>
          </div>
          <div className="flex gap-2 overflow-x-auto pb-1">
            {ongoing.map((a) => (
              <button
                key={a.id}
                onClick={() => open(a)}
                className={
                  "group relative w-64 shrink-0 overflow-hidden rounded-lg border bg-ink-950/60 px-3 py-2.5 text-start transition-colors hover:bg-ink-900 " +
                  (a.severity === "red" ? "border-red-500/40" : "border-amber-400/30") +
                  (openId === a.id ? " ring-1 ring-brand" : "")
                }
              >
                <span className="absolute inset-y-0 start-0 w-1" style={{ background: SEV_HEX[a.severity] }} />
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold text-white">{alertLabel(t, lang, a.type, { type_label: a.type_label, type_label_ar: a.type_label_ar })}</span>
                  <span className={"shrink-0 text-sm font-semibold tabular-nums " + (a.severity === "red" ? "text-red-300" : "text-amber-300")}>{fmtDur(lastedS(a, now), lang)}</span>
                </div>
                <div className="mt-0.5 truncate text-xs text-slate-400">
                  {[a.driver_name, a.vehicle_bus_number ? localizeDigits(a.vehicle_bus_number, lang) : null, a.trip_code].filter(Boolean).join(dot(lang))}
                </div>
                {worstText(a, lang) && <div className="mt-1 text-xs text-slate-300">{t("al.d.worst")}: {worstText(a, lang)}</div>}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* quick views + saved views */}
      <div className="flex flex-wrap items-center gap-1.5">
        {views.map((v) => (
          <button
            key={v.id}
            onClick={() => applyView(v)}
            className={
              "rounded-full border px-3 py-1 text-[13px] transition-colors " +
              (activeView === v.id ? "border-brand/60 bg-brand/15 text-white" : "border-ink-700 text-slate-400 hover:border-ink-600 hover:text-slate-200")
            }
          >
            {t(`al.view.${v.id}`)}
          </button>
        ))}
        {saved.map((v) => (
          <span key={v.id} className={"inline-flex items-center rounded-full border text-[13px] " + (activeView === v.id ? "border-brand/60 bg-brand/15 text-white" : "border-ink-700 text-slate-400")}>
            <button onClick={() => applyView(v)} className="py-1 ps-3 pe-1.5 hover:text-slate-200">{v.name}</button>
            <button onClick={() => removeView(v.id)} aria-label={t("al.view.remove")} title={t("al.view.remove")} className="pe-2 text-slate-500 hover:text-red-300">×</button>
          </span>
        ))}
        {!activeView && (
          <button onClick={saveView} className="rounded-full border border-dashed border-ink-600 px-3 py-1 text-[13px] text-slate-400 hover:border-brand hover:text-white">
            + {t("al.view.save")}
          </button>
        )}
        <div className="ms-auto flex items-center gap-2 text-xs text-slate-500" title={t("al.liveHint")}>
          <span className="relative flex h-1.5 w-1.5">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand opacity-60" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-brand" />
          </span>
          {t("al.live")}
          <button
            onClick={() => {
              const n = !muted;
              setMuted(n);
              setNotificationSoundMuted(n);
              if (!n) playNotificationSound();
            }}
            title={muted ? t("ev.soundOff") : t("ev.soundOn")}
            aria-label={muted ? t("ev.soundOff") : t("ev.soundOn")}
            className={"rounded-md p-1 transition-colors hover:bg-ink-800 " + (muted ? "text-slate-600" : "text-brand-sage")}
          >
            {muted ? (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><line x1="23" y1="9" x2="17" y2="15" /><line x1="17" y1="9" x2="23" y2="15" /></svg>
            ) : (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" /><path d="M15.54 8.46a5 5 0 0 1 0 7.07" /></svg>
            )}
          </button>
        </div>
      </div>

      {/* filters */}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <input
            value={q.q ?? ""}
            onChange={(e) => setFilter({ q: e.target.value })}
            placeholder={t("al.f.search")}
            dir="ltr"
            className="w-32 rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 font-mono text-sm text-slate-100 placeholder:font-sans placeholder:text-slate-500 focus:border-brand focus:outline-none"
          />
          <div className="inline-flex overflow-hidden rounded-lg border border-ink-700" role="group" aria-label={t("al.f.severity")}>
            {(["red", "yellow", "green"] as Severity[]).map((s) => {
              const on = sev.includes(s);
              return (
                <button
                  key={s}
                  onClick={() => setFilter({ severity: (on ? sev.filter((x) => x !== s) : [...sev, s]).join(",") })}
                  className={"inline-flex items-center gap-1.5 border-e border-ink-700 px-2.5 py-1.5 text-[13px] last:border-e-0 transition-colors " + (on ? "bg-ink-800 text-white" : "text-slate-400 hover:text-slate-200")}
                >
                  <span className="h-2 w-2 rounded-full" style={{ background: SEV_HEX[s], opacity: on ? 1 : 0.5 }} />
                  {t(`sev.${s}`)}
                </button>
              );
            })}
          </div>
          <select value={q.type ?? ""} onChange={(e) => setFilter({ type: e.target.value })} className={selectCls}>
            <option value="">{t("al.f.allTypes")}</option>
            {ALL_ALERT_TYPES.map((ty) => (
              <option key={ty} value={ty}>{alertLabel(t, lang, ty)}</option>
            ))}
          </select>
          <select value={q.status ?? ""} onChange={(e) => setFilter({ status: e.target.value as AlertQuery["status"] })} className={selectCls}>
            <option value="">{t("al.f.anyStatus")}</option>
            <option value="ongoing">{t("al.f.ongoing")}</option>
            <option value="ended">{t("al.f.ended")}</option>
          </select>
          <select value={q.resolution ?? ""} onChange={(e) => setFilter({ resolution: e.target.value as AlertQuery["resolution"] })} className={selectCls}>
            <option value="">{t("al.f.anyOutcome")}</option>
            <option value="open">{t("al.f.open")}</option>
            <option value="handled">{t("al.f.handled")}</option>
            <option value="false_alarm">{t("al.f.false_alarm")}</option>
            <option value="test">{t("al.f.test")}</option>
          </select>
          <button onClick={() => setMoreOpen((o) => !o)} className={"rounded-lg border px-2.5 py-1.5 text-sm transition-colors " + (moreOpen ? "border-ink-600 text-white" : "border-ink-700 text-slate-400 hover:text-slate-200")}>
            {t("al.f.more")} {moreOpen ? "▴" : "▾"}
          </button>
          {!sameQuery(q, {}) && (
            <button onClick={() => setQ({ sort: q.sort })} className="text-sm text-slate-500 hover:text-white">
              {t("al.f.clear")}
            </button>
          )}
          <div className="ms-auto flex items-center gap-2">
            <select value={q.sort ?? "newest"} onChange={(e) => setFilter({ sort: e.target.value === "newest" ? undefined : (e.target.value as AlertQuery["sort"]) })} className={selectCls}>
              {(["newest", "oldest", "severity", "longest"] as const).map((s) => (
                <option key={s} value={s}>{t(`al.sort.${s}`)}</option>
              ))}
            </select>
            <select value={group} onChange={(e) => setGroup(e.target.value as Group)} className={selectCls}>
              {(["none", "trip", "driver"] as const).map((g) => (
                <option key={g} value={g}>{t(`al.group.${g}`)}</option>
              ))}
            </select>
            <div className="relative">
              <button onClick={() => setExportOpen((o) => !o)} className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 transition-colors hover:border-brand hover:text-white">
                {t("al.export")} ▾
              </button>
              {exportOpen && (
                <div className="absolute end-0 z-20 mt-1 w-56 overflow-hidden rounded-lg border border-ink-700 bg-ink-900 shadow-2xl">
                  {(["xlsx", "csv"] as const).map((f) => (
                    <button
                      key={f}
                      onClick={() => {
                        setExportOpen(false);
                        exportAlerts(q, f, lang).catch((e) => toast.error(e instanceof Error ? e.message : String(e)));
                      }}
                      className="block w-full px-3 py-2 text-start text-sm text-slate-200 hover:bg-ink-800"
                    >
                      {f === "xlsx" ? t("al.exportXlsx") : t("al.exportCsv")}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
        {moreOpen && (
          <div className="flex flex-wrap items-center gap-2">
            <select value={q.driver_id ?? ""} onChange={(e) => setFilter({ driver_id: e.target.value })} className={selectCls}>
              <option value="">{t("al.f.allDrivers")}</option>
              {lists.drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
            <select value={q.vehicle_id ?? ""} onChange={(e) => setFilter({ vehicle_id: e.target.value })} className={selectCls}>
              <option value="">{t("al.f.allVehicles")}</option>
              {lists.vehicles.map((d) => <option key={d.id} value={d.id}>{localizeDigits(d.name, lang)}</option>)}
            </select>
            <select value={q.route_id ?? ""} onChange={(e) => setFilter({ route_id: e.target.value })} className={selectCls}>
              <option value="">{t("al.f.allRoutes")}</option>
              {lists.routes.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
            <label className="flex items-center gap-1.5 text-sm text-slate-400">
              {t("al.f.from")}
              <input type="date" value={q.date_from ?? ""} onChange={(e) => setFilter({ date_from: e.target.value })} className={selectCls} />
            </label>
            <label className="flex items-center gap-1.5 text-sm text-slate-400">
              {t("al.f.to")}
              <input type="date" value={q.date_to ?? ""} onChange={(e) => setFilter({ date_to: e.target.value })} className={selectCls} />
            </label>
          </div>
        )}
      </div>

      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}

      {/* the list */}
      {canAct && sorted.length > 0 && (
        <div className="flex items-center gap-3 px-1 text-xs text-slate-500">
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={anySelected && selected.size === sorted.length}
              onChange={(e) => setSelected(e.target.checked ? new Set(sorted.map((x) => x.id)) : new Set())}
              className="h-3.5 w-3.5 accent-[#3AA76D]"
            />
            {t("al.bulk.selectAll")}
          </label>
          <span>{fill(t("al.shown"), { n: localizeDigits(String(sorted.length), lang) })}</span>
        </div>
      )}
      {loading && rows.length === 0 ? (
        <div className="space-y-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-[84px] animate-pulse rounded-xl border border-ink-800 bg-ink-900/40" />
          ))}
        </div>
      ) : sorted.length === 0 ? (
        <div className="rounded-xl border border-ink-800 bg-ink-900/30 px-6 py-12 text-center text-sm text-slate-400">
          {activeView === "attention" ? t("al.emptyAttention") : t("al.empty")}
        </div>
      ) : groups ? (
        <div className="space-y-5">
          {groups.map((g) => {
            const c = { red: 0, yellow: 0, green: 0 };
            g.rows.forEach((r) => (c[r.severity] += 1));
            return (
              <div key={g.key}>
                <div className="mb-2 flex flex-wrap items-center gap-3 px-1">
                  {group === "trip" && g.trip?.trip_id && g.trip.trip_code ? (
                    <span onClick={(e) => e.stopPropagation()}>
                      <TripLink id={g.trip.trip_id} code={g.trip.trip_code} />
                    </span>
                  ) : (
                    <span className="text-sm font-semibold text-slate-200">{g.title}</span>
                  )}
                  {group === "trip" && g.trip && (
                    <span className="text-xs text-slate-500">{[g.trip.driver_name, g.trip.route_name].filter(Boolean).join(dot(lang))}</span>
                  )}
                  <SeverityCounts c={c} />
                </div>
                <ul className="space-y-1.5">{g.rows.map(renderRow)}</ul>
              </div>
            );
          })}
        </div>
      ) : (
        <ul className="space-y-1.5">{sorted.map(renderRow)}</ul>
      )}
      {hasMore && (
        <div className="flex justify-center">
          <button onClick={loadMore} className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">
            {t("al.more")}
          </button>
        </div>
      )}

      {/* bulk bar */}
      {anySelected && canAct && (
        <div className="fixed inset-x-0 bottom-5 z-30 flex justify-center px-4">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-ink-700 bg-ink-900/95 px-3 py-2 shadow-2xl backdrop-blur">
            <span className="px-1 text-sm text-slate-300">{fill(t("al.bulk.selected"), { n: localizeDigits(String(selected.size), lang) })}</span>
            <button onClick={() => bulk("handled")} className="rounded-lg bg-brand px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-sage">{t("al.bulk.handled")}</button>
            <button onClick={() => bulk("read")} className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 hover:text-white">{t("al.bulk.read")}</button>
            <button onClick={() => bulk("false_alarm")} className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 hover:text-white">{t("al.a.false")}</button>
            <button onClick={() => bulk("test")} className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 hover:text-white">{t("al.a.test")}</button>
            <button onClick={() => bulk("reopen")} className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 hover:text-white">{t("al.bulk.reopen")}</button>
            <button onClick={() => setSelected(new Set())} className="px-2 text-sm text-slate-500 hover:text-white">{t("al.bulk.clear")}</button>
          </div>
        </div>
      )}

      {/* one alert, opened in place */}
      {openId && (
        <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true">
          <button aria-label={t("al.d.close")} onClick={() => setOpenId(null)} className="absolute inset-0 bg-ink-950/60 backdrop-blur-[1px]" />
          <div className="relative h-full w-full max-w-[860px] border-s border-ink-800 bg-ink-950 shadow-2xl">
            {opened ? (
              <AlertDetail
                alert={opened}
                onClose={() => setOpenId(null)}
                onChanged={patchRow}
                onFilter={(f) => {
                  setOpenId(null);
                  setQ({ ...f });
                }}
                canAct={canAct}
                canSettings={canSettings}
                isSchool={isSchool}
              />
            ) : (
              <div className="p-6 text-sm text-slate-500">{t("common.loading")}</div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

function AlertRow({
  a,
  now,
  active,
  fresh,
  checked,
  selecting,
  canAct,
  onToggle,
  onOpen,
}: {
  a: Alert;
  now: number;
  active: boolean;
  fresh: boolean;
  checked: boolean;
  selecting: boolean;
  canAct: boolean;
  onToggle: () => void;
  onOpen: () => void;
}) {
  const { t, lang } = useT();
  const label = alertLabel(t, lang, a.type, { type_label: a.type_label, type_label_ar: a.type_label_ar });
  const text = localizeDigits((lang === "ar" ? a.message_ar : a.message_en) || a.message_en || "", lang);
  const ongoing = a.status === "ongoing";
  const quiet = a.severity === "green";
  const closed = !!a.resolution;
  const worst = worstText(a, lang);
  const cause = a.cause_label && (lang === "ar" ? a.cause_label_ar : a.cause_label);
  const sm = a.type === "trip_ended" ? a.trip_summary : null;

  return (
    <li
      onClick={onOpen}
      className={
        "group relative flex cursor-pointer gap-3 overflow-hidden rounded-xl border px-4 py-3 transition-colors duration-700 " +
        (active ? "border-brand/50 bg-ink-900" : fresh ? "border-sky-500/40 bg-sky-500/[0.07]" : a.severity === "red" && !closed ? "border-red-500/25 bg-red-500/[0.04] hover:bg-red-500/[0.07]" : "border-ink-800 bg-ink-900/30 hover:bg-ink-900/70")
      }
    >
      <span className="absolute inset-y-0 start-0 w-1" style={{ background: SEV_HEX[a.severity], opacity: quiet || closed ? 0.45 : 1 }} />
      {canAct && (
        <input
          type="checkbox"
          checked={checked}
          onClick={(e) => e.stopPropagation()}
          onChange={onToggle}
          aria-label={t("al.bulk.select")}
          className={"mt-1 h-3.5 w-3.5 shrink-0 accent-[#3AA76D] transition-opacity " + (selecting || checked ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus:opacity-100")}
        />
      )}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          {!a.is_read && !closed && <span className="h-1.5 w-1.5 rounded-full bg-sky-400" title={t("al.row.unread")} />}
          <span className={"text-sm font-semibold " + (quiet || closed ? "text-slate-300" : "text-white")}>{label}</span>
          {!quiet && <SevChip s={a.severity} t={t} small />}
          {ongoing && <LivePill t={t} />}
          {cause && <span className="rounded-full border border-ink-700 px-1.5 py-px text-[10px] text-slate-300">{cause}</span>}
        </div>
        <p className={"mt-0.5 line-clamp-2 text-sm leading-snug " + (quiet || closed ? "text-slate-500" : "text-slate-300")}>{text}</p>
        <div className="mt-1 flex flex-wrap items-center gap-x-1 text-xs text-slate-500">
          {[a.driver_name, a.vehicle_bus_number ? localizeDigits(a.vehicle_bus_number, lang) : null, a.route_name].filter(Boolean).join(dot(lang))}
          {a.trip_id && a.trip_code && (
            <span onClick={(e) => e.stopPropagation()} className="ms-1.5">
              <TripLink id={a.trip_id} code={a.trip_code} event={a.id} />
            </span>
          )}
        </div>
        {sm && (
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            {sm.red + sm.yellow === 0 ? (
              <span className="text-brand-sage/80">{t("al.row.clean")}</span>
            ) : (
              <>
                <SeverityCounts c={sm} showGreen={false} />
                {sm.top[0] && (
                  <span className="text-slate-500">
                    {t("al.row.mostly")} {lang === "ar" ? sm.top[0].label_ar : sm.top[0].label.toLowerCase()} ({localizeDigits(String(sm.top[0].count), lang)})
                  </span>
                )}
                {sm.open > 0 && <span className="text-amber-300/80">{fill(t("al.row.openN"), { n: localizeDigits(String(sm.open), lang) })}</span>}
              </>
            )}
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1 text-end">
        <span className="text-sm tabular-nums text-slate-300">{a.started_at ? fmtTime(a.started_at, lang) : "—"}</span>
        <span className="text-[11px] text-slate-500">{ago(a.started_at, lang, t, now)}</span>
        {a.kind === "episode" && (ongoing || a.duration_s) ? (
          <span className={"text-[11px] tabular-nums " + (ongoing ? "text-sky-300" : "text-slate-500")}>
            {ongoing ? fill(t("al.nowFor"), { d: fmtDur(lastedS(a, now), lang) }) : fmtDur(a.duration_s, lang)}
            {worst && !ongoing ? `${dot(lang)}${worst}` : ""}
          </span>
        ) : null}
        {closed && (
          <span className={"mt-0.5 rounded-full border px-1.5 py-px text-[10px] " + (a.resolution === "handled" ? "border-brand/40 text-brand-sage" : "border-slate-500/40 text-slate-400")}>
            {a.resolution === "handled" ? (a.resolved_by_name ? fill(t("al.row.handledBy"), { n: a.resolved_by_name }) : t("al.row.handled")) : t(`al.f.${a.resolution}`)}
          </span>
        )}
      </div>
    </li>
  );
}
