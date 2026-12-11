"use client";

import { useCallback, useEffect, useState } from "react";
import { getPerformance, type PerfTrip, type PerfSupervisor } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";

/** The School trip log that used to be the Performance page (persisted
 *  trip_performance rows: on-time stops, late stops, speeding, off-route),
 *  kept as a tab of the driver evaluation. */
export default function PerformanceLog() {
  const { t } = useT();
  const isSchool = useIsSchool();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [trips, setTrips] = useState<PerfTrip[]>([]);
  const [supervisors, setSupervisors] = useState<PerfSupervisor[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await getPerformance(from || undefined, to || undefined);
      setTrips(d.trips);
      setSupervisors(d.supervisors);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to]);

  useEffect(() => {
    if (isSchool) load();
  }, [isSchool, load]);

  if (!isSchool) return null;

  return (
    <div>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm text-muted">{loading ? t("common.loading") : t("perf.subtitle")}</p>
        </div>
        <div className="flex items-end gap-2">
          <label className="text-xs text-muted">
            <span className="mb-1 block">{t("perf.date")}</span>
            <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="field field-sm" />
          </label>
          <span className="pb-2 text-muted">→</span>
          <label className="text-xs text-muted">
            <span className="mb-1 block">&nbsp;</span>
            <input type="date" value={to} onChange={(e) => setTo(e.target.value)} className="field field-sm" />
          </label>
          <button onClick={load} className="btn btn-line">{t("common.reload")}</button>
        </div>
      </div>

      {error && <div className="note note-bad mb-4">{error}</div>}

      {!loading && trips.length === 0 && !error ? (
        <div className="py-10 text-[13.5px] text-center text-muted">{t("perf.none")}</div>
      ) : (
        <>
          {/* Per-supervisor summary */}
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted">{t("perf.supervisors")}</h2>
          <div className="mb-8 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {supervisors.map((s) => (
              <div key={s.driver_id ?? s.name} className="border-t border-line pt-4">
                <div className="flex items-center justify-between">
                  <span className="truncate font-semibold text-fg">{s.name ?? "—"}</span>
                  <span className="text-xs text-muted">{s.trips} {t("perf.trips")}</span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 text-sm">
                  <Stat label={t("perf.onTimePct")} value={s.on_time_pct == null ? "—" : `${s.on_time_pct}%`} tone={s.on_time_pct == null ? "muted" : s.on_time_pct >= 85 ? "good" : s.on_time_pct >= 60 ? "warn" : "bad"} />
                  <Stat label={t("perf.late")} value={String(s.stops_late)} tone={s.stops_late === 0 ? "good" : "warn"} />
                  <Stat label={t("perf.speeding")} value={String(s.speeding)} tone={s.speeding === 0 ? "good" : "bad"} />
                  <Stat label={t("perf.offRoute")} value={String(s.off_route)} tone={s.off_route === 0 ? "good" : "bad"} />
                </div>
              </div>
            ))}
          </div>

          {/* Per-trip table */}
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted">{t("perf.tripsTitle")}</h2>
          <div className="tbl-wrap">
            <table className="tbl min-w-[760px]">
              <thead>
                <tr>
                  <th>{t("perf.date")}</th>
                  <th>{t("perf.supervisor")}</th>
                  <th>{t("perf.route")}</th>
                  <th className="text-center">{t("perf.onTimePct")}</th>
                  <th className="text-center">{t("perf.late")}</th>
                  <th className="text-center">{t("perf.speeding")}</th>
                  <th className="text-center">{t("perf.offRoute")}</th>
                  <th className="text-center">{t("perf.avgDelay")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {trips.map((tr) => {
                  const pct = tr.stops_total ? Math.round((100 * tr.stops_on_time) / tr.stops_total) : null;
                  return (
                    <tr key={tr.trip_id} className="hover:bg-hover">
                      <td className="text-body">{tr.trip_date ?? "—"}</td>
                      <td className="text-fg">{tr.driver_name ?? "—"}</td>
                      <td className="text-muted">{tr.route_name ?? "—"}</td>
                      <td className="text-center">{pct == null ? "—" : <span className={pct >= 85 ? "text-accent" : pct >= 60 ? "text-warn" : "text-bad"}>{pct}%</span>}</td>
                      <td className={"px-4 py-3 text-center " + (tr.stops_late ? "text-warn" : "text-muted")}>{tr.stops_late}</td>
                      <td className={"px-4 py-3 text-center " + (tr.speeding_count ? "text-bad" : "text-muted")}>{tr.speeding_count}</td>
                      <td className={"px-4 py-3 text-center " + (tr.off_route_count ? "text-bad" : "text-muted")}>{tr.off_route_count}</td>
                      <td className="text-center text-body">{tr.avg_delay_min == null ? "—" : `${tr.avg_delay_min} ${t("perf.min")}`}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone: "good" | "warn" | "bad" | "muted" }) {
  const color = tone === "good" ? "text-accent" : tone === "warn" ? "text-warn" : tone === "bad" ? "text-bad" : "text-muted";
  return (
    <div className="rounded-[6px] bg-sunken px-3 py-2">
      <div className="text-[12px] uppercase tracking-wide text-muted">{label}</div>
      <div className={"mt-0.5 text-lg font-bold " + color}>{value}</div>
    </div>
  );
}
