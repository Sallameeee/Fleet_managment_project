"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import Modal from "@/classic/components/Modal";
import Stars, { Trend } from "@/classic/components/Stars";
import { useT } from "@/lib/i18n";
import { cachedManagerProfile, canAccess } from "@/lib/manager";
import { useToast } from "@/lib/toast";
import {
  bi,
  dayLabel,
  excludeFromScoring,
  getSubject,
  nf,
  restoreExclusion,
  weekRange,
  type Kind,
  type SubjectDetail,
  type TripRow,
} from "@/lib/scoring";

// One person's evaluation, built for the conversation with the driver: the
// plain answer first (stars, one sentence, what goes well, what to improve),
// then the numbers behind it, then every trip with the facts it was judged on.

function params(): { kind: Kind; id: string; week?: string } {
  if (typeof window === "undefined") return { kind: "driver", id: "" };
  const q = new URLSearchParams(window.location.search);
  return { kind: (q.get("kind") as Kind) || "driver", id: q.get("id") || "", week: q.get("week") || undefined };
}

export default function PersonPage() {
  const { t, lang } = useT();
  const toast = useToast();
  const [p, setP] = useState<{ kind: Kind; id: string; week?: string } | null>(null);
  const [d, setD] = useState<SubjectDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [excl, setExcl] = useState<{ trip_id?: string; assignment_id?: string; label: string } | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const profile = cachedManagerProfile();
  const canExclude = profile ? canAccess(profile, "manage_trips") : false;
  const f = nf(lang);

  useEffect(() => setP(params()), []);

  const load = useCallback(async () => {
    if (!p?.id) return;
    try {
      setD(await getSubject(p.kind, p.id, p.week));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p]);

  useEffect(() => {
    load();
  }, [load]);

  const byId = useMemo(() => Object.fromEntries((d?.trips ?? []).map((x) => [x.trip_id, x])), [d]);
  const activeExcl = useMemo(() => Object.fromEntries((d?.exclusions ?? []).filter((e) => !e.restored_at).map((e) => [e.trip_id, e])), [d]);

  async function submitExclusion() {
    if (!excl || reason.trim().length < 3) return;
    setBusy(true);
    try {
      await excludeFromScoring({ trip_id: excl.trip_id, assignment_id: excl.assignment_id, reason: reason.trim() });
      toast.success(t("ev.excludedToast"));
      setExcl(null);
      setReason("");
      setTimeout(load, 1500);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function undo(id: string) {
    try {
      await restoreExclusion(id);
      toast.success(t("ev.restoredToast"));
      setTimeout(load, 1500);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }

  const cur = d?.current;
  const rated = cur?.status === "rated";
  const kindLabel = d ? t(`ev.role.${d.kind}`) : "";

  return (
    <div className="mx-auto max-w-4xl pb-16">
      <Link href="/manager/evaluation" className="text-sm text-slate-400 hover:text-white">
        {t("ev.back")}
      </Link>
      {error && (
        <div role="alert" className="mt-4 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}
      {!d && !error && <p className="mt-10 text-sm text-slate-500">{t("common.loading")}</p>}
      {d && (
        <>
          <header className="mt-4 border-b border-ink-800 pb-6">
            <p className="text-sm text-slate-400">
              {kindLabel} · {weekRange(d.week, lang)}
            </p>
            <div className="mt-1 flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
              <h1 className="text-[1.9rem] font-semibold leading-tight tracking-tight text-white">{d.name}</h1>
              {rated ? (
                <div className="flex items-end gap-5">
                  <div>
                    <Stars value={cur?.stars ?? null} size={22} label={`${f.format(cur?.stars ?? 0)} ${t("ev.of5")}`} />
                    <p className="mt-1 text-sm text-slate-400">
                      {cur?.rank ? t("ev.rankOf").replace("{r}", f.format(cur.rank)).replace("{n}", f.format(cur.rank_of ?? 0)) : ""}
                    </p>
                  </div>
                  <div className="text-end">
                    <span className="text-4xl font-semibold tabular-nums leading-none text-white">{f.format(Math.round(cur?.score ?? 0))}</span>
                    <span className="ms-1 text-sm text-slate-500">/ {f.format(100)}</span>
                    <div className="mt-1">
                      <Trend trend={cur?.trend ?? null} delta={cur?.trend_delta ?? null} lang={lang} />
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
            <p className={`mt-4 max-w-2xl text-[1.05rem] leading-relaxed ${cur?.cap ? "text-amber-500" : "text-slate-200"}`}>
              {bi(cur?.headline, lang) || t("ev.noTripsYet")}
            </p>
            {cur?.cap && (
              <p className="mt-2 max-w-2xl text-sm text-amber-500/90">
                {t("ev.capNote").replace("{n}", f.format(cur.cap.severe)).replace("{d}", f.format(cur.cap.days)).replace("{s}", f.format(cur.cap.score))}
              </p>
            )}
          </header>

          {(d.positive.length > 0 || d.negative.length > 0) && (
            <section className="mt-8 grid gap-8 sm:grid-cols-2">
              <div>
                <h2 className="text-base font-semibold text-white">{t("ev.goesWell")}</h2>
                <ul className="mt-3 space-y-2.5">
                  {d.positive.length === 0 && <li className="text-sm text-slate-500">{t("ev.nothingYet")}</li>}
                  {d.positive.map((x) => (
                    <li key={x.crit} className="flex gap-2.5 text-[0.95rem] leading-snug text-slate-200">
                      <span className="mt-[0.45em] h-1.5 w-1.5 shrink-0 rounded-full bg-brand" aria-hidden />
                      {bi(x, lang)}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h2 className="text-base font-semibold text-white">{t("ev.toImprove")}</h2>
                <ul className="mt-3 space-y-2.5">
                  {d.negative.length === 0 && <li className="text-sm text-slate-500">{t("ev.noRemarks")}</li>}
                  {d.negative.map((x) => (
                    <li key={x.crit} className="flex gap-2.5 text-[0.95rem] leading-snug text-slate-200">
                      <span className="mt-[0.45em] h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" aria-hidden />
                      {bi(x, lang)}
                    </li>
                  ))}
                </ul>
                {d.tips.length > 0 && (
                  <p className="mt-4 text-sm leading-relaxed text-slate-400">
                    <span className="text-slate-300">{t("ev.tipsShown")} </span>
                    {d.tips.map((x) => bi(x, lang)).join(" ")}
                  </p>
                )}
              </div>
            </section>
          )}

          {d.series.filter((x) => x.status === "rated").length > 1 && (
            <section className="mt-10">
              <h2 className="text-base font-semibold text-white">{t("ev.overWeeks")}</h2>
              <WeekChart series={d.series} lang={lang} />
            </section>
          )}

          {d.criteria.length > 0 && (
            <section className="mt-10">
              <h2 className="text-base font-semibold text-white">{t("ev.breakdown")}</h2>
              <p className="mt-1 text-sm text-slate-400">{t("ev.breakdownHelp").replace("{w}", f.format(d.window_weeks))}</p>
              <ul className="mt-4 space-y-1">
                {d.criteria.map((c) => {
                  const crTrips = d.trips.filter((x) => x.status === "scored" && c.key in x.criteria && x.criteria[c.key] < 100);
                  const isOpen = open === `c:${c.key}`;
                  return (
                    <li key={c.key}>
                      <button
                        type="button"
                        onClick={() => setOpen(isOpen ? null : `c:${c.key}`)}
                        aria-expanded={isOpen}
                        className="grid w-full grid-cols-[1fr_5rem_2.5rem] items-center gap-3 rounded-lg px-2 py-2 text-start hover:bg-ink-900/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand sm:grid-cols-[13rem_1fr_3rem_4rem]"
                      >
                        <span className="text-[0.95rem] text-slate-200">{bi(c.name, lang)}</span>
                        <span className="h-2 overflow-hidden rounded-full bg-ink-800 sm:order-none">
                          {c.score !== null && (
                            <span
                              className={`block h-full rounded-full ${c.score >= 80 ? "bg-brand" : c.score >= 60 ? "bg-slate-400" : "bg-amber-500"}`}
                              style={{ width: `${Math.max(2, c.score)}%` }}
                            />
                          )}
                        </span>
                        <span className="text-end text-[0.95rem] font-medium tabular-nums text-white">
                          {c.score === null ? "—" : f.format(Math.round(c.score))}
                        </span>
                        <span className="hidden text-end text-xs text-slate-500 sm:block">
                          {t("ev.weight")} {f.format(Math.round(c.weight))}
                        </span>
                      </button>
                      {isOpen && (
                        <div className="mb-3 ms-2 border-s border-ink-800 ps-4 text-sm text-slate-400">
                          {c.score === null ? (
                            <p>{t("ev.notMeasured")}</p>
                          ) : (
                            <p>
                              {t("ev.critExplain")
                                .replace("{raw}", f.format(Math.round(c.raw ?? 0)))
                                .replace("{n}", f.format(c.trips))}
                            </p>
                          )}
                          {crTrips.slice(0, 8).map((x) => (
                            <p key={x.trip_id} className="mt-1.5 text-slate-300">
                              <span className="text-slate-500">{dayLabel(x.date, lang)}</span>{" "}
                              {x.facts.filter((fa) => fa.crit === c.key && fa.impact < 0).map((fa) => bi(fa, lang)).join("، ") ||
                                f.format(Math.round(x.criteria[c.key]))}
                            </p>
                          ))}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          {(d.best.length > 0 || d.worst.length > 0) && (
            <section className="mt-10 grid gap-8 sm:grid-cols-2">
              <TripList title={t("ev.bestTrips")} ids={d.best} byId={byId} lang={lang} t={t} />
              <TripList title={t("ev.worstTrips")} ids={d.worst} byId={byId} lang={lang} t={t} />
            </section>
          )}

          {d.missed.length > 0 && (
            <section className="mt-10">
              <h2 className="text-base font-semibold text-white">{t("ev.missed")}</h2>
              <ul className="mt-3 divide-y divide-ink-800 border-y border-ink-800">
                {d.missed.map((m) => (
                  <li key={m.assignment_id} className="flex items-center justify-between gap-3 px-1 py-2.5 text-sm">
                    <span className="text-slate-300">
                      {dayLabel(m.date, lang)} · {m.start_time} · {m.route ?? "—"}
                    </span>
                    {canExclude && (
                      <button
                        onClick={() => setExcl({ assignment_id: m.assignment_id, label: `${dayLabel(m.date, lang)} ${m.start_time}` })}
                        className="text-slate-400 underline-offset-2 hover:text-white hover:underline"
                      >
                        {t("ev.exclude")}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="mt-10">
            <div className="flex items-baseline justify-between gap-3">
              <h2 className="text-base font-semibold text-white">{t("ev.allTrips")}</h2>
              <span className="text-sm text-slate-500">
                {f.format(d.trips.length)} {t("ev.trips")}
              </span>
            </div>
            <ul className="mt-3 divide-y divide-ink-800 border-y border-ink-800">
              {(showAll ? d.trips : d.trips.slice(0, 10)).map((x) => (
                <TripItem
                  key={x.trip_id}
                  x={x}
                  open={open === x.trip_id}
                  onToggle={() => setOpen(open === x.trip_id ? null : x.trip_id)}
                  lang={lang}
                  t={t}
                  exclusion={activeExcl[x.trip_id]}
                  canExclude={canExclude}
                  onExclude={() => setExcl({ trip_id: x.trip_id, label: `${dayLabel(x.date, lang)} ${x.route ?? ""}` })}
                  onRestore={(id) => undo(id)}
                />
              ))}
            </ul>
            {d.trips.length > 10 && !showAll && (
              <button onClick={() => setShowAll(true)} className="mt-3 text-sm text-brand-sage hover:underline">
                {t("ev.showAll")}
              </button>
            )}
          </section>

          <p className="mt-10 text-xs leading-relaxed text-slate-500">
            {t("ev.methodNote").replace("{w}", f.format(d.window_weeks)).replace("{p}", f.format(d.prior))}{" "}
            <Link href="/manager/evaluation/how" className="text-brand-sage hover:underline">
              {t("ev.how")}
            </Link>
          </p>
        </>
      )}

      <Modal
        open={!!excl}
        onClose={() => setExcl(null)}
        title={t("ev.excludeTitle")}
        footer={
          <div className="flex justify-end gap-2">
            <button onClick={() => setExcl(null)} className="rounded-lg px-3 py-2 text-sm text-slate-300 hover:text-white">
              {t("common.cancel")}
            </button>
            <button
              onClick={submitExclusion}
              disabled={busy || reason.trim().length < 3}
              className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              {t("ev.excludeConfirm")}
            </button>
          </div>
        }
      >
        <p className="text-sm text-slate-300">{t("ev.excludeBody")}</p>
        <p className="mt-2 text-sm text-slate-400">{excl?.label}</p>
        <label className="mt-4 block text-sm text-slate-300">
          {t("ev.reason")}
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={3}
            maxLength={500}
            placeholder={t("ev.reasonHint")}
            className="mt-1 w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm text-slate-100 focus:border-brand focus:outline-none"
          />
        </label>
      </Modal>
    </div>
  );
}

function TripList({ title, ids, byId, lang, t }: { title: string; ids: string[]; byId: Record<string, TripRow>; lang: string; t: (k: string) => string }) {
  const f = nf(lang);
  const rows = ids.map((i) => byId[i]).filter(Boolean);
  if (!rows.length) return <div />;
  return (
    <div>
      <h2 className="text-base font-semibold text-white">{title}</h2>
      <ul className="mt-3 space-y-3">
        {rows.map((x) => {
          const worst = [...x.facts].sort((a, b) => a.impact - b.impact)[0];
          return (
            <li key={x.trip_id} className="text-sm">
              <span className="text-slate-200">
                {dayLabel(x.date, lang)} · {x.route ?? "—"}
              </span>
              <span className="ms-2 tabular-nums text-slate-400">{x.total === null ? "" : f.format(Math.round(x.total))}</span>
              <span className="mt-0.5 block text-slate-400">{worst && worst.impact < 0 ? bi(worst, lang) : t("ev.cleanTrip")}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function TripItem({
  x,
  open,
  onToggle,
  lang,
  t,
  exclusion,
  canExclude,
  onExclude,
  onRestore,
}: {
  x: TripRow;
  open: boolean;
  onToggle: () => void;
  lang: string;
  t: (k: string) => string;
  exclusion?: { id: string; reason: string };
  canExclude: boolean;
  onExclude: () => void;
  onRestore: (id: string) => void;
}) {
  const f = nf(lang);
  const neg = x.facts.filter((fa) => fa.impact < 0);
  const note =
    x.status === "excluded"
      ? exclusion
        ? `${t("ev.excludedBy")} ${exclusion.reason}`
        : t("ev.notCounted")
      : neg.length
        ? neg.map((fa) => bi(fa, lang)).slice(0, 2).join("، ")
        : t("ev.cleanTrip");
  return (
    <li>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="grid w-full grid-cols-[1fr_2.5rem] items-start gap-x-3 gap-y-0.5 px-1 py-3 text-start text-sm hover:bg-ink-900/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand sm:grid-cols-[8.5rem_1fr_2.5rem]"
      >
        <span className="col-span-2 text-xs text-slate-400 sm:col-span-1 sm:text-sm">{dayLabel(x.date, lang)}</span>
        <span className="min-w-0">
          <span className="block truncate text-slate-200">{x.route ?? "—"}</span>
          <span className={`block ${x.status === "excluded" ? "text-slate-500" : neg.length ? "text-amber-500/90" : "text-slate-400"}`}>{note}</span>
        </span>
        <span className="text-end tabular-nums text-slate-200">{x.total === null ? "—" : f.format(Math.round(x.total))}</span>
      </button>
      {open && (
        <div className="mb-3 space-y-3 ps-1 text-sm sm:ps-[9.25rem]">
          {Object.keys(x.criteria).length > 0 && (
            <p className="text-slate-400">
              {Object.entries(x.criteria)
                .map(([k, v]) => `${t(`ev.crit.${k}`)} ${f.format(Math.round(v))}`)
                .join(" · ")}
            </p>
          )}
          {x.facts.length > 0 && (
            <ul className="space-y-1 text-slate-300">
              {x.facts.map((fa, i) => (
                <li key={i}>{bi(fa, lang)}</li>
              ))}
            </ul>
          )}
          {x.decisions.length > 0 && (
            <div>
              <p className="text-slate-400">{t("ev.decisions")}</p>
              <ul className="mt-1 space-y-1 text-slate-400">
                {x.decisions.map((dd, i) => (
                  <li key={i}>{bi(dd, lang)}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="flex flex-wrap gap-4">
            <Link href={`/manager/trip-debug?trip=${x.trip_id}`} className="text-brand-sage hover:underline">
              {t("ev.openTripDebug")}
            </Link>
            {canExclude && !exclusion && x.status !== "excluded" && (
              <button onClick={onExclude} className="text-slate-400 hover:text-white hover:underline">
                {t("ev.exclude")}
              </button>
            )}
            {canExclude && exclusion && (
              <button onClick={() => onRestore(exclusion.id)} className="text-slate-400 hover:text-white hover:underline">
                {t("ev.restore")}
              </button>
            )}
          </div>
        </div>
      )}
    </li>
  );
}

function WeekChart({ series, lang }: { series: SubjectDetail["series"]; lang: string }) {
  const W = 640;
  const H = 150;
  const rtl = lang === "ar";
  const pad = { l: rtl ? 34 : 30, r: rtl ? 30 : 34, t: 12, b: 26 };
  const pts = series.map((s, i) => ({ ...s, i }));
  // Time runs in the reading direction: newest week on the left in Arabic.
  const xs0 = (i: number) => pad.l + (i * (W - pad.l - pad.r)) / Math.max(1, pts.length - 1);
  const xs = (i: number) => (rtl ? W - xs0(i) : xs0(i));
  const lo = 40;
  const ys = (v: number) => pad.t + ((100 - Math.max(lo, v)) * (H - pad.t - pad.b)) / (100 - lo);
  const f = nf(lang);
  const rated = pts.filter((p) => p.score !== null && p.status === "rated");
  const d = rated.map((p, k) => `${k ? "L" : "M"}${xs(p.i).toFixed(1)},${ys(p.score as number).toFixed(1)}`).join(" ");
  const fmt = new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return (
    <div className="mt-3 overflow-x-auto" dir="ltr">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[420px]" role="img" aria-label="weekly score">
        {[60, 80, 100].map((g) => (
          <g key={g}>
            <line x1={pad.l} x2={W - pad.r} y1={ys(g)} y2={ys(g)} stroke="var(--eta-grid)" />
            <text x={rtl ? W - pad.r + 6 : pad.l - 6} y={ys(g) + 4} textAnchor={rtl ? "start" : "end"} fontSize="11" fill="var(--eta-axis)">
              {f.format(g)}
            </text>
          </g>
        ))}
        <path d={d} fill="none" stroke="var(--eta-blended)" strokeWidth="2.25" strokeLinejoin="round" />
        {rated.map((p) => (
          <circle key={p.week} cx={xs(p.i)} cy={ys(p.score as number)} r="3.5" fill="var(--eta-blended)" />
        ))}
        {pts.map((p) =>
          p.i % Math.ceil(pts.length / 6) === 0 || p.i === pts.length - 1 ? (
            <text key={`l${p.week}`} x={xs(p.i)} y={H - 6} textAnchor="middle" fontSize="11" fill="var(--eta-axis)">
              {fmt.format(new Date(`${p.week}T12:00:00Z`))}
            </text>
          ) : null,
        )}
      </svg>
    </div>
  );
}
