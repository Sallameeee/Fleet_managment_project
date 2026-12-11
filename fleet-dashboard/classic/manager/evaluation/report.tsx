"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import Stars, { Trend } from "@/classic/components/Stars";
import { useT } from "@/lib/i18n";
import { bi, getReport, nf, weekRange, type Kind, type Report } from "@/lib/scoring";

// The weekly management report: one A4 page a manager can read in a minute and
// print or save as PDF from the browser (Arabic shaping and RTL stay exact).

export default function WeeklyReportPage() {
  const { t, lang } = useT();
  const [week, setWeek] = useState<string>("");
  const [kind, setKind] = useState<Kind | undefined>(undefined);
  const [r, setR] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    if (q.get("week")) setWeek(q.get("week") as string);
  }, []);

  const load = useCallback(async () => {
    try {
      setR(await getReport(week || undefined, kind));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [week, kind]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (r) document.title = `${t("ev.reportTitle")} — ${weekRange(r.week, lang)}`;
  }, [r, lang, t]);

  const f = nf(lang);
  const pct = (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { style: "percent" }).format(v / 100);
  const s = r?.summary;

  return (
    <div className="mx-auto max-w-[52rem] pb-16">
      <div className="ev-noprint mb-6 flex flex-wrap items-center justify-between gap-3">
        <Link href="/manager/evaluation" className="text-sm text-slate-400 hover:text-white">
          {t("ev.back")}
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          {r && r.kinds.length > 1 && (
            <select
              value={r.kind}
              onChange={(e) => setKind(e.target.value as Kind)}
              className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm text-slate-200"
              aria-label={t("ev.kindPick")}
            >
              {r.kinds.map((k) => (
                <option key={k} value={k}>
                  {t(`ev.kind.${k}`)}
                </option>
              ))}
            </select>
          )}
          {r && (
            <select
              value={r.week}
              onChange={(e) => setWeek(e.target.value)}
              className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm text-slate-200"
              aria-label={t("ev.week")}
            >
              {Array.from(new Set([r.week, ...r.weeks])).map((w) => (
                <option key={w} value={w}>
                  {weekRange(w, lang)}
                </option>
              ))}
            </select>
          )}
          <button
            onClick={() => window.print()}
            className="rounded-lg bg-brand px-4 py-1.5 text-sm font-medium text-white hover:bg-brand-dark focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            {t("ev.printPdf")}
          </button>
        </div>
      </div>
      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      {!r && !error && <p className="text-sm text-slate-500">{t("common.loading")}</p>}

      {r && s && (
        <article id="ev-report" className="ev-report rounded-xl border border-ink-800 bg-ink-900 px-6 py-8 sm:px-10">
          <header className="flex items-start justify-between gap-6 border-b border-ink-800 pb-5">
            <div>
              <p className="text-sm text-slate-400">{r.org.name}</p>
              <h1 className="mt-1 text-2xl font-semibold tracking-tight text-white">{t("ev.reportTitle")}</h1>
              <p className="mt-1 text-[0.95rem] text-slate-300">
                {weekRange(r.week, lang)}
                {r.kinds.length > 1 ? ` — ${t(`ev.kind.${r.kind}`)}` : ""}
                {!r.is_complete ? ` (${t("ev.weekSoFar")})` : ""}
              </p>
            </div>
            {r.org.logo_url && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={r.org.logo_url} alt="" className="h-12 w-12 rounded-lg object-contain" />
            )}
          </header>

          <p className="mt-5 text-[1rem] leading-relaxed text-slate-200">{reportSentence(r, t, lang)}</p>

          <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-5 border-b border-ink-800 pb-6 sm:grid-cols-4">
            <Figure label={t("ev.rTrips")} value={f.format(s.trips)} note={s.excluded ? t("ev.rExcluded").replace("{n}", f.format(s.excluded)) : ""} />
            <Figure label={t("ev.rOnTimeStart")} value={pct(s.on_time_start_pct)} note={s.on_time_start_n ? t("ev.rOfTrips").replace("{n}", f.format(s.on_time_start_n)) : t("ev.rNoSchedule")} />
            <Figure label={t("ev.rOnTimeArrival")} value={pct(s.on_time_arrival_pct)} note={s.arrivals_n ? t("ev.rOfStops").replace("{n}", f.format(s.arrivals_n)) : t("ev.rNoTimetable")} />
            <Figure
              label={t("ev.rEta")}
              value={r.eta?.status === "ready" ? pct(r.eta.pct as number) : "—"}
              note={r.eta?.status === "ready" ? t("ev.rEtaNote") : t("ev.rEtaCollecting")}
            />
          </dl>

          <section className="mt-7">
            <h2 className="text-base font-semibold text-white">{t("ev.ranking")}</h2>
            {r.ranking.length === 0 ? (
              <p className="mt-2 text-sm text-slate-400">{t("ev.rNoneRated")}</p>
            ) : (
              <table className="mt-3 w-full text-sm">
                <thead>
                  <tr className="border-b border-ink-800 text-slate-400">
                    <th className="w-8 py-2 text-start font-normal">#</th>
                    <th className="py-2 text-start font-normal">{t("ev.rName")}</th>
                    <th className="py-2 text-start font-normal">{t("ev.rRating")}</th>
                    <th className="w-12 py-2 text-end font-normal">{t("ev.rScore")}</th>
                    <th className="w-14 py-2 text-end font-normal">{t("ev.rTrend")}</th>
                  </tr>
                </thead>
                <tbody>
                  {r.ranking.map((x) => (
                    <tr key={x.id} className="border-b border-ink-800 align-top last:border-0">
                      <td className="py-2.5 tabular-nums text-slate-500">{f.format(x.rank ?? 0)}</td>
                      <td className="py-2.5 pe-3">
                        <span className="font-medium text-white">{x.name}</span>
                        <span className="mt-0.5 block text-slate-400">{bi(x.headline, lang)}</span>
                      </td>
                      <td className="py-2.5">
                        <Stars value={x.stars} size={13} />
                      </td>
                      <td className="py-2.5 text-end tabular-nums text-white">{f.format(Math.round(x.score ?? 0))}</td>
                      <td className="py-2.5 text-end">
                        <Trend trend={x.trend} delta={x.trend_delta} lang={lang} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <div className="mt-8 grid gap-8 sm:grid-cols-2">
            <section>
              <h2 className="text-base font-semibold text-white">{t("ev.rImproved")}</h2>
              {r.improved.length === 0 ? (
                <p className="mt-2 text-sm text-slate-400">{t("ev.rNoImproved")}</p>
              ) : (
                <ul className="mt-2 space-y-2 text-sm">
                  {r.improved.map((x) => (
                    <li key={x.id} className="text-slate-300">
                      <span className="font-medium text-white">{x.name}</span>{" "}
                      {t("ev.rUpBy").replace("{n}", f.format(Math.round(x.trend_delta ?? 0)))}
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section>
              <h2 className="text-base font-semibold text-white">{t("ev.rAttention")}</h2>
              {r.attention.length === 0 ? (
                <p className="mt-2 text-sm text-slate-400">{t("ev.rNoAttention")}</p>
              ) : (
                <ul className="mt-2 space-y-2 text-sm">
                  {r.attention.map((x) => (
                    <li key={x.id} className="text-slate-300">
                      <span className="font-medium text-white">{x.name}</span>
                      <span className="block text-amber-600">{bi(x.headline, lang)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {r.pending.length > 0 && (
            <section className="mt-8">
              <h2 className="text-base font-semibold text-white">{t("ev.pendingTitle")}</h2>
              <p className="mt-2 text-sm text-slate-400">
                {r.pending.map((x) => `${x.name} (${f.format(x.trips)}/${f.format(x.min_trips ?? 5)})`).join(lang === "ar" ? "، " : ", ")}
              </p>
            </section>
          )}

          <footer className="mt-10 border-t border-ink-800 pt-4 text-xs leading-relaxed text-slate-500">
            <p>{t("ev.rMethod")}</p>
            <p className="mt-1">
              {t("ev.rGenerated")}{" "}
              {new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", { dateStyle: "long", timeStyle: "short", timeZone: "Africa/Cairo" }).format(
                new Date(r.generated_at),
              )}
            </p>
          </footer>
        </article>
      )}
    </div>
  );
}

function Figure({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div>
      <dt className="text-sm text-slate-400">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tabular-nums text-white">{value}</dd>
      {note && <dd className="mt-0.5 text-xs text-slate-500">{note}</dd>}
    </div>
  );
}

function reportSentence(r: Report, t: (k: string) => string, lang: string): string {
  const f = nf(lang);
  const s = r.summary;
  if (!r.ranking.length) return t("ev.rSentenceNone").replace("{t}", f.format(s.trips));
  let out = t("ev.rSentence")
    .replace("{t}", f.format(s.trips))
    .replace("{r}", f.format(s.rated))
    .replace("{best}", `⁨${r.ranking[0].name}⁩`);
  if (s.average !== null && s.average_prev !== null) {
    const d = Math.round(s.average - s.average_prev);
    out += " " + (d >= 1 ? t("ev.rAvgUp") : d <= -1 ? t("ev.rAvgDown") : t("ev.rAvgSame")).replace("{n}", f.format(Math.abs(d)));
  }
  if (r.attention.length) out += " " + t("ev.rAttentionCount").replace("{n}", f.format(r.attention.length));
  return out;
}
