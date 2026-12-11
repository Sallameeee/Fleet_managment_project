"use client";

// Compare runs of one route: run after run, when each stop was reached (minutes
// from the start), how long the run took against the route's usual time, the
// start delay and what happened. Scheduled runs that did not start are listed
// under the table.

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { listRoutes, type ManagerRoute } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { fmtDate, fmtTime, localizeDigits } from "@/lib/time";
import { compareRuns, tripHref, type CompareResult } from "@/lib/trips";
import { SeverityCounts, fmtDelta, fmtDur, fmtNum, dot } from "@/classic/components/trips/ui";

const DAYS = [7, 30, 90, 180];

export default function ComparePage() {
  return (
    <Suspense fallback={null}>
      <CompareInner />
    </Suspense>
  );
}

function CompareInner() {
  const { t, lang } = useT();
  const sp = useSearchParams();
  const router = useRouter();
  const routeId = sp.get("route") ?? "";
  const days = Number(sp.get("days") || 30);
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [data, setData] = useState<CompareResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listRoutes().then(setRoutes).catch(() => {});
  }, []);
  useEffect(() => {
    if (!routeId) return;
    setLoading(true);
    compareRuns(routeId, days)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, [routeId, days]);

  const set = (k: string, v: string) => {
    const p = new URLSearchParams(sp.toString());
    p.set(k, v);
    router.replace(`/manager/trips/compare?${p}`);
  };
  const med = data?.median_duration_s ?? null;

  return (
    <div className="space-y-5">
      <Link href="/manager/trips" className="inline-flex items-center gap-1 text-sm text-slate-400 hover:text-white">
        <span aria-hidden className="rtl:rotate-180">←</span> {t("tr.back")}
      </Link>
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("tr.cmp.title")}</h1>
        <p className="mt-1 text-sm text-slate-400">{t("tr.cmp.subtitle")}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select value={routeId} onChange={(e) => set("route", e.target.value)} className="min-w-[220px] rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm text-slate-100 focus:border-brand focus:outline-none">
          <option value="">{t("tr.cmp.pick")}</option>
          {routes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
        <div className="inline-flex rounded-lg border border-ink-700 p-0.5">
          {DAYS.map((d) => (
            <button key={d} onClick={() => set("days", String(d))} className={"rounded-md px-3 py-1.5 text-xs font-medium " + (days === d ? "bg-brand text-white" : "text-slate-400 hover:text-white")}>
              {localizeDigits(String(d), lang)} {lang === "ar" ? "يومًا" : "days"}
            </button>
          ))}
        </div>
        {med != null && (
          <span className="ms-auto text-sm text-slate-400">{t("tr.cmp.median")}: <b className="text-white">{fmtDur(med, lang)}</b></span>
        )}
      </div>

      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}

      {routeId && data && (
        data.runs.length === 0 ? (
          <p className="rounded-xl border border-ink-800 bg-ink-900/40 px-4 py-10 text-center text-sm text-slate-500">{t("tr.cmp.empty")}</p>
        ) : (
          <div className={"table-scroll overflow-x-auto rounded-xl border border-ink-800 bg-ink-900/40 " + (loading ? "opacity-60" : "")}>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-ink-800 text-[11px] uppercase tracking-wider text-slate-500">
                  <th className="px-4 py-2.5 text-start font-medium">{t("tr.code")}</th>
                  <th className="px-3 py-2.5 text-start font-medium">{t("tr.driver")}</th>
                  <th className="px-3 py-2.5 text-start font-medium">{t("tr.start")}</th>
                  <th className="px-3 py-2.5 text-end font-medium">{t("tr.duration")}</th>
                  <th className="px-3 py-2.5 text-end font-medium">{t("tr.distance")}</th>
                  <th className="px-3 py-2.5 text-end font-medium">{t("tr.topSpeed")}</th>
                  <th className="px-3 py-2.5 text-start font-medium">{t("tr.events")}</th>
                  {data.stops.map((s) => (
                    <th key={s.stop_id} className="max-w-[120px] px-3 py-2.5 text-end font-medium normal-case tracking-normal" title={s.name ?? ""}>
                      <span className="block truncate">{s.order != null ? `${localizeDigits(String(s.order), lang)}. ` : ""}{s.name}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.runs.map((r) => {
                  const dd = fmtDelta(r.start_delay_s, lang, t, 120);
                  const slow = med && r.duration_s ? (r.duration_s - med) / med : 0;
                  return (
                    <tr key={r.id} className="border-b border-ink-800/60 last:border-0 hover:bg-ink-800/30">
                      <td className="whitespace-nowrap px-4 py-2.5">
                        <Link href={tripHref(r.id)} dir="ltr" className="font-mono text-[13px] font-semibold text-white hover:text-brand-sage">{r.code ?? "—"}</Link>
                        <span className="block text-[11px] text-slate-500">{fmtDate(r.started_at, lang, false)}</span>
                      </td>
                      <td className="max-w-[140px] truncate px-3 py-2.5 text-slate-300">{r.driver_name ?? "—"}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 tabular-nums">
                        {fmtTime(r.started_at, lang)}
                        {dd && dd.tone !== "ok" && <span className={"ms-1 text-[11px] " + (dd.tone === "late" ? "text-amber-300" : "text-sky-300")}>{dd.text}</span>}
                      </td>
                      <td className={"whitespace-nowrap px-3 py-2.5 text-end tabular-nums " + (slow > 0.2 ? "text-amber-300" : slow < -0.2 ? "text-sky-300" : "text-slate-200")} title={slow > 0.2 ? t("tr.cmp.slower") : slow < -0.2 ? t("tr.cmp.faster") : ""}>
                        {fmtDur(r.duration_s, lang)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-end tabular-nums text-slate-300">{r.distance_km != null ? fmtNum(r.distance_km, lang) : "—"}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-end tabular-nums text-slate-300">{r.top_speed_kmh != null ? fmtNum(r.top_speed_kmh, lang, 0) : "—"}</td>
                      <td className="whitespace-nowrap px-3 py-2.5"><SeverityCounts c={r.events} showGreen={false} /></td>
                      {data.stops.map((s) => {
                        const c = r.cells[s.stop_id];
                        const missed = c && (c.status === "skipped" || (c.status === "passed" && s !== data.stops[data.stops.length - 1]));
                        return (
                          <td key={s.stop_id} className={"whitespace-nowrap px-3 py-2.5 text-end tabular-nums " + (missed ? "text-amber-300" : "text-slate-300")}>
                            {c?.min_from_start != null ? localizeDigits(String(Math.round(c.min_from_start)), lang) : "—"}
                            {c?.vs_schedule_min != null && Math.abs(c.vs_schedule_min) >= 2 && (
                              <span className={"ms-1 text-[10px] " + (c.vs_schedule_min > 0 ? "text-amber-300" : "text-sky-300")}>
                                {c.vs_schedule_min > 0 ? "+" : "−"}{localizeDigits(String(Math.abs(Math.round(c.vs_schedule_min))), lang)}
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <p className="border-t border-ink-800 px-4 py-2 text-[11px] text-slate-500">{t("tr.cmp.minFromStart")}</p>
          </div>
        )
      )}

      {data && data.not_started.length > 0 && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/[0.05] p-4">
          <h2 className="mb-2 text-sm font-semibold text-red-100">{t("tr.cmp.missed")}</h2>
          <ul className="flex flex-wrap gap-2">
            {data.not_started.map((m) => (
              <li key={m.assignment_id + m.plan_date}>
                <Link href={tripHref(m.ref)} className="rounded-md border border-red-500/30 px-2 py-1 text-xs text-red-200 hover:bg-red-500/10">
                  {fmtDate(m.plan_date, lang)}{m.driver_name ? `${dot(lang)}${m.driver_name}` : ""}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
