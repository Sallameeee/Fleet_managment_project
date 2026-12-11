"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import Stars, { Trend } from "@/components/Stars";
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
    <div className="max-w-[52rem] pb-16">
      <div className="ev-noprint mb-6 flex flex-wrap items-center justify-between gap-3">
        <Link href="/manager/evaluation" className="text-sm text-muted hover:text-fg">
          {t("ev.back")}
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          {r && r.kinds.length > 1 && (
            <select
              value={r.kind}
              onChange={(e) => setKind(e.target.value as Kind)}
              className="field field-sm"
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
              className="field field-sm"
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
            className="btn btn-primary btn-sm"
          >
            {t("ev.printPdf")}
          </button>
        </div>
      </div>
      {error && <div className="note note-bad">{error}</div>}
      {!r && !error && <p className="text-sm text-muted">{t("common.loading")}</p>}

      {r && s && (
        <article id="ev-report" className="ev-report rounded-[8px] border border-line bg-raised px-6 py-8 sm:px-10">
          <header className="flex items-start justify-between gap-6 border-b border-line pb-5">
            <div>
              <p className="text-sm text-muted">{r.org.name}</p>
              <h1 className="t-page mt-1">{t("ev.reportTitle")}</h1>
              <p className="mt-1 text-[0.95rem] text-body">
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

          <p className="mt-5 text-[1rem] leading-relaxed text-fg">{reportSentence(r, t, lang)}</p>

          <dl className="mt-6 grid grid-cols-2 gap-x-6 gap-y-5 border-b border-line pb-6 sm:grid-cols-4">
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
            <h2 className="t-sec">{t("ev.ranking")}</h2>
            {r.ranking.length === 0 ? (
              <p className="mt-2 text-sm text-muted">{t("ev.rNoneRated")}</p>
            ) : (
              <table className="tbl mt-3">
                <thead>
                  <tr className="border-b border-line text-muted">
                    <th className="w-8 text-start font-normal">#</th>
                    <th className="text-start font-normal">{t("ev.rName")}</th>
                    <th className="text-start font-normal">{t("ev.rRating")}</th>
                    <th className="w-12 text-end font-normal">{t("ev.rScore")}</th>
                    <th className="w-14 text-end font-normal">{t("ev.rTrend")}</th>
                  </tr>
                </thead>
                <tbody>
                  {r.ranking.map((x) => (
                    <tr key={x.id} className="border-b border-line align-top last:border-0">
                      <td className="tabular-nums text-muted">{f.format(x.rank ?? 0)}</td>
                      <td className="pe-3">
                        <span className="font-medium text-fg">{x.name}</span>
                        <span className="mt-0.5 block text-muted">{bi(x.headline, lang)}</span>
                      </td>
                      <td>
                        <Stars value={x.stars} size={13} />
                      </td>
                      <td className="text-end tabular-nums text-fg">{f.format(Math.round(x.score ?? 0))}</td>
                      <td className="text-end">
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
              <h2 className="t-sec">{t("ev.rImproved")}</h2>
              {r.improved.length === 0 ? (
                <p className="mt-2 text-sm text-muted">{t("ev.rNoImproved")}</p>
              ) : (
                <ul className="mt-2 space-y-2 text-sm">
                  {r.improved.map((x) => (
                    <li key={x.id} className="text-body">
                      <span className="font-medium text-fg">{x.name}</span>{" "}
                      {t("ev.rUpBy").replace("{n}", f.format(Math.round(x.trend_delta ?? 0)))}
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section>
              <h2 className="t-sec">{t("ev.rAttention")}</h2>
              {r.attention.length === 0 ? (
                <p className="mt-2 text-sm text-muted">{t("ev.rNoAttention")}</p>
              ) : (
                <ul className="mt-2 space-y-2 text-sm">
                  {r.attention.map((x) => (
                    <li key={x.id} className="text-body">
                      <span className="font-medium text-fg">{x.name}</span>
                      <span className="block text-warn">{bi(x.headline, lang)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {r.pending.length > 0 && (
            <section className="mt-8">
              <h2 className="t-sec">{t("ev.pendingTitle")}</h2>
              <p className="mt-2 text-sm text-muted">
                {r.pending.map((x) => `${x.name} (${f.format(x.trips)}/${f.format(x.min_trips ?? 5)})`).join(lang === "ar" ? "، " : ", ")}
              </p>
            </section>
          )}

          <footer className="mt-10 border-t border-line pt-4 text-xs leading-relaxed text-muted">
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
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tabular-nums text-fg">{value}</dd>
      {note && <dd className="mt-0.5 text-xs text-muted">{note}</dd>}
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
