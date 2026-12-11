"use client";

// Demo trips: start a scenario now, watch what is driving, stop it, switch the
// daily trips on or off. One component for both callers: a demo organisation's
// admin (his own organisation) and the platform admin (every demo one).

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import Icon, { type IconName } from "@/classic/components/Icon";
import { fmtDateTime, fmtTime, localeFor, toDate } from "@/lib/time";
import { impersonateOrganization } from "@/lib/api";
import { startImpersonation } from "@/lib/manager";
import {
  DemoError,
  getDemo,
  setDemoSchedule,
  startDemoFleet,
  startDemoRun,
  stopDemoRun,
  type DemoCaller,
  type DemoOrg,
  type DemoOverview,
  type DemoRun,
} from "@/lib/demo";

const GROUPS: { key: string; icon: IconName; scenarios: string[] }[] = [
  { key: "plain", icon: "bus", scenarios: ["normal", "mixed_day"] },
  { key: "road", icon: "warning", scenarios: ["speeding_mild", "speeding_serious", "speeding_cap", "detour", "breakdown"] },
  { key: "time", icon: "clock", scenarios: ["late_start", "no_show", "early_departure", "missed_stop", "running_late"] },
  { key: "phone", icon: "phone", scenarios: ["network_gap", "app_closed", "location_off", "location_off_long"] },
];

export default function DemoConsole({ caller }: { caller: DemoCaller }) {
  const { t, lang } = useT();
  const [data, setData] = useState<DemoOverview | null>(null);
  const [orgId, setOrgId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await getDemo(caller));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caller]);

  useEffect(() => {
    load();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 10000);
    return () => clearInterval(id);
  }, [load]);

  const org = data?.organizations.find((o) => o.id === orgId) ?? data?.organizations[0] ?? null;

  return (
    <div className="mx-auto max-w-5xl pb-16">
      <header>
        <h1 className="text-[1.75rem] font-semibold leading-tight tracking-tight text-white">{t("demo.title")}</h1>
        <p className="mt-1 max-w-2xl text-[0.95rem] leading-relaxed text-slate-400">{t("demo.intro")}</p>
      </header>

      {error && (
        <div role="alert" className="mt-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>
      )}
      {!data && !error && <div className="mt-8 text-slate-500">{t("common.loading")}</div>}
      {data && !data.organizations.length && <p className="mt-8 text-slate-400">{t("demo.none")}</p>}
      {data && !data.worker.running && (
        <div role="status" className="mt-6 rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">{t("demo.workerOff")}</div>
      )}

      {data && data.organizations.length > 1 && (
        <div role="tablist" className="mt-6 flex flex-wrap gap-2">
          {data.organizations.map((o) => (
            <button
              key={o.id}
              role="tab"
              aria-selected={o.id === org?.id}
              onClick={() => setOrgId(o.id)}
              className={
                "rounded-lg border px-4 py-2 text-sm font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-brand " +
                (o.id === org?.id ? "border-brand bg-brand/10 text-white" : "border-ink-700 text-slate-300 hover:border-brand hover:text-white")
              }
            >
              <bdi>{o.name}</bdi>
              {o.running.length > 0 && <span className="ms-2 tabular-nums text-brand-sage">{new Intl.NumberFormat(localeFor(lang)).format(o.running.length)}</span>}
            </button>
          ))}
        </div>
      )}
      {org && data && <OrgPanel key={org.id} org={org} now={data.now} caller={caller} reload={load} />}
    </div>
  );
}

function OrgPanel({ org, now, caller, reload }: { org: DemoOrg; now: string; caller: DemoCaller; reload: () => Promise<void> }) {
  const { t, lang } = useT();
  const [route, setRoute] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const n = useMemo(() => new Intl.NumberFormat(localeFor(lang)), [lang]);
  const picked = org.routes.find((r) => r.id === route) ?? null;

  async function act(key: string, fn: () => Promise<unknown>) {
    setBusy(key);
    setProblem(null);
    try {
      await fn();
      await reload();
    } catch (e) {
      const k = e instanceof DemoError && e.code ? `demo.e.${e.code}` : "";
      const text = k ? t(k) : "";
      setProblem(text && text !== k ? text : e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mt-6 space-y-10">
      <section className="grid gap-4 md:grid-cols-2">
        <div className="flex flex-col justify-between gap-4 rounded-xl border border-ink-800 p-4">
          <p className="text-sm leading-relaxed text-slate-400">{t("demo.fleetHelp")}</p>
          <div className="flex flex-wrap gap-2">
            <button
              disabled={!!busy}
              onClick={() => act("fleet", () => startDemoFleet(caller, org.id))}
              className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-brand-sage focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-sage/60 disabled:opacity-60"
            >
              {busy === "fleet" ? t("demo.starting") : t("demo.fleet")}
            </button>
            {caller === "admin" && (
              <button
                disabled={!!busy}
                onClick={() =>
                  act("open", async () => {
                    const r = await impersonateOrganization(org.id);
                    startImpersonation(r.access_token, r.impersonation);
                    window.location.assign("/manager/today");
                  })
                }
                className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-200 transition-colors hover:border-brand hover:text-white disabled:opacity-60"
              >
                {t("demo.open")}
              </button>
            )}
          </div>
        </div>
        <div className="flex items-start justify-between gap-4 rounded-xl border border-ink-800 p-4">
          <div>
            <h2 className="font-medium text-white">{t("demo.schedule")}</h2>
            <p className="mt-1 text-sm leading-relaxed text-slate-400">{t("demo.scheduleHelp")}</p>
          </div>
          <button
            role="switch"
            aria-checked={org.schedule_enabled}
            aria-label={t("demo.schedule")}
            disabled={!!busy}
            onClick={() => {
              if (org.schedule_enabled && !window.confirm(t("demo.scheduleOffAsk"))) return;
              act("schedule", () => setDemoSchedule(caller, org.id, !org.schedule_enabled));
            }}
            className="flex shrink-0 items-center gap-2 text-sm text-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:opacity-60"
          >
            <span>{org.schedule_enabled ? t("demo.on") : t("demo.off")}</span>
            <span className={"flex h-6 w-11 items-center rounded-full p-0.5 transition-colors " + (org.schedule_enabled ? "justify-end bg-brand" : "justify-start bg-ink-700")}>
              <span className="h-5 w-5 rounded-full bg-white" />
            </span>
          </button>
        </div>
      </section>

      {problem && <div role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{problem}</div>}

      <section>
        <h2 className="text-lg font-medium text-white">{t("demo.running")}</h2>
        {org.running.length === 0 ? (
          <p className="mt-3 rounded-xl border border-dashed border-ink-700 px-4 py-6 text-sm text-slate-400">{t("demo.runningNone")}</p>
        ) : (
          <ul className="mt-3 divide-y divide-ink-800 rounded-xl border border-ink-800">
            {org.running.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
                <div className="min-w-0 flex-1 basis-64">
                  <div className="font-medium text-white">{t(`demo.s.${r.scenario}`)}</div>
                  <div className="mt-0.5 text-sm text-slate-400">
                    <RunWho r={r} />
                  </div>
                </div>
                <div className="basis-48 text-sm tabular-nums text-slate-300">
                  <RunState r={r} now={now} n={n} />
                </div>
                <div className="flex items-center gap-2">
                  <TripLink r={r} caller={caller} />
                  <button
                    disabled={!!busy || r.stop_requested}
                    onClick={() => {
                      if (window.confirm(t("demo.stopAsk"))) act(r.id, () => stopDemoRun(caller, r.id));
                    }}
                    className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-300 transition-colors hover:border-red-500/60 hover:text-red-300 disabled:opacity-50"
                  >
                    {t("demo.stop")}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 className="text-lg font-medium text-white">{t("demo.startOne")}</h2>
          <label className="flex items-center gap-2 text-sm text-slate-400">
            {t("demo.route")}
            <select
              value={route}
              onChange={(e) => setRoute(e.target.value)}
              className="max-w-[18rem] rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              <option value="">{t("demo.routeAuto")}</option>
              {org.routes.map((r) => (
                <option key={r.id} value={r.id}>{r.name}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="mt-4 grid gap-x-8 gap-y-6 md:grid-cols-2">
          {GROUPS.map((g) => (
            <div key={g.key}>
              <h3 className="flex items-center gap-2 text-sm font-medium text-slate-300">
                <Icon name={g.icon} className="text-brand-sage" /> {t(`demo.grp.${g.key}`)}
              </h3>
              <ul className="mt-2 divide-y divide-ink-800 border-y border-ink-800">
                {g.scenarios.map((s) => {
                  const ok = !picked || picked.scenarios.includes(s);
                  return (
                    <li key={s} className="flex items-center justify-between gap-4 py-3">
                      <div className="min-w-0">
                        <div className={ok ? "text-slate-100" : "text-slate-500"}>{t(`demo.s.${s}`)}</div>
                        <div className="mt-0.5 text-sm leading-relaxed text-slate-500">{ok ? t(`demo.h.${s}`) : t("demo.notOnRoute")}</div>
                      </div>
                      <button
                        disabled={!!busy || !ok}
                        onClick={() => act(s, () => startDemoRun(caller, org.id, s, route || null))}
                        aria-label={`${t("demo.start")}: ${t(`demo.s.${s}`)}`}
                        className="shrink-0 rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-200 transition-colors hover:border-brand hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand disabled:opacity-40"
                      >
                        {busy === s ? t("demo.starting") : t("demo.start")}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      </section>

      {org.next.length > 0 && <RunTable title={t("demo.next")} rows={org.next} org={org} caller={caller} n={n} now={now} />}
      {org.recent.length > 0 && <RunTable title={t("demo.recent")} rows={org.recent} org={org} caller={caller} n={n} now={now} />}
    </div>
  );
}

function RunWho({ r }: { r: DemoRun }) {
  const { lang } = useT();
  const sep = lang === "ar" ? "، " : " · ";
  const parts = [r.route_name, r.bus_number, r.driver_name].filter(Boolean) as string[];
  return (
    <>
      {parts.map((p, i) => (
        <span key={i}>
          {i > 0 && sep}
          <bdi>{p}</bdi>
        </span>
      ))}
    </>
  );
}

function TripLink({ r, caller }: { r: DemoRun; caller: DemoCaller }) {
  if (!r.trip_number) return null;
  if (caller === "admin" || !r.trip_id) return <span dir="ltr" className="text-sm text-slate-400">{r.trip_number}</span>;
  return (
    <Link href={`/manager/trips/${r.trip_id}`} dir="ltr" className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-brand-sage transition-colors hover:border-brand hover:text-white">
      {r.trip_number}
    </Link>
  );
}

function RunState({ r, now, n }: { r: DemoRun; now: string; n: Intl.NumberFormat }) {
  const { t, lang } = useT();
  const put = (k: string, v: number) => t(k).replace("{n}", n.format(v));
  if (r.status === "done") return <>{t("demo.st.done")}</>;
  if (r.status === "stopped") return <>{t("demo.st.stopped")}</>;
  if (r.status === "failed") return <span title={r.error ?? undefined} className="text-red-300">{t("demo.st.failed")}</span>;
  if (r.stop_requested) return <>{t("demo.st.stopping")}</>;
  const start = toDate(r.scheduled_start)?.getTime() ?? 0;
  const mins = Math.round((new Date(now).getTime() - start) / 60000);
  if (r.source === "schedule" && r.status === "queued") return <>{fmtDateTime(r.scheduled_start, lang)}</>;
  if (!r.trip_id) {
    if (mins > 0) return <span className="text-amber-200">{put("demo.st.overdue", mins)}</span>;
    return <>{r.status === "queued" ? t("demo.st.queued") : put("demo.st.waiting", Math.max(1, -mins))}</>;
  }
  if (mins < 0) return <>{put("demo.st.waiting", -mins)}</>;
  return (
    <>
      {put("demo.st.driving", mins)}
      {(r.phone.waiting ?? 0) > 8 && <span className="mt-0.5 block text-xs text-amber-200">{put("demo.st.holding", r.phone.waiting ?? 0)}</span>}
    </>
  );
}

function RunTable({ title, rows, org, caller, n, now }: { title: string; rows: DemoRun[]; org: DemoOrg; caller: DemoCaller; n: Intl.NumberFormat; now: string }) {
  const { t, lang } = useT();
  const person = org.module === "school" ? "demo.col.person.school" : "demo.col.person.uni";
  return (
    <section>
      <h2 className="text-lg font-medium text-white">{title}</h2>
      <div className="mt-3 overflow-x-auto rounded-xl border border-ink-800">
        <table className="w-full min-w-[46rem] text-sm">
          <thead className="text-start text-xs text-slate-500">
            <tr>
              {["demo.col.time", "demo.col.story", "demo.col.route", "demo.col.bus", person, "demo.col.state", "demo.col.trip"].map((k) => (
                <th key={k} className="px-4 py-2.5 text-start font-medium">{t(k)}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-ink-800 text-slate-300">
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="whitespace-nowrap px-4 py-2.5 tabular-nums">{r.status === "queued" ? fmtDateTime(r.scheduled_start, lang, { alwaysDate: true }) : `${fmtDateTime(r.scheduled_start, lang)}`}</td>
                <td className="px-4 py-2.5 text-slate-100">{t(`demo.s.${r.scenario}`)}</td>
                <td className="px-4 py-2.5"><bdi>{r.route_name ?? "—"}</bdi></td>
                <td className="px-4 py-2.5" dir="ltr">{r.bus_number ?? "—"}</td>
                <td className="px-4 py-2.5"><bdi>{r.driver_name ?? "—"}</bdi></td>
                <td className="whitespace-nowrap px-4 py-2.5">
                  {r.status === "queued" ? fmtTime(r.due_at, lang) : <RunState r={r} now={now} n={n} />}
                </td>
                <td className="px-4 py-2.5"><TripLink r={r} caller={caller} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
