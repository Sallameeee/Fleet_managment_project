"use client";

import { TRIPS_ON } from "@/lib/managerNav";
import { tripHref } from "@/lib/trips";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  canAccess,
  cachedManagerProfile,
  ForbiddenError,
  getToday,
  type TodayData,
  type TodayGroup,
  type TodayRow,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import Icon from "@/classic/components/Icon";
import EvaluationHighlight from "@/classic/components/EvaluationHighlight";
import { fmt } from "@/classic/components/PhoneReadiness";

// Same cadence as the other live pages (Buses today): a manager glancing at the
// screen sees a trip start, finish or need attention within ~20 s.
const POLL_MS = 20000;

const ORDER: TodayGroup[] = ["attention", "running", "scheduled", "completed"];

function fmtTime(iso: string | null, lang: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZone: "Africa/Cairo",
  }).format(d);
}

function fmtDay(day: string, lang: string): string {
  const d = new Date(`${day}T12:00:00Z`);
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    timeZone: "Africa/Cairo",
  }).format(d);
}

function fmtNum(n: number, lang: string): string {
  return new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB").format(n);
}

/** "Bus 14, driver Ahmed Ali" — one plain line, nothing technical. */
function who(r: TodayRow, t: (k: string) => string): string {
  const parts: string[] = [];
  // U+2068/U+2069 isolate each name: an Arabic name in an English line (and the
  // other way round) keeps its own direction.
  if (r.bus_number) parts.push(`${t("today.bus")} ⁨${r.bus_number}⁩`);
  if (r.driver_name) parts.push(`${t("today.driver")} ⁨${r.driver_name}⁩`);
  return parts.join(t("today.comma"));
}

function telHref(phone: string | null): string | null {
  if (!phone) return null;
  const clean = phone.replace(/[^\d+]/g, "");
  return clean.length >= 6 ? `tel:${clean}` : null;
}

export default function TodayPage() {
  const { t, lang } = useT();
  const router = useRouter();
  const [data, setData] = useState<TodayData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const profile = useMemo(() => cachedManagerProfile(), []);
  const canDebug = profile ? canAccess(profile, "manage_settings") : false;

  const load = useCallback(async () => {
    try {
      const d = await getToday();
      setData(d);
      setError(null);
      setUpdatedAt(new Date());
    } catch (e) {
      if (e instanceof ForbiddenError) {
        router.replace("/manager"); // no view_tracking: the overview is their landing page
        return;
      }
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, POLL_MS);
    const onVis = () => document.visibilityState === "visible" && load();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [load]);

  const groups = useMemo(() => {
    const g: Record<TodayGroup, TodayRow[]> = { attention: [], running: [], scheduled: [], completed: [] };
    for (const r of data?.rows ?? []) g[r.group].push(r);
    return g;
  }, [data]);

  const sentence = (r: TodayRow) => (lang === "ar" ? r.sentence_ar : r.sentence_en);

  return (
    <div className="mx-auto max-w-3xl pb-16">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1">
        <div>
          <h1 className="text-[1.75rem] font-semibold leading-tight tracking-tight text-white">{t("nav.today")}</h1>
          {data && <p className="mt-1 text-[0.95rem] text-slate-400">{fmtDay(data.date, lang)}</p>}
        </div>
        {updatedAt && (
          <p className="text-xs text-slate-500" aria-live="polite">
            {t("today.updated")} {fmtTime(updatedAt.toISOString(), lang)}
          </p>
        )}
      </header>

      {error && (
        <div role="alert" className="mt-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}

      {!data && !error && <SkeletonSummary />}

      {data && (
        <>
          <Summary counts={data.counts} lang={lang} t={t} />

          {data.rows.length === 0 ? (
            <Empty t={t} />
          ) : (
            <div className="mt-10 space-y-10">
              {ORDER.map((g) => {
                const rows = groups[g];
                if (g === "attention" && rows.length === 0) {
                  return (
                    <p key={g} className="flex items-center gap-2 text-sm text-slate-400">
                      <Icon name="check" className="text-brand-sage" />
                      {t("today.allClear")}
                    </p>
                  );
                }
                if (rows.length === 0) return null;
                return (
                  <section key={g} aria-labelledby={`today-${g}`}>
                    <h2 id={`today-${g}`} className="mb-3 flex items-baseline gap-2 text-[1.05rem] font-semibold text-white">
                      {t(`today.${g}`)}
                      <span className="text-sm font-normal text-slate-500">{fmtNum(rows.length, lang)}</span>
                    </h2>
                    <ul className="divide-y divide-ink-800 overflow-hidden rounded-xl border border-ink-800 bg-ink-900/40">
                      {rows.map((r) =>
                        g === "attention" ? (
                          <AttentionRow key={r.assignment_id} r={r} text={sentence(r)} t={t} canDebug={canDebug} />
                        ) : g === "running" ? (
                          <RunningRow key={r.assignment_id} r={r} text={sentence(r)} t={t} lang={lang} canDebug={canDebug} />
                        ) : g === "scheduled" ? (
                          <ScheduledRow key={r.assignment_id} r={r} text={sentence(r)} t={t} lang={lang} />
                        ) : (
                          <CompletedRow key={r.assignment_id} r={r} text={sentence(r)} t={t} canDebug={canDebug} />
                        ),
                      )}
                    </ul>
                  </section>
                );
              })}
            </div>
          )}
          <div className="mt-12">
            <EvaluationHighlight />
          </div>
        </>
      )}
    </div>
  );
}

function Summary({ counts, lang, t }: { counts: TodayData["counts"]; lang: string; t: (k: string) => string }) {
  return (
    <dl className="mt-7 grid grid-cols-2 gap-y-5 border-y border-ink-800 py-5 sm:grid-cols-4 sm:divide-x sm:divide-ink-800 sm:rtl:divide-x-reverse">
      {ORDER.map((g) => {
        const n = counts[g] ?? 0;
        const tone =
          g === "attention" ? (n > 0 ? "text-red-400" : "text-slate-500") : g === "running" && n > 0 ? "text-brand-sage" : "text-white";
        return (
          <div key={g} className="sm:px-5 sm:first:ps-0">
            <dt className="text-[0.8rem] text-slate-400">{t(`today.${g}`)}</dt>
            <dd className={`mt-0.5 text-[1.9rem] font-semibold leading-none tabular-nums ${tone}`}>{fmtNum(n, lang)}</dd>
          </div>
        );
      })}
    </dl>
  );
}

function SkeletonSummary() {
  return (
    <div className="mt-7 grid grid-cols-2 gap-5 border-y border-ink-800 py-5 sm:grid-cols-4" aria-hidden>
      {ORDER.map((g) => (
        <div key={g} className="space-y-2">
          <div className="h-3 w-20 rounded bg-ink-800" />
          <div className="h-7 w-10 rounded bg-ink-800" />
        </div>
      ))}
    </div>
  );
}

function Empty({ t }: { t: (k: string) => string }) {
  return (
    <div className="mt-12 max-w-md">
      <p className="text-base font-medium text-white">{t("today.noTrips")}</p>
      <p className="mt-1 text-sm text-slate-400">{t("today.noTripsHint")}</p>
      <Link
        href="/manager/assignments"
        className="mt-4 inline-flex items-center rounded-lg border border-ink-700 px-4 py-2 text-sm font-medium text-slate-200 hover:border-brand hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        {t("nav.assignments")}
      </Link>
    </div>
  );
}

function Title({ r }: { r: TodayRow }) {
  return (
    // Separate flex items: each name keeps its own direction (Arabic names in the
    // English UI and the other way round never run into each other).
    <p className="flex flex-wrap items-baseline gap-x-2 text-[0.95rem] font-semibold text-white">
      <bdi>{r.route_name ?? "—"}</bdi>
      {r.shift_label && <bdi className="text-sm font-normal text-slate-500">{r.shift_label}</bdi>}
    </p>
  );
}

function Actions({ r, t, canDebug, primary }: { r: TodayRow; t: (k: string) => string; canDebug: boolean; primary?: "call" | "view" }) {
  const tel = telHref(r.driver_phone);
  const view = r.trip_id ? (r.group === "running" || r.problem === "no_location" || r.problem === "off_route" ? "/manager/full-view" : TRIPS_ON ? tripHref(r.trip_id) : "/manager/history") : null;
  const strong =
    "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-brand";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {tel && (
        <a href={tel} className={`${strong} ${primary === "call" ? "bg-brand text-white hover:bg-brand-dark" : "border border-ink-700 text-slate-200 hover:border-brand"}`}>
          <Icon name="phone" size={14} />
          {t("today.callDriver")}
        </a>
      )}
      {view && (
        <Link href={view} className={`${strong} ${primary === "view" && !tel ? "bg-brand text-white hover:bg-brand-dark" : "border border-ink-700 text-slate-200 hover:border-brand"}`}>
          {t("today.viewTrip")}
        </Link>
      )}
      {canDebug && r.trip_id && (
        <Link href={`/manager/trip-debug?trip=${encodeURIComponent(r.trip_id)}`} className="px-1 text-sm text-slate-400 underline-offset-4 hover:text-white hover:underline">
          {t("today.details")}
        </Link>
      )}
    </div>
  );
}

function AttentionRow({ r, text, t, canDebug }: { r: TodayRow; text: string; t: (k: string) => string; canDebug: boolean }) {
  // The tone rule is its own element: the list's divide-* border colour would
  // override a border-inline-start colour on every row after the first.
  const rule = r.tone === "red" ? "bg-red-500" : "bg-amber-500";
  const textTone = r.tone === "red" ? "text-red-300" : "text-amber-300";
  const callFirst = !r.trip_id || r.problem === "no_location" || r.problem === "moved_without_start";
  return (
    <li className="relative px-4 py-4 sm:px-5">
      <span aria-hidden className={`absolute inset-y-0 start-0 w-[3px] ${rule}`} />
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <Title r={r} />
          <p className="mt-0.5 text-sm text-slate-400">{who(r, t)}</p>
          <p className={`mt-2 text-[0.95rem] leading-relaxed ${textTone}`}>{text}</p>
        </div>
        <div className="shrink-0 sm:pt-0.5">
          <Actions r={r} t={t} canDebug={canDebug} primary={callFirst ? "call" : "view"} />
        </div>
      </div>
    </li>
  );
}

function RunningRow({ r, text, t, lang, canDebug }: { r: TodayRow; text: string; t: (k: string) => string; lang: string; canDebug: boolean }) {
  const pct = Math.max(0, Math.min(100, r.progress_pct ?? 0));
  const total = r.stops_total ?? 0;
  return (
    <li className="px-4 py-4 sm:px-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <Title r={r} />
          <p className="mt-0.5 text-sm text-slate-400">{who(r, t)}</p>
          <p className="mt-2 text-[0.95rem] text-slate-200">{text}</p>
          {total > 0 && (
            <div className="mt-3 flex items-center gap-3">
              <div
                className="h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-ink-800"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={pct}
                aria-label={t("today.progress")}
              >
                <div className="h-full rounded-full bg-brand" style={{ width: `${pct}%` }} />
              </div>
              <span className="shrink-0 text-xs tabular-nums text-slate-500">
                {fmt(t("today.stopsOf"), { done: fmtNum(r.stops_done ?? 0, lang), total: fmtNum(total, lang) })}
              </span>
            </div>
          )}
        </div>
        <div className="shrink-0">
          <Actions r={r} t={t} canDebug={canDebug} />
        </div>
      </div>
    </li>
  );
}

function ScheduledRow({ r, text, t, lang }: { r: TodayRow; text: string; t: (k: string) => string; lang: string }) {
  const tel = telHref(r.driver_phone);
  return (
    <li className="flex items-center gap-4 px-4 py-3 sm:px-5">
      <span className="w-16 shrink-0 text-sm font-semibold tabular-nums text-white sm:w-20">
        {r.start_at ? fmtTime(r.start_at, lang) : "—"}
      </span>
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-baseline gap-x-2 text-sm font-medium text-slate-200">
          <bdi className="truncate">{r.route_name ?? "—"}</bdi>
          {r.shift_label && <bdi className="truncate font-normal text-slate-500">{r.shift_label}</bdi>}
        </p>
        <p className="truncate text-xs text-slate-500">{r.start_at ? who(r, t) : text}</p>
        {r.phone_not_ready && (
          <p className="mt-1 inline-flex items-center gap-1.5 text-xs text-amber-300" title={t("today.phoneNotReadyHelp")}>
            <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden />
            {t("today.phoneNotReady")}
          </p>
        )}
      </div>
      {r.phone_not_ready && tel && (
        <a href={tel} className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand" aria-label={t("today.callDriver")}>
          <Icon name="phone" size={15} />
        </a>
      )}
    </li>
  );
}

function CompletedRow({ r, text, t, canDebug }: { r: TodayRow; text: string; t: (k: string) => string; canDebug: boolean }) {
  return (
    <li className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-center sm:gap-4 sm:px-5">
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-baseline gap-x-2 text-sm text-slate-300">
          <bdi className="truncate font-medium text-slate-200">{r.route_name ?? "—"}</bdi>
          {r.bus_number && <span className="shrink-0 text-slate-500">{t("today.bus")} <bdi>{r.bus_number}</bdi></span>}
        </p>
        <p className={`text-xs ${r.punctuality === "late" ? "text-amber-300" : "text-slate-500"}`}>{text}</p>
      </div>
      {canDebug && r.trip_id && (
        <Link href={`/manager/trip-debug?trip=${encodeURIComponent(r.trip_id)}`} className="text-xs text-slate-500 underline-offset-4 hover:text-white hover:underline">
          {t("today.details")}
        </Link>
      )}
    </li>
  );
}
