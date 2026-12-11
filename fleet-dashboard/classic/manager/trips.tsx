"use client";

// Trips — every run of the fleet in one list. Opens on today with live trips on
// top; runs that should have started and did not are listed too (and flagged at
// the top), so a missed trip cannot be overlooked. Filters live in the URL, so a
// filtered view can be shared or linked from a driver, bus or route page.

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { listDrivers, listRoutes, listVehicles, type ManagerDriver, type ManagerRoute, type ManagerVehicle } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { fmtDate, fmtTime, localizeDigits } from "@/lib/time";
import { exportTrips, findTrip, listTrips, tripHref, type TripList, type TripQuery, type TripRow, type TripStatus } from "@/lib/trips";
import { SeverityCounts, StatusPill, fmtDelta, fmtDur, fmtNum } from "@/classic/components/trips/ui";

const PRESETS = ["today", "yesterday", "7d", "30d", "month", "custom"] as const;
const CHIPS: ("all" | TripStatus | "problem")[] = ["all", "live", "late_start", "not_started", "completed", "cancelled", "upcoming", "problem"];
const SORTS = ["default", "newest", "oldest", "events", "delay", "longest", "distance", "number"];
const PAGE = 50;

export default function TripsPage() {
  // useSearchParams needs a Suspense boundary for Next's static build.
  return (
    <Suspense fallback={null}>
      <TripsInner />
    </Suspense>
  );
}

function TripsInner() {
  const { t, lang } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();
  const router = useRouter();
  const sp = useSearchParams();

  // URL is the source of truth for the filters.
  const q: TripQuery = useMemo(() => {
    const g = (k: string) => sp.get(k) || undefined;
    return {
      preset: g("preset") ?? (g("date_from") ? undefined : "today"),
      date_from: g("date_from"),
      date_to: g("date_to"),
      status: g("status"),
      driver_id: g("driver"),
      vehicle_id: g("vehicle"),
      route_id: g("route"),
      problems: sp.get("problems") === "1",
      reviewed: (g("reviewed") as "yes" | "no" | undefined),
      tests: (g("tests") as TripQuery["tests"]) ?? "include",
      sort: g("sort") ?? "default",
      page: Number(sp.get("page") || 1),
      page_size: PAGE,
    };
  }, [sp]);

  const setQ = useCallback(
    (patch: Record<string, string | null | undefined>, keepPage = false) => {
      const p = new URLSearchParams(sp.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (v === null || v === undefined || v === "") p.delete(k);
        else p.set(k, v);
      }
      if (!keepPage) p.delete("page");
      router.replace(`/manager/trips${p.toString() ? `?${p}` : ""}`, { scroll: false });
    },
    [router, sp],
  );

  const [data, setData] = useState<TripList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [drivers, setDrivers] = useState<ManagerDriver[]>([]);
  const [vehicles, setVehicles] = useState<ManagerVehicle[]>([]);
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [search, setSearch] = useState("");
  const [custom, setCustom] = useState({ from: q.date_from ?? "", to: q.date_to ?? "" });
  const [exportOpen, setExportOpen] = useState(false);
  const reqId = useRef(0);

  useEffect(() => {
    listDrivers().then(setDrivers).catch(() => {});
    listVehicles().then(setVehicles).catch(() => {});
    listRoutes().then(setRoutes).catch(() => {});
  }, []);

  const load = useCallback(
    async (spinner: boolean) => {
      const id = ++reqId.current;
      if (spinner) setLoading(true);
      try {
        const res = await listTrips(q);
        if (id === reqId.current) {
          setData(res);
          setError(null);
        }
      } catch (e) {
        if (id === reqId.current) setError(e instanceof Error ? e.message : t("common.loadFailed"));
      } finally {
        if (id === reqId.current) setLoading(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q],
  );

  useEffect(() => {
    load(true);
    // Today moves: live trips and late starts refresh by themselves.
    if (q.preset !== "today") return;
    const h = setInterval(() => load(false), 30000);
    return () => clearInterval(h);
  }, [load, q.preset]);

  async function go(e: React.FormEvent) {
    e.preventDefault();
    const s = search.trim();
    if (!s) return;
    try {
      const hit = await findTrip(s);
      if (hit) router.push(tripHref(hit.id));
      else toast.error(t("tr.notFound"));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("tr.notFound"));
    }
  }

  const counts = data?.counts;
  const activeChip = q.problems ? "problem" : (q.status ?? "all");
  const filtered = !!(q.driver_id || q.vehicle_id || q.route_id || q.status || q.problems || q.reviewed || q.tests !== "include");
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;
  const missed = counts?.not_started ?? 0;
  const lateNow = counts?.late_start ?? 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">{t("tr.title")}</h1>
          <p className="mt-1 text-sm text-slate-400">{t("tr.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <form onSubmit={go} className="flex items-center overflow-hidden rounded-lg border border-ink-700 bg-ink-850 focus-within:border-brand">
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t("tr.search")}
              dir="ltr"
              className="w-44 bg-transparent px-3 py-2 font-mono text-sm text-slate-100 placeholder:font-sans placeholder:text-slate-500 focus:outline-none"
            />
            <button className="border-s border-ink-700 px-3 py-2 text-sm text-slate-300 hover:text-white">{t("tr.searchGo")}</button>
          </form>
          <div className="relative">
            <button onClick={() => setExportOpen((o) => !o)} className="rounded-lg border border-ink-700 px-3 py-2 text-sm text-slate-300 transition-colors hover:border-brand hover:text-white">
              {t("tr.export")} ▾
            </button>
            {exportOpen && (
              <div className="absolute end-0 z-20 mt-1 w-48 overflow-hidden rounded-lg border border-ink-700 bg-ink-900 shadow-2xl">
                {(["xlsx", "csv"] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => {
                      setExportOpen(false);
                      exportTrips(q, f, lang).catch((e) => toast.error(e instanceof Error ? e.message : String(e)));
                    }}
                    className="block w-full px-3 py-2 text-start text-sm text-slate-200 hover:bg-ink-800"
                  >
                    {f === "xlsx" ? t("tr.exportXlsx") : t("tr.exportCsv")}
                  </button>
                ))}
                <button
                  onClick={() => {
                    setExportOpen(false);
                    setTimeout(() => window.print(), 50);
                  }}
                  className="block w-full border-t border-ink-800 px-3 py-2 text-start text-sm text-slate-200 hover:bg-ink-800"
                >
                  {t("tr.print")}
                </button>
              </div>
            )}
          </div>
          {data?.rows.some((r) => r.route_id) && q.route_id && (
            <Link href={`/manager/trips/compare?route=${q.route_id}`} className="rounded-lg border border-ink-700 px-3 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">
              {t("nav.tripsCompare")}
            </Link>
          )}
        </div>
      </div>

      {/* period */}
      <div className="flex flex-wrap items-center gap-2 print:hidden">
        <div className="inline-flex flex-wrap rounded-lg border border-ink-700 p-0.5">
          {PRESETS.map((p) => {
            const on = p === "custom" ? !q.preset : q.preset === p;
            return (
              <button
                key={p}
                onClick={() => (p === "custom" ? setQ({ preset: null, date_from: custom.from || todayIso(), date_to: custom.to || todayIso() }) : setQ({ preset: p, date_from: null, date_to: null }))}
                className={"rounded-md px-3 py-1.5 text-xs font-medium transition-colors " + (on ? "bg-brand text-white" : "text-slate-400 hover:text-white")}
              >
                {t(`tr.preset.${p}`)}
              </button>
            );
          })}
        </div>
        {!q.preset && (
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span>{t("tr.from")}</span>
            <input type="date" value={custom.from || q.date_from || ""} onChange={(e) => setCustom((c) => ({ ...c, from: e.target.value }))} className="rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-slate-100" />
            <span>{t("tr.to")}</span>
            <input type="date" value={custom.to || q.date_to || ""} onChange={(e) => setCustom((c) => ({ ...c, to: e.target.value }))} className="rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-slate-100" />
            <button onClick={() => setQ({ date_from: custom.from || q.date_from, date_to: custom.to || q.date_to })} className="rounded-md bg-brand px-2.5 py-1 font-medium text-white hover:bg-brand-sage">{t("tr.apply")}</button>
          </div>
        )}
        {data && (
          <span className="ms-auto text-xs text-slate-500">
            {fmtDate(data.period.from, lang)}{data.period.from !== data.period.to ? ` – ${fmtDate(data.period.to, lang)}` : ""}
          </span>
        )}
      </div>

      {/* filters */}
      <div className="flex flex-wrap items-center gap-2 print:hidden">
        <Select value={q.driver_id ?? ""} onChange={(v) => setQ({ driver: v })} all={isSchool ? t("tr.allSupervisors") : t("tr.allDrivers")} options={drivers.map((d) => ({ id: d.id, label: d.name }))} />
        <Select value={q.vehicle_id ?? ""} onChange={(v) => setQ({ vehicle: v })} all={t("tr.allVehicles")} options={vehicles.map((v) => ({ id: v.id, label: v.bus_number }))} />
        <Select value={q.route_id ?? ""} onChange={(v) => setQ({ route: v })} all={t("tr.allRoutes")} options={routes.map((r) => ({ id: r.id, label: r.name }))} />
        <Toggle on={q.reviewed === "no"} onClick={() => setQ({ reviewed: q.reviewed === "no" ? null : "no" })} label={t("tr.unreviewedOnly")} />
        <Toggle on={q.tests === "exclude"} onClick={() => setQ({ tests: q.tests === "exclude" ? null : "exclude" })} label={t("tr.hideTests")} />
        <select value={q.sort} onChange={(e) => setQ({ sort: e.target.value === "default" ? null : e.target.value })} className="ms-auto rounded-lg border border-ink-700 bg-ink-850 px-2.5 py-1.5 text-xs text-slate-200 focus:border-brand focus:outline-none" aria-label={t("tr.sort")}>
          {SORTS.map((s) => <option key={s} value={s}>{t(`tr.sort.${s}`)}</option>)}
        </select>
        {filtered && (
          <button onClick={() => setQ({ driver: null, vehicle: null, route: null, status: null, problems: null, reviewed: null, tests: null })} className="text-xs text-slate-400 underline-offset-2 hover:text-white hover:underline">
            {t("tr.clear")}
          </button>
        )}
      </div>

      {/* missed / late — impossible to overlook */}
      {(missed > 0 || lateNow > 0) && activeChip !== "not_started" && activeChip !== "late_start" && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-red-500/40 bg-red-500/[0.07] px-4 py-3 print:hidden">
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-red-500/15 text-red-300">!</span>
          <div className="flex-1 text-sm text-red-100">
            {lateNow > 0 && <span className="me-4 font-medium">{bannerText("late", lateNow, lang)}</span>}
            {missed > 0 && <span className="font-medium">{bannerText("missed", missed, lang)}</span>}
          </div>
          <button onClick={() => setQ({ status: lateNow > 0 ? "late_start,not_started" : "not_started", problems: null })} className="rounded-lg border border-red-500/50 px-3 py-1.5 text-sm text-red-100 hover:bg-red-500/15">
            {t("tr.show")}
          </button>
        </div>
      )}

      {/* status chips with counts */}
      <div className="-mx-1 flex flex-wrap gap-1.5 print:hidden">
        {CHIPS.map((c) => {
          const n = c === "all" ? counts?.all : c === "problem" ? counts?.problem : counts?.[c];
          if (c !== "all" && c !== "problem" && !n && activeChip !== c) return null;
          const on = activeChip === c || (c !== "all" && c !== "problem" && (q.status ?? "").split(",").includes(c) && !q.problems);
          return (
            <button
              key={c}
              onClick={() => (c === "all" ? setQ({ status: null, problems: null }) : c === "problem" ? setQ({ status: null, problems: q.problems ? null : "1" }) : setQ({ status: c, problems: null }))}
              className={
                "inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs transition-colors " +
                (on ? "border-brand/60 bg-brand/15 text-white" : "border-ink-700 text-slate-400 hover:border-ink-700 hover:text-white")
              }
            >
              {c === "all" ? t("tr.chip.all") : c === "problem" ? t("tr.chip.problem") : t(`tr.status.${c}`)}
              <span className={"tabular-nums " + (c === "not_started" && n ? "text-red-300" : c === "late_start" && n ? "text-amber-300" : "text-slate-500")}>{localizeDigits(String(n ?? 0), lang)}</span>
            </button>
          );
        })}
      </div>

      {error && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error} <button onClick={() => load(true)} className="underline">{t("common.retry")}</button>
        </div>
      )}

      {/* table */}
      <div className="table-scroll overflow-x-auto rounded-xl border border-ink-800 bg-ink-900/40">
        <table className="w-full min-w-[1060px] text-sm">
          <thead>
            <tr className="border-b border-ink-800 text-start text-[11px] uppercase tracking-wider text-slate-500">
              <Th>{t("tr.code")}</Th>
              <Th>{t("tr.statusCol")}</Th>
              <Th>{t("tr.route")}</Th>
              <Th>{isSchool ? t("tr.supervisor") : t("tr.driver")}</Th>
              <Th>{t("tr.vehicle")}</Th>
              <Th>{t("tr.start")}</Th>
              <Th>{t("tr.end")}</Th>
              <Th className="text-end">{t("tr.duration")}</Th>
              <Th className="text-end">{t("tr.distance")}</Th>
              <Th>{t("tr.stops")}</Th>
              <Th>{t("tr.events")}</Th>
            </tr>
          </thead>
          <tbody>
            {loading && !data ? (
              Array.from({ length: 6 }).map((_, i) => (
                <tr key={i} className="border-b border-ink-800/60">
                  <td colSpan={11} className="px-4 py-3.5"><div className="h-4 w-full animate-pulse rounded bg-ink-800/60" /></td>
                </tr>
              ))
            ) : data && data.rows.length === 0 ? (
              <tr><td colSpan={11} className="px-4 py-14 text-center text-sm text-slate-500">{filtered ? t("tr.emptyFiltered") : t("tr.empty")}</td></tr>
            ) : (
              data?.rows.map((r) => <Row key={r.ref} r={r} onOpen={() => router.push(tripHref(r.ref))} />)
            )}
          </tbody>
        </table>
      </div>

      {data && data.total > PAGE && (
        <div className="flex items-center justify-between text-sm text-slate-400 print:hidden">
          <span className="tabular-nums">{localizeDigits(`${(q.page! - 1) * PAGE + 1}–${Math.min(q.page! * PAGE, data.total)}`, lang)} {t("tr.pageOf")} {localizeDigits(String(data.total), lang)}</span>
          <div className="flex gap-2">
            <button disabled={q.page! <= 1} onClick={() => setQ({ page: String(q.page! - 1) }, true)} className="rounded-lg border border-ink-700 px-3 py-1.5 hover:border-brand disabled:opacity-40">{t("tr.prev")}</button>
            <button disabled={q.page! >= pages} onClick={() => setQ({ page: String(q.page! + 1) }, true)} className="rounded-lg border border-ink-700 px-3 py-1.5 hover:border-brand disabled:opacity-40">{t("tr.next")}</button>
          </div>
        </div>
      )}
    </div>
  );
}

function Row({ r, onOpen }: { r: TripRow; onOpen: () => void }) {
  const { t, lang } = useT();
  const delay = fmtDelta(r.start_delay_s, lang, t, 120);
  const plan = r.kind === "plan";
  const tint = r.status === "not_started" ? "bg-red-500/[0.04]" : r.status === "late_start" ? "bg-amber-400/[0.05]" : r.status === "live" ? "bg-brand/[0.04]" : "";
  return (
    <tr onClick={onOpen} className={"cursor-pointer border-b border-ink-800/60 transition-colors last:border-0 hover:bg-ink-800/40 " + tint}>
      <td className="whitespace-nowrap px-4 py-3">
        {r.code ? (
          <Link href={tripHref(r.ref)} onClick={(e) => e.stopPropagation()} dir="ltr" className="font-mono text-[13px] font-semibold text-white hover:text-brand-sage">{r.code}</Link>
        ) : (
          <span className="text-xs text-slate-500">{fmtDate(r.plan_date, lang, false)}</span>
        )}
        {r.is_test && <span className="ms-1.5 rounded bg-slate-500/15 px-1 text-[10px] text-slate-400">{t("tr.test")}</span>}
        {r.reviewed_at && <span title={t("tr.reviewed")} className="ms-1.5 text-[11px] text-brand-sage">✓</span>}
      </td>
      <td className="px-3 py-3"><StatusPill status={r.status} small /></td>
      <td className="max-w-[180px] px-3 py-3">
        <span className="flex items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: r.route_color || "#64748b" }} />
          <span className="truncate text-slate-100">{r.route_name ? localizeDigits(r.route_name, lang) : "—"}</span>
        </span>
        {r.shift_label && <span className="ms-4 block truncate text-[11px] text-slate-500">{r.shift_label}</span>}
      </td>
      <td className="max-w-[150px] truncate px-3 py-3 text-slate-300">{r.driver_name ?? "—"}</td>
      <td className="whitespace-nowrap px-3 py-3 text-slate-300">{r.vehicle_bus_number ?? "—"}</td>
      <td className="whitespace-nowrap px-3 py-3">
        {r.started_at ? (
          <>
            <span className="tabular-nums text-slate-100">{fmtTime(r.started_at, lang)}</span>
            {delay && delay.tone !== "ok" && <span className={"ms-1.5 text-[11px] " + (delay.tone === "late" ? "text-amber-300" : "text-sky-300")}>{delay.text}</span>}
            {r.sched_start && <span className="block text-[11px] text-slate-500">{t("tr.scheduled")} {fmtTime(r.sched_start, lang)}</span>}
          </>
        ) : r.sched_start ? (
          <span className="text-slate-400">{t("tr.scheduled")} <span className="tabular-nums">{fmtTime(r.sched_start, lang)}</span></span>
        ) : "—"}
      </td>
      <td className="whitespace-nowrap px-3 py-3 tabular-nums text-slate-300">
        {r.ended_at ? fmtTime(r.ended_at, lang) : r.status === "live" ? <span className="text-brand-sage">{t("tr.ongoing")}</span> : "—"}
        {r.ended_by && <span className={"block text-[11px] " + (r.ended_by === "system" ? "text-amber-300/80" : "text-slate-500")}>{t("tr.endedBy")}: {t(`tr.by.${r.ended_by}`)}</span>}
      </td>
      <td className="whitespace-nowrap px-3 py-3 text-end tabular-nums text-slate-300">{plan ? "—" : fmtDur(r.duration_s, lang)}</td>
      <td className="whitespace-nowrap px-3 py-3 text-end tabular-nums text-slate-300">{r.distance_km != null ? `${fmtNum(r.distance_km, lang)} ${t("tr.km")}` : "—"}</td>
      <td className="whitespace-nowrap px-3 py-3 tabular-nums">
        {r.stops && r.stops.total ? (
          <span className={r.stops.served < r.stops.total && r.status !== "live" ? "text-amber-300" : "text-slate-200"}>
            {localizeDigits(`${r.stops.served}/${r.stops.total}`, lang)}
          </span>
        ) : <span className="text-slate-600">—</span>}
        {r.stops?.on_time_pct != null && (
          <span className={"block text-[11px] " + (r.stops.on_time_pct < 80 ? "text-amber-300/80" : "text-slate-500")}>
            {t("tr.onTime")} {localizeDigits(String(Math.round(r.stops.on_time_pct)), lang)}%
          </span>
        )}
      </td>
      <td className="whitespace-nowrap px-3 py-3"><SeverityCounts c={r.events} /></td>
    </tr>
  );
}

function Th({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <th className={"px-3 py-2.5 text-start font-medium first:ps-4 " + className}>{children}</th>;
}

function Select({ value, onChange, all, options }: { value: string; onChange: (v: string | null) => void; all: string; options: { id: string; label: string }[] }) {
  if (!options.length && !value) return null;
  return (
    <select value={value} onChange={(e) => onChange(e.target.value || null)} className={"max-w-[200px] rounded-lg border bg-ink-850 px-2.5 py-1.5 text-xs focus:border-brand focus:outline-none " + (value ? "border-brand/60 text-white" : "border-ink-700 text-slate-300")}>
      <option value="">{all}</option>
      {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
    </select>
  );
}

function Toggle({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <button onClick={onClick} className={"rounded-lg border px-2.5 py-1.5 text-xs transition-colors " + (on ? "border-brand/60 bg-brand/15 text-white" : "border-ink-700 text-slate-400 hover:text-white")}>
      {label}
    </button>
  );
}

function todayIso(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

/** "3 scheduled trips did not start" with the right singular/plural (Arabic: 1, 2, 3–10, 11+). */
function bannerText(kind: "missed" | "late", n: number, lang: string): string {
  if (lang === "ar") {
    const d = n.toLocaleString("ar-EG", { useGrouping: false });
    if (kind === "missed") {
      return n === 1 ? "رحلة مجدولة واحدة لم تبدأ" : n === 2 ? "رحلتان مجدولتان لم تبدآ" : n <= 10 ? `${d} رحلات مجدولة لم تبدأ` : `${d} رحلة مجدولة لم تبدأ`;
    }
    return n === 1 ? "رحلة واحدة متأخرة عن البدء الآن" : n === 2 ? "رحلتان متأخرتان عن البدء الآن" : n <= 10 ? `${d} رحلات متأخرة عن البدء الآن` : `${d} رحلة متأخرة عن البدء الآن`;
  }
  if (kind === "missed") return n === 1 ? "1 scheduled trip did not start" : `${n} scheduled trips did not start`;
  return n === 1 ? "1 trip is late to start right now" : `${n} trips are late to start right now`;
}
