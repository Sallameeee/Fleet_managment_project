"use client";

import { useRouter } from "next/navigation";
import { cachedManagerProfile, managerMe } from "@/lib/manager";
import { TRIPS_ON, firstManagerPage } from "@/lib/managerNav";
import { useEffect, useState } from "react";
import EvaluationHighlight from "@/components/EvaluationHighlight";
import { getDashboardSummary, type DashboardSummary } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { alertText, alertLabel } from "@/lib/alertText";
import { fmtDateTime } from "@/lib/time";

function Card({ label, value, accent }: { label: string; value: number; accent?: string }) {
  return (
    <div className="border-t border-line pt-4">
      <div className="text-sm text-muted">{label}</div>
      <div className={`mt-1 text-3xl font-semibold ${accent ?? "text-fg"}`}>{value}</div>
    </div>
  );
}

function ManagerDashboardPage() {
  const { t, lang } = useT();
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getDashboardSummary()
      .then((d) => {
        if (active) setData(d);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : t("common.loadFailed"));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading) return <div className="text-muted">{t("common.loading")}</div>;
  if (error)
    return (
      <div className="note note-bad">
        {error}
      </div>
    );
  if (!data) return null;

  const d = data.drivers;
  const top = data.top_driver;

  return (
    <div className="space-y-6">
      <h1 className="t-page">{t("nav.dashboard")}</h1>

      {/* Driver count cards */}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Card label={t("summary.totalDrivers")} value={d.total} />
        <Card label={t("summary.online")} value={d.online} accent="text-accent" />
        <Card label={t("summary.offline")} value={d.offline} accent="text-body" />
        <Card label={t("summary.workingNow")} value={d.working_now} accent="text-accent" />
      </div>

      <EvaluationHighlight />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        {/* Top driver this month */}
        <div className="border-t border-line pt-4">
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted">
            {t("summary.topDriver")}
          </h2>
          {top ? (
            <div>
              <div className="t-sec">{top.name ?? "—"}</div>
              <dl className="mt-3 space-y-1.5 text-sm">
                <Row k={t("summary.actualKm")} v={top.actual_km.toFixed(2)} />
                <Row k={t("summary.trips")} v={String(top.trips)} />
                <Row k={t("summary.score")} v={top.score === null ? "—" : String(top.score)} />
              </dl>
            </div>
          ) : (
            <div className="text-sm text-muted">{t("summary.noTripsMonth")}</div>
          )}
        </div>

        {/* Live alerts feed */}
        <div className="border-t border-line pt-4 lg:col-span-2">
          <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted">
            {t("summary.liveAlerts")}
          </h2>
          {data.alerts.length === 0 ? (
            <div className="text-sm text-muted">{t("alerts.noAlerts")}</div>
          ) : (
            <ul className="divide-y divide-line">
              {data.alerts.map((a) => (
                <li key={a.id} className="flex items-start justify-between gap-3 py-2.5 text-sm">
                  <div>
                    <span className="me-2 inline-flex rounded-full border border-warn-line bg-warn-soft px-2 py-0.5 text-xs text-warn">
                      {alertLabel(t, lang, a.type)}
                    </span>
                    <span className="text-body">{alertText(lang, a.type, a.detail, a.detail_ar)}</span>
                    {a.driver_name && <span className="text-muted"> · {a.driver_name}</span>}
                  </div>
                  <span className="shrink-0 text-xs text-muted">
                    {a.occurred_at ? fmtDateTime(a.occurred_at, lang) : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between">
      <dt className="text-muted">{k}</dt>
      <dd className="text-fg">{v}</dd>
    </div>
  );
}

// The Overview page was folded into the new menu: its live figures are on Today,
// the evaluation highlight on Driver evaluation and the live feed on Alerts.
// /manager now opens the first page this person may use (flag off: the old page).
export default function ManagerHome() {
  const router = useRouter();
  useEffect(() => {
    if (!TRIPS_ON) return;
    const c = cachedManagerProfile();
    if (c) router.replace(firstManagerPage(c));
    else managerMe().then((p) => router.replace(firstManagerPage(p))).catch(() => router.replace("/manager/today"));
  }, [router]);
  return TRIPS_ON ? null : <ManagerDashboardPage />;
}
