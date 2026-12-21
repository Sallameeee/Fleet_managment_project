"use client";

// "Won't ride" notices (riders app part 2). School: a parent (or a family member
// they shared the child with) says the child won't take the morning trip, the
// trip home, or both. University: a student says they won't ride that day.
// The bus crew sees them on the roster and the stop list; the office sees all
// of them here, day by day, including the late ones sent after the bus left.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useFocusHighlight } from "@/lib/useFocusHighlight";
import { fmtDateTime, localeFor } from "@/lib/time";
import { listAbsences, isoDay, type OfficeAbsence } from "@/lib/riderOffice";
import { Empty, Ic, PageHeader, cx, num } from "@/components/ui";

type Range = "today" | "week" | "month" | "past";
const RANGES: Range[] = ["today", "week", "month", "past"];

function span(r: Range): [string, string] {
  const now = new Date();
  const day = (n: number) => {
    const d = new Date(now);
    d.setDate(d.getDate() + n);
    return isoDay(d);
  };
  if (r === "today") return [day(0), day(0)];
  if (r === "week") return [day(0), day(6)];
  if (r === "month") return [day(0), day(29)];
  return [day(-7), day(-1)];
}

export default function ManagerAbsencesPage() {
  const { t, lang } = useT();
  const isSchool = useIsSchool();
  const m = isSchool ? "school" : "uni";
  const [range, setRange] = useState<Range>("week");
  const [showTaken, setShowTaken] = useState(false);
  const [items, setItems] = useState<OfficeAbsence[]>([]);
  const [ready, setReady] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [from, to] = span(range);
      const res = await listAbsences(from, to);
      setItems(res.items ?? []);
      setReady(res.ready !== false);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [range]);

  useEffect(() => {
    load();
  }, [load]);

  // From the bell (?focus=<id>): show a wide window and the taken-back ones too.
  const { focus, highlight } = useFocusHighlight("ab-", !loading);
  useEffect(() => {
    if (focus) {
      setRange("month");
      setShowTaken(true);
    }
  }, [focus]);

  const shown = useMemo(() => items.filter((a) => showTaken || a.status === "active"), [items, showTaken]);
  const days = useMemo(() => {
    const by = new Map<string, OfficeAbsence[]>();
    for (const a of shown) by.set(a.date, [...(by.get(a.date) ?? []), a]);
    return [...by.entries()].sort(([a], [b]) => (range === "past" ? b.localeCompare(a) : a.localeCompare(b)));
  }, [shown, range]);

  const active = items.filter((a) => a.status === "active");
  const late = active.filter((a) => a.late).length;
  const taken = items.length - active.length;
  const today = isoDay(new Date());

  const dayTitle = (iso: string) => {
    const d = new Date(iso + "T12:00:00");
    const label = d.toLocaleDateString(localeFor(lang), { weekday: "long", day: "numeric", month: "long" });
    if (iso === today) return `${t("ab.today")} · ${label}`;
    const tm = new Date();
    tm.setDate(tm.getDate() + 1);
    if (iso === isoDay(tm)) return `${t("ab.tomorrow")} · ${label}`;
    return label;
  };

  return (
    <div>
      <PageHeader
        title={<>{t(`ab.title.${m}`)}</>}
        meta={loading ? t("common.loading") : t(`ab.subtitle.${m}`)}
        actions={<button onClick={load} className="btn btn-quiet btn-icon" title={t("common.reload")} aria-label={t("common.reload")}><Ic n="refresh" size={16} /></button>}
      />

      {!ready && <div className="note note-warn mb-4">{t("ab.notReady")}</div>}

      <div className="mb-5 flex flex-wrap items-center gap-3">
        <div className="seg">
          {RANGES.map((r) => (
            <button key={r} onClick={() => setRange(r)} aria-pressed={range === r}>{t(`ab.range.${r}`)}</button>
          ))}
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-sm text-body">
          <input type="checkbox" checked={showTaken} onChange={(e) => setShowTaken(e.target.checked)} className="h-4 w-4" />
          {t("ab.showTaken")}
        </label>
      </div>

      {!loading && !error && items.length > 0 && (
        <div className="mb-6 flex flex-wrap gap-x-8 gap-y-3">
          <Stat label={t(`ab.stat.notices.${m}`)} value={num(active.length, lang)} />
          <Stat label={t("ab.stat.late")} value={num(late, lang)} tone={late > 0 ? "warn" : undefined} hint={t("ab.stat.lateHint")} />
          <Stat label={t("ab.stat.taken")} value={num(taken, lang)} />
        </div>
      )}

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="link">{t("common.retry")}</button>
        </div>
      )}

      {!loading && !error && days.length === 0 && (
        <Empty title={t(`ab.none.${m}`)}>{t(`ab.noneHelp.${m}`)}</Empty>
      )}

      <div className="space-y-8">
        {days.map(([date, rows]) => (
          <section key={date}>
            <h2 className="t-sec mb-2 flex items-baseline gap-2">
              <span>{dayTitle(date)}</span>
              <span className="text-sm font-normal text-muted">{num(rows.filter((r) => r.status === "active").length, lang)}</span>
            </h2>
            <div className="tbl-wrap">
              <table className="tbl min-w-[760px]">
                <thead>
                  <tr>
                    <th>{t(`ab.col.rider.${m}`)}</th>
                    <th>{t("ab.col.trip")}</th>
                    <th>{t("ab.col.reason")}</th>
                    <th>{t("ab.col.route")}</th>
                    <th>{t("ab.col.from")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => (
                    <tr key={a.id} id={"ab-" + a.id} className={cx(a.status !== "active" && "opacity-60", highlight === a.id && "outline outline-2 outline-accent-solid/50")}>
                      <td>
                        <span className={cx("main block", a.status !== "active" && "line-through")}><bdi>{a.student ?? "—"}</bdi></span>
                        {isSchool && (a.class_name || a.grade) && <span className="sub">{[a.grade, a.class_name].filter(Boolean).join(" · ")}</span>}
                      </td>
                      <td>
                        <span className="block text-body">{t(`ab.session.${a.session}.${m}`)}</span>
                        <span className="mt-1 flex flex-wrap gap-1">
                          {a.late && a.status === "active" && <span className="chip border-warn-line bg-warn-soft text-warn">{t("ab.late")}</span>}
                          {a.status !== "active" && <span className="chip border-line text-muted">{t("ab.takenBack")}</span>}
                        </span>
                      </td>
                      <td>
                        <span className="block text-body">{t(`ab.reason.${a.reason}`)}</span>
                        {a.note && <span className="sub block max-w-[32ch] whitespace-normal">“<bdi>{a.note}</bdi>”</span>}
                      </td>
                      <td>
                        {a.route ? (
                          <span className="flex items-center gap-2">
                            <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: a.route_color || "var(--accent, #3AA76D)" }} />
                            <bdi className="text-body">{a.route}</bdi>
                          </span>
                        ) : (
                          <span className="text-muted">—</span>
                        )}
                        {a.stop && <span className="sub block"><bdi>{a.stop}</bdi></span>}
                      </td>
                      <td>
                        <span className="block text-body">{a.by ? t(`ab.by.${a.by}`) : "—"}{a.by_name || a.reporter ? <> · <bdi>{a.by_name || a.reporter}</bdi></> : null}</span>
                        <span className="sub block">{fmtDateTime(a.created_at, lang, { alwaysDate: true })}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ))}
      </div>

      <p className="mt-8 max-w-[70ch] text-xs leading-relaxed text-muted">{t(`ab.footer.${m}`)}</p>
    </div>
  );
}

function Stat({ label, value, tone, hint }: { label: string; value: string; tone?: "warn"; hint?: string }) {
  return (
    <div title={hint}>
      <div className={cx("text-[26px] font-semibold leading-none tnum", tone === "warn" ? "text-warn" : "text-fg")}>{value}</div>
      <div className="mt-1 text-xs text-muted">{label}</div>
    </div>
  );
}
