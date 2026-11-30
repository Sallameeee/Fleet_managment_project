"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { getEtaAccuracy, type EtaAccuracy, type EtaRouteRow, type EtaSources, type EtaStat } from "@/lib/api";
import { useT } from "@/lib/i18n";

// ETA ACCURACY — for the platform team. One question per block:
//   1. How often is the time we show right (±2 min, 10 minutes ahead)?
//   2. Is our own learning better than Mapbox yet?
//   3. Is it getting better week by week?
//   4. Which routes / stops are weak, and how much has each route learned?
//   5. Which trips were kept out of the learning, and why?

const PERIODS = [4, 8, 12];
const SRC_ORDER: (keyof EtaSources)[] = ["blended", "history", "mapbox"];
const SRC_COLOR: Record<string, string> = {
  blended: "var(--eta-blended)",
  history: "var(--eta-history)",
  mapbox: "var(--eta-mapbox)",
  live: "var(--eta-live)",
};

function nf(lang: string, digits = 0) {
  return new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function pct(v: number | null | undefined, lang: string): string {
  if (v === null || v === undefined) return "—";
  return new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { style: "percent", maximumFractionDigits: 0 }).format(
    Math.round(v) / 100,
  );
}

function dur(s: number | null | undefined, lang: string, t: (k: string) => string): string {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(Math.abs(s) / 60);
  const sec = Math.round(Math.abs(s) % 60);
  const f = nf(lang);
  return m > 0 ? `${f.format(m)} ${t("eta.min")} ${f.format(sec)} ${t("eta.sec")}` : `${f.format(sec)} ${t("eta.sec")}`;
}

function weekLabel(iso: string, lang: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", timeZone: "Africa/Cairo" }).format(d);
}

export default function EtaAccuracyPage() {
  const { t, lang } = useT();
  const [weeks, setWeeks] = useState(8);
  const [org, setOrg] = useState<string>("");
  const [data, setData] = useState<EtaAccuracy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await getEtaAccuracy(weeks * 7, org || undefined));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [weeks, org]);

  useEffect(() => {
    load();
  }, [load]);

  const hasData = (data?.h10.blended.n ?? 0) > 0 || (data?.weekly.length ?? 0) > 0;

  return (
    <div className="eta-page mx-auto max-w-5xl pb-16">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 className="text-[1.75rem] font-semibold leading-tight tracking-tight text-white">{t("eta.title")}</h1>
          <p className="mt-1 max-w-xl text-[0.95rem] text-slate-400">{t("eta.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div role="group" aria-label={t("eta.period")} className="inline-flex overflow-hidden rounded-lg border border-ink-700">
            {PERIODS.map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setWeeks(w)}
                aria-pressed={weeks === w}
                className={`px-3 py-1.5 text-sm tabular-nums focus:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
                  weeks === w ? "bg-brand text-white" : "text-slate-300 hover:text-white"
                }`}
              >
                {nf(lang).format(w)} {t("eta.weeks")}
              </button>
            ))}
          </div>
          {data && data.orgs.length > 1 && (
            <select
              value={org}
              onChange={(e) => setOrg(e.target.value)}
              aria-label={t("eta.allOrgs")}
              className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              <option value="">{t("eta.allOrgs")}</option>
              {data.orgs.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          )}
        </div>
      </header>

      {error && (
        <div role="alert" className="mt-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}

      {loading && !data && <Skeleton />}

      {data && !hasData && (
        <div className="mt-12 max-w-md">
          <p className="text-base font-medium text-white">{t("eta.noData")}</p>
          <p className="mt-1 text-sm text-slate-400">{t("eta.noDataHint")}</p>
        </div>
      )}

      {data && hasData && (
        <div className={loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
          <Headline data={data} lang={lang} t={t} />
          <Trend data={data} lang={lang} t={t} />
          <Horizons data={data} lang={lang} t={t} />
          <Routes routes={data.routes} lang={lang} t={t} />
        </div>
      )}
      {data && <Cleaning data={data} lang={lang} t={t} />}
    </div>
  );
}

function Headline({ data, lang, t }: { data: EtaAccuracy; lang: string; t: (k: string) => string }) {
  const b = data.h10.blended;
  return (
    <section className="mt-8 grid gap-6 border-y border-ink-800 py-6 md:grid-cols-[1.1fr_1fr] md:gap-10">
      <div>
        <p className="text-[3.25rem] font-semibold leading-none tabular-nums text-white">{pct(b.within_2min_pct, lang)}</p>
        <p className="mt-2 max-w-sm text-[0.95rem] leading-relaxed text-slate-300">{t("eta.headline")}</p>
        <p className="mt-3 text-sm text-slate-500">
          {t("eta.avgError")}: <span className="tabular-nums text-slate-300">{dur(b.mae_s, lang, t)}</span>
          <span className="mx-2 text-ink-700">·</span>
          <span className="tabular-nums">{nf(lang).format(b.n)}</span> {t("eta.arrivals")}
        </p>
      </div>
      <dl className="space-y-3 self-center">
        {SRC_ORDER.map((s) => (
          <SourceBar key={s} name={t(`eta.src.${s}`)} stat={data.h10[s]} color={SRC_COLOR[s]} lang={lang} strong={s === "blended"} />
        ))}
      </dl>
    </section>
  );
}

function SourceBar({ name, stat, color, lang, strong }: { name: string; stat: EtaStat; color: string; lang: string; strong?: boolean }) {
  const v = stat.within_2min_pct;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <dt className={strong ? "font-medium text-white" : "text-slate-400"}>{name}</dt>
        <dd className={`tabular-nums ${strong ? "font-semibold text-white" : "text-slate-300"}`}>{pct(v, lang)}</dd>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-ink-800" aria-hidden>
        <div className="h-full rounded-full" style={{ width: `${Math.max(0, Math.min(100, v ?? 0))}%`, background: color }} />
      </div>
    </div>
  );
}

function Trend({ data, lang, t }: { data: EtaAccuracy; lang: string; t: (k: string) => string }) {
  const pts = data.weekly;
  const rtl = lang === "ar";
  // Phones: a narrower drawing (larger text after scaling), every other date.
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 640px)");
    const on = () => setCompact(mq.matches);
    on();
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  // The axis sits on the reading side; dates keep room at both ends.
  const W = compact ? 340 : 640, H = compact ? 190 : 200;
  const P = rtl ? { l: 24, r: 42, t: 12, b: 26 } : { l: 42, r: 24, t: 12, b: 26 };
  const fs = compact ? 10.5 : 10;
  if (pts.length === 0) return null;
  const x = (i: number) => {
    const span = W - P.l - P.r;
    const pos = pts.length === 1 ? span / 2 : (i * span) / (pts.length - 1);
    return rtl ? W - P.l - pos : P.l + pos;
  };
  const y = (v: number) => P.t + (1 - v / 100) * (H - P.t - P.b);
  const series = SRC_ORDER.map((s) => ({
    s,
    d: pts
      .map((w, i) => (w[s].n > 0 && w[s].within_2min_pct !== null ? `${x(i).toFixed(1)},${y(w[s].within_2min_pct!).toFixed(1)}` : null))
      .filter(Boolean)
      .join(" "),
  }));
  return (
    <section className="mt-10" aria-labelledby="eta-trend">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="eta-trend" className="text-[1.05rem] font-semibold text-white">{t("eta.trend")}</h2>
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-400">
          {SRC_ORDER.map((s) => (
            <li key={s} className="flex items-center gap-1.5">
              <span aria-hidden className="inline-block h-0.5 w-4 rounded" style={{ background: SRC_COLOR[s] }} />
              {t(`eta.src.${s}`)}
            </li>
          ))}
        </ul>
      </div>
      <p className="mt-1 text-sm text-slate-500">{t("eta.trendHint")}</p>
      <div className="mt-4 overflow-hidden rounded-xl border border-ink-800 bg-ink-900/40 p-3">
        <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={t("eta.trend")} direction="ltr" style={{ direction: "ltr" }}>
          {[0, 25, 50, 75, 100].map((v) => (
            <g key={v}>
              <line x1={P.l} x2={W - P.r} y1={y(v)} y2={y(v)} stroke="var(--eta-grid)" strokeWidth={1} />
              <text x={rtl ? W - 4 : 4} y={y(v) + 4} fontSize={fs} fill="var(--eta-axis)" textAnchor={rtl ? "end" : "start"}>
                {pct(v, lang)}
              </text>
            </g>
          ))}
          {pts.map((w, i) =>
            compact && (pts.length - 1 - i) % 2 ? null : (
              <text key={w.week} x={x(i)} y={H - 6} fontSize={fs} fill="var(--eta-axis)" textAnchor="middle">
                {weekLabel(w.week, lang)}
              </text>
            ),
          )}
          {series.map(({ s, d }) =>
            d ? (
              <polyline key={s} points={d} fill="none" stroke={SRC_COLOR[s]} strokeWidth={s === "blended" ? 2.5 : 1.5}
                strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s === "mapbox" ? "4 4" : undefined} />
            ) : null,
          )}
          {pts.map((w, i) =>
            w.blended.n > 0 && w.blended.within_2min_pct !== null ? (
              <circle key={w.week} cx={x(i)} cy={y(w.blended.within_2min_pct)} r={3} fill={SRC_COLOR.blended}>
                <title>{`${weekLabel(w.week, lang)}: ${pct(w.blended.within_2min_pct, lang)}`}</title>
              </circle>
            ) : null,
          )}
        </svg>
      </div>
    </section>
  );
}

function Horizons({ data, lang, t }: { data: EtaAccuracy; lang: string; t: (k: string) => string }) {
  const hs = ["30", "15", "10", "5"];
  return (
    <section className="mt-10" aria-labelledby="eta-h">
      <h2 id="eta-h" className="text-[1.05rem] font-semibold text-white">{t("eta.horizons")}</h2>
      <dl className="mt-4 grid grid-cols-2 gap-y-5 border-y border-ink-800 py-5 sm:grid-cols-4 sm:divide-x sm:divide-ink-800 sm:rtl:divide-x-reverse">
        {hs.map((h) => {
          const st = data.horizons[h]?.blended;
          return (
            <div key={h} className="sm:px-5 sm:first:ps-0">
              <dt className="text-[0.8rem] text-slate-400">
                {nf(lang).format(Number(h))} {t("eta.minBefore")}
              </dt>
              <dd className="mt-0.5 text-[1.6rem] font-semibold leading-none tabular-nums text-white">{pct(st?.within_2min_pct, lang)}</dd>
              <dd className="mt-1 text-xs tabular-nums text-slate-500">{dur(st?.mae_s, lang, t)}</dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}

function Routes({ routes, lang, t }: { routes: EtaRouteRow[]; lang: string; t: (k: string) => string }) {
  const [open, setOpen] = useState<string | null>(null);
  const maxLearned = useMemo(() => Math.max(1, ...routes.map((r) => r.learning.trips_learned)), [routes]);
  if (routes.length === 0) return null;
  return (
    <section className="mt-10" aria-labelledby="eta-routes">
      <h2 id="eta-routes" className="text-[1.05rem] font-semibold text-white">{t("eta.routes")}</h2>
      <ul className="mt-4 divide-y divide-ink-800 overflow-hidden rounded-xl border border-ink-800 bg-ink-900/40">
        {routes.map((r) => {
          const b = r.h10.blended, m = r.h10.mapbox;
          const delta = b.within_2min_pct !== null && m.within_2min_pct !== null && m.n > 0 ? b.within_2min_pct - m.within_2min_pct : null;
          const isOpen = open === r.route_id;
          return (
            <li key={r.route_id} className="px-4 py-4 sm:px-5">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-baseline gap-x-2 text-[0.95rem] font-semibold text-white">
                    <bdi>{r.route_name ?? "—"}</bdi>
                    {r.org_name && (
                      <span className="text-sm font-normal text-slate-500">
                        <bdi>{r.org_name}</bdi>
                        {r.module && ` · ${t(`module.${r.module}`) !== `module.${r.module}` ? t(`module.${r.module}`) : r.module}`}
                      </span>
                    )}
                  </p>
                  <div className="mt-2 flex items-center gap-3">
                    <div className="h-1.5 w-28 overflow-hidden rounded-full bg-ink-800" aria-hidden>
                      <div className="h-full rounded-full bg-brand" style={{ width: `${(100 * r.learning.trips_learned) / maxLearned}%` }} />
                    </div>
                    <span className="text-xs text-slate-400">
                      {t("eta.learned")} <span className="tabular-nums text-slate-200">{nf(lang).format(r.learning.trips_learned)}</span> {t("eta.realTrips")}
                    </span>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-6 text-sm">
                  <div className="text-end">
                    <p className="text-[1.25rem] font-semibold leading-none tabular-nums text-white">{pct(b.within_2min_pct, lang)}</p>
                    <p className="mt-1 text-xs text-slate-500">{t("eta.within")}</p>
                  </div>
                  <div className="w-20 text-end">
                    <p className={`tabular-nums ${delta === null ? "text-slate-500" : delta >= 0 ? "text-brand-sage" : "text-amber-300"}`}>
                      {delta === null ? "—" : `${delta >= 0 ? "+" : "−"}${nf(lang).format(Math.abs(Math.round(delta)))}`}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">{t("eta.vsMapbox")}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setOpen(isOpen ? null : r.route_id)}
                    aria-expanded={isOpen}
                    className="rounded-lg border border-ink-700 px-3 py-1.5 text-xs text-slate-300 hover:border-brand hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
                  >
                    {isOpen ? t("eta.hideStops") : t("eta.showStops")}
                  </button>
                </div>
              </div>
              {isOpen && (
                <div className="mt-4 overflow-x-auto">
                  {r.stops.length === 0 ? (
                    <p className="text-sm text-slate-500">{t("eta.noStops")}</p>
                  ) : (
                    <table className="w-full min-w-[420px] text-sm">
                      <thead>
                        <tr className="text-xs text-slate-500">
                          <th className="py-1.5 text-start font-normal">{t("eta.stops")}</th>
                          {SRC_ORDER.map((s) => (
                            <th key={s} className="py-1.5 text-end font-normal">{t(`eta.src.${s}`)}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-ink-800">
                        {r.stops.map((s) => (
                          <tr key={s.stop_id}>
                            <td className="py-2 text-slate-200">
                              <span className="me-2 tabular-nums text-slate-500">{s.stop_order !== null ? nf(lang).format(s.stop_order) : ""}</span>
                              <bdi>{s.name ?? "—"}</bdi>
                            </td>
                            {SRC_ORDER.map((src) => (
                              <td key={src} className={`py-2 text-end tabular-nums ${src === "blended" ? "text-white" : "text-slate-400"}`}>
                                {s[src].n > 0 ? pct(s[src].within_2min_pct, lang) : "—"}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Cleaning({ data, lang, t }: { data: EtaAccuracy; lang: string; t: (k: string) => string }) {
  const entries = Object.entries(data.learning.excluded_reasons).sort((a, b) => b[1] - a[1]);
  return (
    <section className="mt-10" aria-labelledby="eta-clean">
      <h2 id="eta-clean" className="text-[1.05rem] font-semibold text-white">{t("eta.cleaning")}</h2>
      <p className="mt-1 max-w-2xl text-sm text-slate-500">{t("eta.cleaningHint")}</p>
      <p className="mt-3 text-sm text-slate-300">
        {t("eta.learned")} <span className="tabular-nums text-white">{nf(lang).format(data.learning.trips_learned)}</span> {t("eta.realTrips")}
      </p>
      {entries.length > 0 && (
        <ul className="mt-3 divide-y divide-ink-800 overflow-hidden rounded-xl border border-ink-800 bg-ink-900/40">
          {entries.map(([code, n]) => (
            <Fragment key={code}>
              <li className="flex items-baseline justify-between gap-4 px-4 py-2.5 text-sm sm:px-5">
                <span className="text-slate-300">{data.learning.reason_text[code]?.[lang === "ar" ? "ar" : "en"] ?? code}</span>
                <span className="shrink-0 tabular-nums text-slate-400">{nf(lang).format(n)}</span>
              </li>
            </Fragment>
          ))}
        </ul>
      )}
    </section>
  );
}

function Skeleton() {
  return (
    <div className="mt-8 grid gap-6 border-y border-ink-800 py-6 md:grid-cols-2" aria-hidden>
      <div className="space-y-3">
        <div className="h-12 w-32 rounded bg-ink-800" />
        <div className="h-4 w-64 rounded bg-ink-800" />
      </div>
      <div className="space-y-4">
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-3 w-full rounded bg-ink-800" />
        ))}
      </div>
    </div>
  );
}
