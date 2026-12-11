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
import { TripLink, dot, fmtDur, SeverityCounts } from "@/components/trips/ui";
import { isNotificationSoundMuted, setNotificationSoundMuted, playNotificationSound } from "@/lib/notificationSound";
import AlertDetail from "./AlertDetail";
import { Bus, Dialog, Empty, ErrorNote, Field, Ic, Menu, Sk, cx } from "@/components/ui";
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
  const { t: t0, tx, lang } = useT();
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
  const [naming, setNaming] = useState(false);
  const [viewName, setViewName] = useState("");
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

  function saveView(name: string) {
    if (!name.trim()) return;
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

  const selectCls = "field field-sm !w-auto";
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
    <section>
      {/* happening now: what is still going on, longest first */}
      {ongoing.length > 0 && (
        <div className="mb-6">
          <h2 className="t-sec mb-2 flex items-center gap-2">
            <span className="dot dot-bad live-dot" aria-hidden />
            {t("al.now")}
            <span className="text-[13px] font-normal text-muted tnum">{localizeDigits(String(ongoing.length), lang)}</span>
          </h2>
          <div className="grid grid-cols-1 border-t border-line sm:grid-cols-2 xl:grid-cols-3">
            {ongoing.map((a) => (
              <button
                key={a.id}
                onClick={() => open(a)}
                className={cx(
                  "group relative min-w-0 border-b border-line px-3 py-2.5 text-start transition-colors hover:bg-hover sm:[&:nth-child(2n)]:border-s xl:[&:nth-child(2n)]:border-s-0 xl:[&:not(:nth-child(3n+1))]:border-s",
                  openId === a.id && "bg-hover",
                )}
              >
                <span className={cx("absolute inset-y-2 start-0 w-[3px] rounded-full", a.severity === "red" ? "bg-bad-solid" : "bg-warn-solid")} aria-hidden />
                <span className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-[14px] font-medium text-fg">{alertLabel(t, lang, a.type, { type_label: a.type_label, type_label_ar: a.type_label_ar })}</span>
                  <span className={cx("shrink-0 text-[13px] font-semibold tnum", a.severity === "red" ? "text-bad" : "text-warn")}>{fmtDur(lastedS(a, now), lang)}</span>
                </span>
                <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[12.5px] text-muted">
                  {a.vehicle_bus_number && <Bus n={localizeDigits(a.vehicle_bus_number, lang)} />}
                  <bdi className="truncate">{[a.driver_name, a.trip_code].filter(Boolean).join(dot(lang))}</bdi>
                </span>
                {worstText(a, lang) && <span className="mt-0.5 block truncate text-[12.5px] text-body">{t("al.d.worst")}: {worstText(a, lang)}</span>}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* quick views + saved views */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
        <div className="seg max-w-full overflow-x-auto" role="group" aria-label={tx("Views", "طرق العرض")}>
          {views.map((v) => (
            <button key={v.id} type="button" aria-pressed={activeView === v.id} onClick={() => applyView(v)}>
              {t(`al.view.${v.id}`)}
            </button>
          ))}
          {saved.map((v) => (
            <span key={v.id} className="inline-flex items-center">
              <button type="button" aria-pressed={activeView === v.id} onClick={() => applyView(v)}>{v.name}</button>
              <button type="button" onClick={() => removeView(v.id)} aria-label={t("al.view.remove")} title={t("al.view.remove")} className="!px-1 text-faint hover:!text-bad">
                <Ic n="close" size={12} />
              </button>
            </span>
          ))}
        </div>
        {!activeView && (
          <button onClick={() => { setViewName(""); setNaming(true); }} className="btn btn-quiet btn-sm">
            <Ic n="plus" size={14} />
            {t("al.view.save")}
          </button>
        )}
        <div className="ms-auto flex items-center gap-2 text-[12.5px] text-muted" title={t("al.liveHint")}>
          <span className="dot dot-good live-dot" aria-hidden />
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
            className={cx("btn btn-quiet btn-icon btn-sm", muted ? "text-faint" : "text-accent")}
          >
            <Ic n={muted ? "mute" : "sound"} size={15} />
          </button>
        </div>
      </div>

      {/* filters */}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <div className="relative">
          <Ic n="search" size={14} className="pointer-events-none absolute start-2 top-1/2 -translate-y-1/2 text-faint" />
          <input value={q.q ?? ""} onChange={(e) => setFilter({ q: e.target.value })} placeholder={t("al.f.search")} aria-label={t("al.f.search")} className="field field-sm !w-40 !ps-7 tnum" />
        </div>
        <div className="seg" role="group" aria-label={t("al.f.severity")}>
          {(["red", "yellow", "green"] as Severity[]).map((s) => {
            const on = sev.includes(s);
            return (
              <button key={s} type="button" aria-pressed={on} onClick={() => setFilter({ severity: (on ? sev.filter((x) => x !== s) : [...sev, s]).join(",") })}>
                <span className={cx("dot", s === "red" ? "dot-bad" : s === "yellow" ? "dot-warn" : "dot-good")} aria-hidden />
                {t(`sev.${s}`)}
              </button>
            );
          })}
        </div>
        <select value={q.type ?? ""} onChange={(e) => setFilter({ type: e.target.value })} className={cx(selectCls, q.type && "is-set")} aria-label={t("al.f.allTypes")}>
          <option value="">{t("al.f.allTypes")}</option>
          {ALL_ALERT_TYPES.map((ty) => (
            <option key={ty} value={ty}>{alertLabel(t, lang, ty)}</option>
          ))}
        </select>
        <select value={q.status ?? ""} onChange={(e) => setFilter({ status: e.target.value as AlertQuery["status"] })} className={cx(selectCls, q.status && "is-set")} aria-label={t("al.f.anyStatus")}>
          <option value="">{t("al.f.anyStatus")}</option>
          <option value="ongoing">{t("al.f.ongoing")}</option>
          <option value="ended">{t("al.f.ended")}</option>
        </select>
        <select value={q.resolution ?? ""} onChange={(e) => setFilter({ resolution: e.target.value as AlertQuery["resolution"] })} className={cx(selectCls, q.resolution && "is-set")} aria-label={t("al.f.anyOutcome")}>
          <option value="">{t("al.f.anyOutcome")}</option>
          <option value="open">{t("al.f.open")}</option>
          <option value="handled">{t("al.f.handled")}</option>
          <option value="false_alarm">{t("al.f.false_alarm")}</option>
          <option value="test">{t("al.f.test")}</option>
        </select>
        <button onClick={() => setMoreOpen((o) => !o)} aria-expanded={moreOpen} className="btn btn-quiet btn-sm">
          <Ic n="filter" size={14} />
          {t("al.f.more")}
        </button>
        {!sameQuery(q, {}) && (
          <button onClick={() => setQ({ sort: q.sort })} className="link text-[13px]">
            {t("al.f.clear")}
          </button>
        )}
        <div className="ms-auto flex items-center gap-2">
          <select value={q.sort ?? "newest"} onChange={(e) => setFilter({ sort: e.target.value === "newest" ? undefined : (e.target.value as AlertQuery["sort"]) })} className={selectCls} aria-label={tx("Sort", "الترتيب")}>
            {(["newest", "oldest", "severity", "longest"] as const).map((s) => (
              <option key={s} value={s}>{t(`al.sort.${s}`)}</option>
            ))}
          </select>
          <select value={group} onChange={(e) => setGroup(e.target.value as Group)} className={selectCls} aria-label={tx("Group", "التجميع")}>
            {(["none", "trip", "driver"] as const).map((g) => (
              <option key={g} value={g}>{t(`al.group.${g}`)}</option>
            ))}
          </select>
          <Menu
            label={t("al.export")}
            button={<><Ic n="download" size={15} />{t("al.export")}</>}
            items={(["xlsx", "csv"] as const).map((f) => ({
              label: f === "xlsx" ? t("al.exportXlsx") : t("al.exportCsv"),
              onClick: () => exportAlerts(q, f, lang).catch((e) => toast.error(e instanceof Error ? e.message : String(e))),
            }))}
          />
        </div>
      </div>
      {moreOpen && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select value={q.driver_id ?? ""} onChange={(e) => setFilter({ driver_id: e.target.value })} className={cx(selectCls, q.driver_id && "is-set")} aria-label={t("al.f.allDrivers")}>
            <option value="">{t("al.f.allDrivers")}</option>
            {lists.drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          <select value={q.vehicle_id ?? ""} onChange={(e) => setFilter({ vehicle_id: e.target.value })} className={cx(selectCls, q.vehicle_id && "is-set")} aria-label={t("al.f.allVehicles")}>
            <option value="">{t("al.f.allVehicles")}</option>
            {lists.vehicles.map((d) => <option key={d.id} value={d.id}>{localizeDigits(d.name, lang)}</option>)}
          </select>
          <select value={q.route_id ?? ""} onChange={(e) => setFilter({ route_id: e.target.value })} className={cx(selectCls, q.route_id && "is-set")} aria-label={t("al.f.allRoutes")}>
            <option value="">{t("al.f.allRoutes")}</option>
            {lists.routes.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          <label className="flex items-center gap-1.5 text-[13px] text-muted">
            {t("al.f.from")}
            <input type="date" value={q.date_from ?? ""} onChange={(e) => setFilter({ date_from: e.target.value })} className={selectCls} />
          </label>
          <label className="flex items-center gap-1.5 text-[13px] text-muted">
            {t("al.f.to")}
            <input type="date" value={q.date_to ?? ""} onChange={(e) => setFilter({ date_to: e.target.value })} className={selectCls} />
          </label>
        </div>
      )}

      {error && <div className="mt-4"><ErrorNote onRetry={() => load()}>{error}</ErrorNote></div>}

      {/* the list */}
      <div className="mt-5 flex h-8 items-center gap-3 border-b border-line text-[12.5px] text-muted">
        {canAct && sorted.length > 0 && (
          <label className="inline-flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={anySelected && selected.size === sorted.length}
              onChange={(e) => setSelected(e.target.checked ? new Set(sorted.map((x) => x.id)) : new Set())}
            />
            {t("al.bulk.selectAll")}
          </label>
        )}
        {sorted.length > 0 && <span className="tnum">{fill(t("al.shown"), { n: localizeDigits(String(sorted.length), lang) })}</span>}
      </div>
      {loading && rows.length === 0 ? (
        <ul aria-busy>
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <li key={i} className="flex gap-4 border-b border-line px-4 py-3.5">
              <div className="flex-1 space-y-2"><Sk w="30%" h={13} /><Sk w="70%" h={12} /><Sk w="40%" h={11} /></div>
              <Sk w={56} h={12} />
            </li>
          ))}
        </ul>
      ) : sorted.length === 0 ? (
        <Empty
          className="border-t-0"
          title={activeView === "attention" ? t("al.emptyAttention") : t("al.empty")}
          action={!sameQuery(q, {}) ? <button onClick={() => setQ({ sort: q.sort })} className="btn btn-line">{t("al.f.clear")}</button> : null}
        />
      ) : groups ? (
        <div>
          {groups.map((g) => {
            const c = { red: 0, yellow: 0, green: 0 };
            g.rows.forEach((r) => (c[r.severity] += 1));
            return (
              <div key={g.key} className="mt-5 first:mt-3">
                <div className="flex flex-wrap items-center gap-3 border-b border-line pb-2">
                  {group === "trip" && g.trip?.trip_id && g.trip.trip_code ? (
                    <span onClick={(e) => e.stopPropagation()}>
                      <TripLink id={g.trip.trip_id} code={g.trip.trip_code} />
                    </span>
                  ) : (
                    <bdi className="text-[14px] font-semibold text-fg">{g.title}</bdi>
                  )}
                  {group === "trip" && g.trip && <bdi className="text-[12.5px] text-muted">{[g.trip.driver_name, g.trip.route_name].filter(Boolean).join(dot(lang))}</bdi>}
                  <span className="text-[12.5px]"><SeverityCounts c={c} /></span>
                </div>
                <ul>{g.rows.map(renderRow)}</ul>
              </div>
            );
          })}
        </div>
      ) : (
        <ul>{sorted.map(renderRow)}</ul>
      )}
      {hasMore && (
        <div className="mt-4 flex justify-center">
          <button onClick={loadMore} className="btn btn-line">{t("al.more")}</button>
        </div>
      )}

      {/* bulk bar */}
      {anySelected && canAct && (
        <div className="fixed inset-x-0 bottom-5 z-30 flex justify-center px-4">
          <div className="pop flex flex-wrap items-center gap-1.5 px-2 py-1.5">
            <span className="px-2 text-[13px] font-medium text-fg tnum">{fill(t("al.bulk.selected"), { n: localizeDigits(String(selected.size), lang) })}</span>
            <button onClick={() => bulk("handled")} className="btn btn-primary btn-sm">{t("al.bulk.handled")}</button>
            <button onClick={() => bulk("read")} className="btn btn-line btn-sm">{t("al.bulk.read")}</button>
            <button onClick={() => bulk("false_alarm")} className="btn btn-line btn-sm">{t("al.a.false")}</button>
            <button onClick={() => bulk("test")} className="btn btn-line btn-sm">{t("al.a.test")}</button>
            <button onClick={() => bulk("reopen")} className="btn btn-line btn-sm">{t("al.bulk.reopen")}</button>
            <button onClick={() => setSelected(new Set())} className="btn btn-quiet btn-sm">{t("al.bulk.clear")}</button>
          </div>
        </div>
      )}

      <Dialog
        open={naming}
        onClose={() => setNaming(false)}
        size="sm"
        title={t("al.view.save")}
        footer={
          <>
            <button className="btn btn-quiet" onClick={() => setNaming(false)}>{tx("Cancel", "إلغاء")}</button>
            <button className="btn btn-primary" disabled={!viewName.trim()} onClick={() => { saveView(viewName); setNaming(false); }}>{tx("Save", "حفظ")}</button>
          </>
        }
      >
        <Field label={t("al.view.namePrompt")}>
          <input
            autoFocus
            value={viewName}
            onChange={(e) => setViewName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && viewName.trim()) {
                saveView(viewName);
                setNaming(false);
              }
            }}
            className="field"
          />
        </Field>
      </Dialog>

      {/* one alert, opened in place */}
      {openId && (
        <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true">
          <button aria-label={t("al.d.close")} onClick={() => setOpenId(null)} className="scrim absolute inset-0" />
          <div className="drawer relative h-full w-full max-w-[860px] overflow-hidden border-s border-line bg-surface">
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
              <div className="space-y-3 p-6"><Sk w="40%" h={20} /><Sk w="70%" h={13} /><Sk h={280} /></div>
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
      className={cx(
        "group relative flex cursor-pointer gap-3 border-b border-line py-3 pe-2 ps-4 transition-colors duration-500",
        active ? "bg-hover" : fresh ? "bg-info-soft" : "hover:bg-hover",
      )}
    >
      <span
        className={cx("absolute inset-y-3 start-0 w-[3px] rounded-full", a.severity === "red" ? "bg-bad-solid" : a.severity === "yellow" ? "bg-warn-solid" : "bg-done", (quiet || closed) && "opacity-40")}
        aria-hidden
      />
      {canAct && (
        <input
          type="checkbox"
          checked={checked}
          onClick={(e) => e.stopPropagation()}
          onChange={onToggle}
          aria-label={t("al.bulk.select")}
          className={"mt-[3px] shrink-0 transition-opacity " + (selecting || checked ? "opacity-100" : "opacity-0 focus:opacity-100 group-hover:opacity-100")}
        />
      )}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          {!a.is_read && !closed && <span className="dot dot-info" title={t("al.row.unread")} />}
          <span className={cx("text-[14px] font-semibold", quiet || closed ? "text-body" : "text-fg")}>{label}</span>
          {!quiet && !closed && <SevChip s={a.severity} t={t} small />}
          {ongoing && <LivePill t={t} />}
          {cause && <span className="chip chip-line">{cause}</span>}
        </div>
        <p className={cx("mt-0.5 line-clamp-2 text-[13.5px] leading-snug", quiet || closed ? "text-muted" : "text-body")}>{text}</p>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-muted">
          {a.vehicle_bus_number && <Bus n={localizeDigits(a.vehicle_bus_number, lang)} />}
          <bdi>{[a.driver_name, a.route_name].filter(Boolean).join(dot(lang))}</bdi>
          {a.trip_id && a.trip_code && (
            <span onClick={(e) => e.stopPropagation()}>
              <TripLink id={a.trip_id} code={a.trip_code} event={a.id} />
            </span>
          )}
        </div>
        {sm && (
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12.5px]">
            {sm.red + sm.yellow === 0 ? (
              <span className="text-accent">{t("al.row.clean")}</span>
            ) : (
              <>
                <SeverityCounts c={sm} showGreen={false} />
                {sm.top[0] && (
                  <span className="text-muted">
                    {t("al.row.mostly")} {lang === "ar" ? sm.top[0].label_ar : sm.top[0].label.toLowerCase()} ({localizeDigits(String(sm.top[0].count), lang)})
                  </span>
                )}
                {sm.open > 0 && <span className="text-warn">{fill(t("al.row.openN"), { n: localizeDigits(String(sm.open), lang) })}</span>}
              </>
            )}
          </div>
        )}
      </div>
      <div className="flex w-[104px] shrink-0 flex-col items-end gap-0.5 text-end">
        <span className="text-[13.5px] font-medium text-fg tnum">{a.started_at ? fmtTime(a.started_at, lang) : "–"}</span>
        <span className="text-[12px] text-muted">{ago(a.started_at, lang, t, now)}</span>
        {a.kind === "episode" && (ongoing || a.duration_s) ? (
          <span className={cx("text-[12px] tnum", ongoing ? "text-info" : "text-muted")}>
            {ongoing ? fill(t("al.nowFor"), { d: fmtDur(lastedS(a, now), lang) }) : fmtDur(a.duration_s, lang)}
            {worst && !ongoing ? `${dot(lang)}${worst}` : ""}
          </span>
        ) : null}
        {closed && (
          <span className={cx("chip mt-0.5", a.resolution === "handled" ? "chip-good" : "chip-line")}>
            {a.resolution === "handled" ? (a.resolved_by_name ? fill(t("al.row.handledBy"), { n: a.resolved_by_name }) : t("al.row.handled")) : t(`al.f.${a.resolution}`)}
          </span>
        )}
      </div>
    </li>
  );
}
