"use client";

// The daily summary and the weekly safety overview: how many urgent and
// needs-attention alerts, against the period before and per 100 km driven
// (fair between a busy day and a quiet one), what happened most, who to talk
// to, the places that keep coming up, how fast alerts were handled, and the
// alerts the team marked as not useful with a gentler setting one click away.

import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { fmtDate, localizeDigits } from "@/lib/time";
import { cachedManagerProfile, canAccess } from "@/lib/manager";
import { getDigest, getTuning, applyTuning, type DigestData, type TuningSuggestion, type AlertQuery } from "@/lib/alerts";
import { fmtDur, fmtNum, dot } from "@/components/trips/ui";
import { fill, SEV_HEX, schoolT } from "./util";
import { useIsSchool } from "@/lib/module";
import { tuningText } from "./AlertDetail";

const cairoDay = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo" }).format(d);

export default function AlertsSummary({ onShow, onOpen }: { onShow: (q: AlertQuery) => void; onOpen: (id: string) => void }) {
  const { t: t0, lang } = useT();
  const isSchool = useIsSchool();
  const t = useMemo(() => schoolT(t0, isSchool), [t0, isSchool]);
  const toast = useToast();
  const [kind, setKind] = useState<"day" | "week">("day");
  const [day, setDay] = useState(() => cairoDay(new Date()));
  const [d, setD] = useState<DigestData | null>(null);
  const [tuning, setTuning] = useState<TuningSuggestion[]>([]);
  const [loading, setLoading] = useState(true);
  const profile = cachedManagerProfile();
  const canSettings = !!profile && canAccess(profile, "manage_settings");

  const req = useRef(0);
  useEffect(() => {
    const mine = ++req.current; // only the newest request may answer (day / week / date clicked quickly)
    setLoading(true);
    getDigest(kind, day)
      .then((x) => mine === req.current && setD(x))
      .catch((e) => mine === req.current && toast.error(e instanceof Error ? e.message : String(e)))
      .finally(() => mine === req.current && setLoading(false));
  }, [kind, day, toast]);
  useEffect(() => {
    getTuning().then(setTuning);
  }, []);

  const n = (v: number) => localizeDigits(String(v), lang);
  const period = d ? (d.from === d.to ? fmtDate(d.from, lang) : `${fmtDate(d.from, lang, false)} – ${fmtDate(d.to, lang)}`) : "";
  const range: AlertQuery = d ? { date_from: d.from, date_to: d.to } : {};
  const maxType = Math.max(1, ...(d?.by_type ?? []).map((x) => x.count));

  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <div className="seg" role="group">
          {(["day", "week"] as const).map((k) => (
            <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>
              {t(`al.s.${k}`)}
            </button>
          ))}
        </div>
        <input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} className="field field-sm" />
        <h2 className="t-sec">
          {kind === "day" ? t("al.s.titleDay") : t("al.s.titleWeek")}
          {period && <span className="ms-2 font-normal text-muted">{period}</span>}
        </h2>
      </div>

      {loading && !d ? (
        <div className={KPI_GRID}>
          {[0, 1, 2, 3].map((i) => <div key={i} className="space-y-2"><span className="sk block h-3 w-20" /><span className="sk block h-7 w-12" /><span className="sk block h-3 w-28" /></div>)}
        </div>
      ) : d ? (
        <>
          <div className={KPI_GRID + (loading ? " opacity-60" : "")}>
            <Kpi
              tone="red"
              label={t("al.s.urgent")}
              value={n(d.counts.red)}
              sub={fill(t(kind === "day" ? "al.s.prevDay" : "al.s.prevWeek"), { n: n(d.previous.red) })}
              trend={d.counts.red - d.previous.red}
              onClick={() => onShow({ ...range, severity: "red" })}
            />
            <Kpi
              tone="yellow"
              label={t("al.s.attention")}
              value={n(d.counts.yellow)}
              sub={fill(t(kind === "day" ? "al.s.prevDay" : "al.s.prevWeek"), { n: n(d.previous.yellow) })}
              trend={d.counts.yellow - d.previous.yellow}
              onClick={() => onShow({ ...range, severity: "yellow" })}
            />
            <Kpi
              label={t("al.s.per100")}
              value={d.per_100km != null ? fmtNum(d.per_100km, lang, 1) : "—"}
              sub={d.trips ? fill(t("al.s.tripsKm"), { n: n(d.trips), k: fmtNum(d.km, lang, 0) }) : t("al.s.noTrips")}
              hint={t("al.s.per100Hint")}
            />
            <Kpi
              label={t("al.s.open")}
              value={n(d.open)}
              sub={`${t("al.s.handled")}: ${n(d.handled)}${d.median_handle_s != null ? dot(lang) + fill(t("al.s.median"), { d: fmtDur(d.median_handle_s, lang) }) : ""}`}
              onClick={d.open ? () => onShow({ ...range, severity: "red,yellow", resolution: "open" }) : undefined}
            />
          </div>

          {d.counts.red + d.counts.yellow === 0 ? (
            <p className="py-8 text-[14px] text-accent">{t("al.s.quiet")}</p>
          ) : (
            <div className="grid gap-5 lg:grid-cols-2">
              <Block title={t("al.s.byType")}>
                <ul className="space-y-2.5">
                  {d.by_type.map((x) => (
                    <li key={x.type}>
                      <button onClick={() => onShow({ ...range, type: x.type, severity: "red,yellow" })} className="w-full text-start">
                        <div className="flex items-center justify-between text-sm">
                          <span className="text-fg">{lang === "ar" ? x.label_ar : x.label}</span>
                          <span className="tabular-nums text-muted">
                            {n(x.count)}
                            {x.red > 0 && (
                              <span className="text-bad">
                                {dot(lang)}
                                {n(x.red)} {t("sev.red")}
                              </span>
                            )}
                          </span>
                        </div>
                        <div className="mt-1 flex h-1.5 overflow-hidden rounded-full bg-hover">
                          <span style={{ width: `${(x.red / maxType) * 100}%`, background: SEV_HEX.red }} />
                          <span style={{ width: `${((x.count - x.red) / maxType) * 100}%`, background: SEV_HEX.yellow }} />
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              </Block>

              <Block title={t("al.s.drivers")}>
                {d.drivers.length === 0 ? (
                  <p className="text-sm text-muted">—</p>
                ) : (
                  <table className="tbl">
                    <tbody className="divide-y divide-line">
                      {d.drivers.map((x) => (
                        <tr key={x.driver_id} className="cursor-pointer hover:bg-hover" onClick={() => onShow({ ...range, driver_id: x.driver_id, severity: "red,yellow" })}>
                          <td className="pe-2 text-fg">{x.name ?? "—"}</td>
                          <td className="text-muted">{fill(t("al.s.tripsKm"), { n: n(x.trips), k: fmtNum(x.km, lang, 0) })}</td>
                          <td className="text-end tabular-nums">
                            {x.red > 0 && <span className="text-bad">{n(x.red)}</span>}
                            {x.red > 0 && x.yellow > 0 && <span className="text-faint"> · </span>}
                            {x.yellow > 0 && <span className="text-warn">{n(x.yellow)}</span>}
                          </td>
                          <td className="ps-3 text-end tabular-nums text-muted">{x.per_100km != null ? `${fmtNum(x.per_100km, lang, 1)} / ${lang === "ar" ? "١٠٠ كم" : "100 km"}` : ""}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Block>

              {d.places.length > 0 && (
                <Block title={t("al.s.places")}>
                  <ul className="space-y-2 text-sm">
                    {d.places.map((p) => (
                      <li key={p.event_id} className="flex items-center justify-between gap-3">
                        <span className="text-body">
                          {lang === "ar" ? p.type_label_ar : p.type_label}
                          <span className="text-muted">
                            {dot(lang)}
                            {n(p.count)}
                            {p.red ? `${dot(lang)}${n(p.red)} ${t("sev.red")}` : ""}
                          </span>
                        </span>
                        <button onClick={() => onOpen(p.event_id)} className="text-xs text-accent hover:underline">{t("al.s.open1")}</button>
                      </li>
                    ))}
                  </ul>
                </Block>
              )}
            </div>
          )}

          {tuning.length > 0 && (
            <Block title={t("al.s.tuning")}>
              <ul className="space-y-3">
                {tuning.map((s) => (
                  <li key={`${s.type}-${s.severity}`} className="flex flex-wrap items-center justify-between gap-3 text-sm">
                    <span className="min-w-0 flex-1 text-body">{tuningText(s, lang, t)}</span>
                    {canSettings && (
                      <button
                        onClick={() =>
                          applyTuning(s.type, s.severity)
                            .then(() => {
                              toast.success(t("al.a.applied"));
                              setTuning((x) => x.filter((y) => y !== s));
                            })
                            .catch((e) => toast.error(e instanceof Error ? e.message : String(e)))
                        }
                        className="btn btn-primary btn-sm"
                      >
                        {t("al.a.apply")}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </Block>
          )}
        </>
      ) : null}
    </section>
  );
}

const KPI_GRID = "grid grid-cols-2 gap-x-6 gap-y-5 border-y border-line py-4 lg:grid-cols-4 [&>*]:border-s [&>*]:border-line [&>*]:ps-4";

function Kpi({ label, value, sub, tone, trend, hint, onClick }: { label: string; value: string; sub?: string; tone?: "red" | "yellow"; trend?: number; hint?: string; onClick?: () => void }) {
  const c = tone === "red" ? "text-bad" : tone === "yellow" ? "text-warn" : "text-fg";
  const Tag = onClick ? "button" : "div";
  return (
    <Tag onClick={onClick} title={hint} className={"group min-w-0 text-start " + (onClick ? "cursor-pointer" : "")}>
      <div className="t-label flex items-center gap-2">
        {tone && <span className={"dot " + (tone === "red" ? "dot-bad" : "dot-warn")} aria-hidden />}
        {label}
      </div>
      <div className="mt-1 flex items-baseline gap-2">
        <span className={"t-num " + c + (onClick ? " group-hover:underline group-hover:decoration-1 group-hover:underline-offset-4" : "")}>{value}</span>
        {trend !== undefined && trend !== 0 && (
          <span className={"text-[12.5px] tnum " + (trend > 0 ? "text-bad" : "text-accent")}>{trend > 0 ? "↑" : "↓"}</span>
        )}
      </div>
      {sub && <div className="mt-1 text-[12.5px] text-muted">{sub}</div>}
    </Tag>
  );
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-t border-line pt-4">
      <h3 className="t-sec mb-3">{title}</h3>
      {children}
    </section>
  );
}
