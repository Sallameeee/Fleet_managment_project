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
import { SeverityCounts, fmtDelta, fmtDur, fmtNum, dot } from "@/components/trips/ui";
import { Empty, PageHeader } from "@/components/ui";

const DAYS = [7, 30, 90, 180];

export default function ComparePage() {
  return (
    <Suspense fallback={null}>
      <CompareInner />
    </Suspense>
  );
}

function CompareInner() {
  const { t, tx, lang } = useT();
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
      <PageHeader back={{ href: "/manager/trips", label: t("tr.back") }} title={t("tr.cmp.title")} meta={t("tr.cmp.subtitle")} />
      <div className="-mt-3 flex flex-wrap items-center gap-2">
        <select value={routeId} onChange={(e) => set("route", e.target.value)} className={"field field-sm !w-auto min-w-[240px]" + (routeId ? " is-set" : "")}>
          <option value="">{t("tr.cmp.pick")}</option>
          {routes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
        <div className="seg">
          {DAYS.map((d) => (
            <button key={d} onClick={() => set("days", String(d))} aria-pressed={days === d}>
              {localizeDigits(String(d), lang)} {lang === "ar" ? "يومًا" : "days"}
            </button>
          ))}
        </div>
        {med != null && (
          <span className="ms-auto text-sm text-muted">{t("tr.cmp.median")}: <b className="text-fg">{fmtDur(med, lang)}</b></span>
        )}
      </div>

      {error && <div className="note note-bad">{error}</div>}
      {!routeId && (
        <Empty title={tx("Pick a route", "اختر مسارًا")}>
          {tx("Every trip on that route in one table: when it reached each stop, how long it took, and what happened.", "كل رحلات المسار في جدول واحد: متى وصلت كل رحلة إلى كل محطة، وكم استغرقت، وماذا حدث.")}
        </Empty>
      )}

      {routeId && data && (
        data.runs.length === 0 ? (
          <Empty title={t("tr.cmp.empty")} />
        ) : (
          <div className={"tbl-wrap " + (loading ? "opacity-60" : "")}>
            <table className="tbl">
              <thead>
                <tr>
                  <th className="text-start">{t("tr.code")}</th>
                  <th className="text-start">{t("tr.driver")}</th>
                  <th className="text-start">{t("tr.start")}</th>
                  <th className="text-end">{t("tr.duration")}</th>
                  <th className="text-end">{t("tr.distance")}</th>
                  <th className="text-end">{t("tr.topSpeed")}</th>
                  <th className="text-start">{t("tr.events")}</th>
                  {data.stops.map((s) => (
                    <th key={s.stop_id} className="max-w-[120px] text-end normal-case" title={s.name ?? ""}>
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
                    <tr key={r.id} className="border-b border-line last:border-0 hover:bg-hover">
                      <td className="whitespace-nowrap">
                        <Link href={tripHref(r.id)} dir="ltr" className="tnum text-[13px] font-semibold text-fg hover:text-accent">{r.code ?? "—"}</Link>
                        <span className="block text-[12px] text-muted">{fmtDate(r.started_at, lang, false)}</span>
                      </td>
                      <td className="max-w-[140px] truncate text-body">{r.driver_name ?? "—"}</td>
                      <td className="whitespace-nowrap tabular-nums">
                        {fmtTime(r.started_at, lang)}
                        {dd && dd.tone !== "ok" && <span className={"ms-1 text-[12px] " + (dd.tone === "late" ? "text-warn" : "text-info")}>{dd.text}</span>}
                      </td>
                      <td className={"whitespace-nowrap px-3 py-2.5 text-end tabular-nums " + (slow > 0.2 ? "text-warn" : slow < -0.2 ? "text-info" : "text-fg")} title={slow > 0.2 ? t("tr.cmp.slower") : slow < -0.2 ? t("tr.cmp.faster") : ""}>
                        {fmtDur(r.duration_s, lang)}
                      </td>
                      <td className="whitespace-nowrap text-end tabular-nums text-body">{r.distance_km != null ? fmtNum(r.distance_km, lang) : "—"}</td>
                      <td className="whitespace-nowrap text-end tabular-nums text-body">{r.top_speed_kmh != null ? fmtNum(r.top_speed_kmh, lang, 0) : "—"}</td>
                      <td className="whitespace-nowrap"><SeverityCounts c={r.events} showGreen={false} /></td>
                      {data.stops.map((s) => {
                        const c = r.cells[s.stop_id];
                        const missed = c && (c.status === "skipped" || (c.status === "passed" && s !== data.stops[data.stops.length - 1]));
                        return (
                          <td key={s.stop_id} className={"whitespace-nowrap px-3 py-2.5 text-end tabular-nums " + (missed ? "text-warn" : "text-body")}>
                            {c?.min_from_start != null ? localizeDigits(String(Math.round(c.min_from_start)), lang) : "—"}
                            {c?.vs_schedule_min != null && Math.abs(c.vs_schedule_min) >= 2 && (
                              <span className={"ms-1 text-[11.5px] " + (c.vs_schedule_min > 0 ? "text-warn" : "text-info")}>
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
            <p className="border-t border-line px-4 py-2 text-[12px] text-muted">{t("tr.cmp.minFromStart")}</p>
          </div>
        )
      )}

      {data && data.not_started.length > 0 && (
        <div className="note note-bad">
          <h2 className="mb-2 text-sm font-semibold text-bad">{t("tr.cmp.missed")}</h2>
          <ul className="flex flex-wrap gap-2">
            {data.not_started.map((m) => (
              <li key={m.assignment_id + m.plan_date}>
                <Link href={tripHref(m.ref)} className="btn btn-danger-line btn-sm">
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
