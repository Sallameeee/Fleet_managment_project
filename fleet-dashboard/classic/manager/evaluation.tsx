"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import Stars, { Trend } from "@/classic/components/Stars";
import { useT } from "@/lib/i18n";
import { cachedManagerProfile, canAccess } from "@/lib/manager";
import { bi, getOverview, nf, weekRange, type Kind, type Overview, type RankRow } from "@/lib/scoring";
import PerformanceLog from "@/classic/manager/evaluation-log";

// DRIVER EVALUATION — one question per screen: who is driving well, who needs
// attention, and why (one plain sentence each). Numbers and the full breakdown
// live one click away, on the person's page.

type Tab = Kind | "log";

export default function EvaluationPage() {
  const { t, lang } = useT();
  const [tab, setTab] = useState<Tab | null>(null);
  const [week, setWeek] = useState<string>("");
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const profile = cachedManagerProfile();
  const canSettings = profile ? canAccess(profile, "manage_settings") : false;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const kind = tab && tab !== "log" ? tab : undefined;
      const d = await getOverview(kind, week || undefined);
      setData(d);
      if (!tab) setTab(d.kind);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab === "log" ? null : tab, week]);

  useEffect(() => {
    load();
  }, [load]);

  const rated = useMemo(() => (data?.rows ?? []).filter((r) => r.status === "rated"), [data]);
  const pending = useMemo(() => (data?.rows ?? []).filter((r) => r.status !== "rated"), [data]);
  const f = nf(lang);
  const kindLabel = (k: Kind) => t(`ev.kind.${k}`);
  const isSchool = data?.module === "school";

  return (
    <div className="mx-auto max-w-4xl pb-16">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 className="text-[1.75rem] font-semibold leading-tight tracking-tight text-white">{t("ev.title")}</h1>
          <p className="mt-1 max-w-xl text-[0.95rem] text-slate-400">{t(isSchool ? "ev.subtitleSchool" : "ev.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {data && data.weeks.length > 0 && (
            <select
              value={week || data.week}
              onChange={(e) => setWeek(e.target.value)}
              aria-label={t("ev.week")}
              className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              {Array.from(new Set([data.week, ...data.weeks])).map((w) => (
                <option key={w} value={w}>
                  {weekRange(w, lang)}
                </option>
              ))}
            </select>
          )}
          <Link
            href={`/manager/evaluation/report${week ? `?week=${week}` : ""}`}
            className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-200 hover:border-brand hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            {t("ev.weeklyReport")}
          </Link>
          {canSettings && (
            <Link
              href="/manager/evaluation/settings"
              className="rounded-lg border border-ink-700 px-3 py-1.5 text-sm text-slate-200 hover:border-brand hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              {t("ev.settings")}
            </Link>
          )}
        </div>
      </header>

      {data && (data.kinds.length > 1 || isSchool) && (
        <div role="tablist" className="mt-6 flex gap-1 border-b border-ink-800">
          {[...data.kinds, ...(isSchool ? (["log"] as const) : [])].map((k) => (
            <button
              key={k}
              role="tab"
              aria-selected={tab === k}
              onClick={() => setTab(k as Tab)}
              className={`-mb-px border-b-2 px-3 py-2 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
                tab === k ? "border-brand font-medium text-white" : "border-transparent text-slate-400 hover:text-white"
              }`}
            >
              {k === "log" ? t("ev.tripLog") : kindLabel(k as Kind)}
            </button>
          ))}
        </div>
      )}

      {error && (
        <div role="alert" className="mt-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}

      {tab === "log" ? (
        <div className="mt-6">
          <PerformanceLog />
        </div>
      ) : (
        <>
          {data && (
            <p className="mt-6 text-[0.95rem] leading-relaxed text-slate-300">
              {summaryLine(data, rated, pending, t, lang)}
            </p>
          )}

          {loading && !data && <p className="mt-10 text-sm text-slate-500">{t("common.loading")}</p>}

          {data && rated.length > 0 && (
            <ol className="mt-5 divide-y divide-ink-800 border-y border-ink-800" aria-label={t("ev.ranking")}>
              {rated.map((r) => (
                <RankItem key={r.id} r={r} lang={lang} t={t} week={week || data.week} />
              ))}
            </ol>
          )}

          {data && rated.length === 0 && !loading && (
            <div className="mt-6 rounded-xl border border-ink-800 px-5 py-8 text-[0.95rem] text-slate-400">
              <p className="font-medium text-slate-200">{t("ev.emptyTitle")}</p>
              <p className="mt-1">{t("ev.emptyBody").replace("{n}", f.format(data.min_trips))}</p>
            </div>
          )}

          {pending.length > 0 && (
            <section className="mt-10">
              <h2 className="text-base font-semibold text-white">{t("ev.pendingTitle")}</h2>
              <p className="mt-1 text-sm text-slate-400">{t("ev.pendingBody").replace("{n}", f.format(data?.min_trips ?? 5))}</p>
              <ul className="mt-3 divide-y divide-ink-800 border-y border-ink-800">
                {pending.map((r) => (
                  <li key={r.id}>
                    <Link
                      href={`/manager/evaluation/person?kind=${r.kind}&id=${r.id}${week ? `&week=${week}` : ""}`}
                      className="flex items-center justify-between gap-4 px-1 py-3 hover:bg-ink-900/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
                    >
                      <span className="min-w-0 truncate text-slate-200">{r.name}</span>
                      <span className="shrink-0 text-sm text-slate-400">
                        <Progress done={r.trips} of={r.min_trips ?? data?.min_trips ?? 5} />
                        <span className="ms-2">{bi(r.headline, lang)}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {data?.computed_at && (
            <p className="mt-8 text-xs text-slate-500">
              {t("ev.updated")}{" "}
              {new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", {
                dateStyle: "medium",
                timeStyle: "short",
                timeZone: "Africa/Cairo",
              }).format(new Date(data.computed_at))}
              . {t("ev.howLink")}{" "}
              <Link href="/manager/evaluation/how" className="text-brand-sage underline-offset-2 hover:underline">
                {t("ev.how")}
              </Link>
            </p>
          )}
        </>
      )}
    </div>
  );
}

function summaryLine(d: Overview, rated: RankRow[], pending: RankRow[], t: (k: string) => string, lang: string): string {
  const f = nf(lang);
  if (rated.length === 0) return t("ev.sumNone").replace("{p}", f.format(pending.length));
  const best = rated[0];
  const attention = rated.filter((r) => (r.stars ?? 5) <= 3 || (r.trend_delta ?? 0) <= -5 || r.cap).length;
  let s = t("ev.sumRated").replace("{r}", f.format(rated.length)).replace("{best}", `⁨${best.name}⁩`);
  if (attention) s += " " + t("ev.sumAttention").replace("{a}", f.format(attention));
  if (pending.length) s += " " + t("ev.sumPending").replace("{p}", f.format(pending.length));
  return s;
}

function Progress({ done, of }: { done: number; of: number }) {
  const pct = Math.min(100, Math.round((100 * done) / Math.max(1, of)));
  return (
    <span className="inline-block h-1.5 w-16 overflow-hidden rounded-full bg-ink-800 align-middle" aria-hidden>
      <span className="block h-full rounded-full bg-slate-400" style={{ width: `${pct}%` }} />
    </span>
  );
}

function RankItem({ r, lang, t, week }: { r: RankRow; lang: string; t: (k: string) => string; week: string }) {
  const f = nf(lang);
  const attention = (r.stars ?? 5) <= 3 || (r.trend_delta ?? 0) <= -5 || !!r.cap;
  return (
    <li>
      <Link
        href={`/manager/evaluation/person?kind=${r.kind}&id=${r.id}&week=${week}`}
        className="group grid grid-cols-[2rem_1fr_auto] items-start gap-x-3 px-1 py-4 hover:bg-ink-900/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand sm:grid-cols-[2.5rem_1fr_auto_auto] sm:gap-x-5"
      >
        <span className="pt-0.5 text-lg font-semibold tabular-nums text-slate-500">{f.format(r.rank ?? 0)}</span>
        <span className="min-w-0">
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="truncate text-[1.05rem] font-medium text-white">{r.name}</span>
            <Stars value={r.stars} label={`${f.format(r.stars ?? 0)} ${t("ev.of5")}`} />
          </span>
          <span className={`mt-1 block text-[0.95rem] leading-snug ${attention ? "text-amber-500" : "text-slate-300"}`}>
            {bi(r.headline, lang)}
          </span>
        </span>
        <span className="text-end">
          <span className="block text-2xl font-semibold tabular-nums leading-none text-white">{f.format(Math.round(r.score ?? 0))}</span>
          <span className="mt-1 block text-xs text-slate-500">
            {f.format(r.trips)} {t("ev.trips")}
          </span>
        </span>
        <span className="col-start-3 row-start-2 mt-1 text-end sm:col-start-auto sm:row-start-auto sm:mt-0 sm:w-14 sm:pt-1">
          <Trend trend={r.trend} delta={r.trend_delta} lang={lang} />
        </span>
      </Link>
    </li>
  );
}
