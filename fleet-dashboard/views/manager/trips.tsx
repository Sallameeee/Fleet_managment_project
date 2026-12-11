"use client";

// Trips: every run of the fleet in one list. Opens on today with live trips on
// top; runs that should have started and did not are listed too (and flagged at
// the top), so a missed trip cannot be overlooked. Filters live in the URL, so a
// filtered view can be shared or linked from a driver, bus or route page.
//
// Eleven columns became six: what it was, who drove it, when, how long, its stops
// and its events. Nothing was dropped: every value of the old table is still in a
// cell, as the line under the main one.

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Bus, Empty, ErrorNote, FilterSelect, Ic, Menu, PageHeader, Pager, Segmented, SkRows, StopLine, cx, num, routeName } from "@/components/ui";
import { SeverityCounts, StatusPill, fmtDelta, fmtDur, fmtNum } from "@/components/trips/ui";
import { listDrivers, listRoutes, listVehicles, type ManagerDriver, type ManagerRoute, type ManagerVehicle } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import { fmtDate, fmtTime } from "@/lib/time";
import { exportTrips, findTrip, listTrips, tripHref, type TripList, type TripQuery, type TripRow, type TripStatus } from "@/lib/trips";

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
  const { t, tx, lang } = useT();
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
      reviewed: g("reviewed") as "yes" | "no" | undefined,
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
  const missed = counts?.not_started ?? 0;
  const lateNow = counts?.late_start ?? 0;
  const period = data ? `${fmtDate(data.period.from, lang)}${data.period.from !== data.period.to ? ` – ${fmtDate(data.period.to, lang)}` : ""}` : null;
  const doExport = (f: "csv" | "xlsx") => exportTrips(q, f, lang).catch((e) => toast.error(e instanceof Error ? e.message : String(e)));

  return (
    <div>
      <PageHeader
        title={t("tr.title")}
        meta={data ? tx(`${num(data.counts.all, lang)} trips, ${period}`, `${num(data.counts.all, lang)} رحلة، ${period}`) : t("tr.subtitle")}
        actions={
          <>
            <form onSubmit={go} className="relative print:hidden">
              <Ic n="search" size={15} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-faint" />
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("tr.search")} aria-label={t("tr.search")} className="field !w-48 !ps-8 tnum" />
            </form>
            {q.route_id && (
              <Link href={`/manager/trips/compare?route=${q.route_id}`} className="btn btn-line">
                {t("nav.tripsCompare")}
              </Link>
            )}
            <Menu
              label={t("tr.export")}
              button={<><Ic n="download" size={16} />{t("tr.export")}</>}
              items={[
                { label: t("tr.exportXlsx"), onClick: () => doExport("xlsx") },
                { label: t("tr.exportCsv"), onClick: () => doExport("csv") },
                "line",
                { label: t("tr.print"), icon: "print", onClick: () => setTimeout(() => window.print(), 50) },
              ]}
            />
          </>
        }
      />

      {/* when, then who and what */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2.5 print:hidden">
        <Segmented
          label={tx("Period", "الفترة")}
          value={q.preset ?? "custom"}
          onChange={(p) => (p === "custom" ? setQ({ preset: null, date_from: custom.from || todayIso(), date_to: custom.to || todayIso() }) : setQ({ preset: p, date_from: null, date_to: null }))}
          options={PRESETS.map((p) => ({ value: p, label: t(`tr.preset.${p}`) }))}
        />
        {!q.preset && (
          <form
            className="flex items-center gap-2 text-[13px] text-muted"
            onSubmit={(e) => {
              e.preventDefault();
              setQ({ date_from: custom.from || q.date_from, date_to: custom.to || q.date_to });
            }}
          >
            <input type="date" aria-label={t("tr.from")} value={custom.from || q.date_from || ""} onChange={(e) => setCustom((c) => ({ ...c, from: e.target.value }))} className="field field-sm !w-auto" />
            <span>–</span>
            <input type="date" aria-label={t("tr.to")} value={custom.to || q.date_to || ""} onChange={(e) => setCustom((c) => ({ ...c, to: e.target.value }))} className="field field-sm !w-auto" />
            <button className="btn btn-line btn-sm">{t("tr.apply")}</button>
          </form>
        )}
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-2 print:hidden">
        <FilterSelect value={q.driver_id ?? ""} onChange={(v) => setQ({ driver: v })} all={isSchool ? t("tr.allSupervisors") : t("tr.allDrivers")} options={drivers.map((d) => ({ id: d.id, label: d.name }))} />
        <FilterSelect value={q.vehicle_id ?? ""} onChange={(v) => setQ({ vehicle: v })} all={t("tr.allVehicles")} options={vehicles.map((v) => ({ id: v.id, label: v.bus_number }))} />
        <FilterSelect value={q.route_id ?? ""} onChange={(v) => setQ({ route: v })} all={t("tr.allRoutes")} options={routes.map((r) => ({ id: r.id, label: r.name }))} />
        <label className="flex h-[30px] items-center gap-2 px-1 text-[13px] text-body">
          <input type="checkbox" checked={q.reviewed === "no"} onChange={() => setQ({ reviewed: q.reviewed === "no" ? null : "no" })} />
          {t("tr.unreviewedOnly")}
        </label>
        <label className="flex h-[30px] items-center gap-2 px-1 text-[13px] text-body">
          <input type="checkbox" checked={q.tests === "exclude"} onChange={() => setQ({ tests: q.tests === "exclude" ? null : "exclude" })} />
          {t("tr.hideTests")}
        </label>
        {filtered && (
          <button onClick={() => setQ({ driver: null, vehicle: null, route: null, status: null, problems: null, reviewed: null, tests: null })} className="link text-[13px]">
            {t("tr.clear")}
          </button>
        )}
        <select value={q.sort} onChange={(e) => setQ({ sort: e.target.value === "default" ? null : e.target.value })} className="field field-sm ms-auto !w-auto" aria-label={t("tr.sort")}>
          {SORTS.map((s) => (
            <option key={s} value={s}>{t(`tr.sort.${s}`)}</option>
          ))}
        </select>
      </div>

      {/* missed or late right now: impossible to overlook */}
      {(missed > 0 || lateNow > 0) && activeChip !== "not_started" && activeChip !== "late_start" && (
        <div role="alert" className="note note-bad mt-5 items-center print:hidden">
          <Ic n="warn" size={17} />
          <span className="flex-1 font-medium">
            {[lateNow > 0 && bannerText("late", lateNow, lang), missed > 0 && bannerText("missed", missed, lang)].filter(Boolean).join(tx(". ", "، "))}
          </span>
          <button onClick={() => setQ({ status: lateNow > 0 ? "late_start,not_started" : "not_started", problems: null })} className="btn btn-danger-line btn-sm">
            {t("tr.show")}
          </button>
        </div>
      )}

      {/* status, with how many of each */}
      <nav className="tabs mt-5 print:hidden" aria-label={t("tr.statusCol")}>
        {CHIPS.map((c) => {
          const n = c === "all" ? counts?.all : c === "problem" ? counts?.problem : counts?.[c];
          if (c !== "all" && c !== "problem" && !n && activeChip !== c) return null;
          const on = activeChip === c || (c !== "all" && c !== "problem" && (q.status ?? "").split(",").includes(c) && !q.problems);
          return (
            <button
              key={c}
              aria-selected={on}
              onClick={() => (c === "all" ? setQ({ status: null, problems: null }) : c === "problem" ? setQ({ status: null, problems: q.problems ? null : "1" }) : setQ({ status: c, problems: null }))}
            >
              {c === "all" ? t("tr.chip.all") : c === "problem" ? t("tr.chip.problem") : t(`tr.status.${c}`)}
              <span className={cx("n", c === "not_started" && n ? "!text-bad" : c === "late_start" && n ? "!text-warn" : "")}>{num(n ?? 0, lang)}</span>
            </button>
          );
        })}
      </nav>

      {error && <div className="mt-4"><ErrorNote onRetry={() => load(true)}>{error}</ErrorNote></div>}

      {data && data.rows.length === 0 && !loading ? (
        <Empty
          className="mt-0 border-t-0"
          title={filtered ? t("tr.emptyFiltered") : t("tr.empty")}
          action={
            filtered ? (
              <button className="btn btn-line" onClick={() => setQ({ driver: null, vehicle: null, route: null, status: null, problems: null, reviewed: null, tests: null })}>{t("tr.clear")}</button>
            ) : q.preset === "today" ? (
              <button className="btn btn-line" onClick={() => setQ({ preset: "7d" })}>{t("tr.preset.7d")}</button>
            ) : null
          }
        />
      ) : (
        <div className="tbl-wrap">
          <table className={cx("tbl tbl-link min-w-[900px] transition-opacity", loading && data && "opacity-60")}>
            <thead>
              <tr>
                <th className="w-[148px]">{t("tr.code")}</th>
                <th>{t("tr.route")}</th>
                <th className="w-[150px]">{tx("Time", "الوقت")}</th>
                <th className="w-[110px] !text-end">{t("tr.duration")}</th>
                <th className="w-[160px]">{t("tr.stops")}</th>
                <th className="w-[150px]">{t("tr.events")}</th>
              </tr>
            </thead>
            <tbody>
              {loading && !data ? <SkRows rows={8} cols={[90, 220, 90, 60, 120, 80]} /> : data?.rows.map((r) => <Row key={r.ref} r={r} onOpen={() => router.push(tripHref(r.ref))} />)}
            </tbody>
          </table>
        </div>
      )}

      {data && <Pager page={q.page ?? 1} size={PAGE} total={data.total} onPage={(p) => setQ({ page: String(p) }, true)} />}
    </div>
  );
}

function Row({ r, onOpen }: { r: TripRow; onOpen: () => void }) {
  const { t, tx, lang } = useT();
  const delay = fmtDelta(r.start_delay_s, lang, t, 120);
  const plan = r.kind === "plan";
  const st = r.stops;
  const missedStops = !!st && st.total > 0 && st.served < st.total && r.status !== "live";
  return (
    <tr onClick={onOpen}>
      <td>
        <span className="flex items-center gap-1.5">
          {r.code ? (
            <Link href={tripHref(r.ref)} onClick={(e) => e.stopPropagation()} dir="ltr" className="main tnum hover:underline">{r.code}</Link>
          ) : (
            <span className="text-muted">{fmtDate(r.plan_date, lang, false)}</span>
          )}
          {r.reviewed_at && <span title={t("tr.reviewed")} aria-label={t("tr.reviewed")}><Ic n="check" size={14} className="text-accent" /></span>}
        </span>
        <span className="mt-1 flex flex-wrap items-center gap-1">
          <StatusPill status={r.status} />
          {r.is_test && <span className="chip chip-line">{t("tr.test")}</span>}
        </span>
      </td>
      <td className="max-w-0">
        <span className="flex min-w-0 items-center gap-2">
          <span className="h-[3px] w-3 shrink-0 rounded-full" style={{ background: r.route_color || "rgb(var(--faint))" }} aria-hidden />
          <bdi className="main truncate">{r.route_name ? routeName(r.route_name, r.shift_label) : "–"}</bdi>
        </span>
        <span className="sub mt-1 flex min-w-0 items-center gap-2 ps-5">
          <Bus n={r.vehicle_bus_number} />
          <bdi className="truncate">{r.driver_name ?? "–"}</bdi>
        </span>
      </td>
      <td className="whitespace-nowrap">
        {r.started_at ? (
          <>
            <span className="main tnum">
              {fmtTime(r.started_at, lang)}
              {" – "}
              {r.ended_at ? fmtTime(r.ended_at, lang) : r.status === "live" ? <span className="font-normal text-accent">{t("tr.ongoing")}</span> : "…"}
            </span>
            <span className="sub tnum">
              {r.sched_start && <>{t("tr.scheduled")} {fmtTime(r.sched_start, lang)}</>}
              {delay && delay.tone !== "ok" && <span className={cx("ms-1.5", delay.tone === "late" ? "text-warn" : "text-info")}>{delay.text}</span>}
            </span>
          </>
        ) : r.sched_start ? (
          <>
            <span className="tnum text-body">{fmtTime(r.sched_start, lang)}</span>
            <span className="sub">{t("tr.scheduled")}</span>
          </>
        ) : (
          "–"
        )}
      </td>
      <td className="num whitespace-nowrap">
        <span className="text-fg">{plan ? "–" : fmtDur(r.duration_s, lang)}</span>
        <span className="sub">{r.distance_km != null ? `${fmtNum(r.distance_km, lang)} ${t("tr.km")}` : ""}</span>
      </td>
      <td className="whitespace-nowrap">
        {st && st.total ? (
          <>
            <span className="flex items-center gap-2">
              <StopLine total={st.total} done={st.served} live={r.status === "live"} width={Math.min(96, 10 + st.total * 12)} label={`${st.served}/${st.total}`} />
              <span className={cx("text-[13px] tnum", missedStops ? "font-medium text-warn" : "text-body")}>{num(st.served, lang)}/{num(st.total, lang)}</span>
            </span>
            {st.on_time_pct != null && <span className={cx("sub", st.on_time_pct < 80 && "!text-warn")}>{tx(`${num(Math.round(st.on_time_pct), lang)}% on time`, `${num(Math.round(st.on_time_pct), lang)}٪ في الموعد`)}</span>}
          </>
        ) : (
          <span className="text-faint">–</span>
        )}
      </td>
      <td>
        <SeverityCounts c={r.events} />
        {r.ended_by && <span className={cx("sub", r.ended_by === "system" && "!text-warn")}>{t("tr.endedBy")}: {t(`tr.by.${r.ended_by}`)}</span>}
      </td>
    </tr>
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
