"use client";

// "Is everything OK, and what needs me?" The sentence answers it, the board
// shows it, the list under it says what to do. Data and grouping come from
// GET /today exactly as before; this page only decides how it reads.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import DayBoard from "@/components/DayBoard";
import EvaluationHighlight from "@/components/EvaluationHighlight";
import { Bus, Dot, Empty, ErrorNote, Ic, Menu, PageHeader, Section, Sk, StopLine, cx, num, plural, routeName, telHref, trips } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { ForbiddenError, cachedManagerProfile, canAccess, getToday, type TodayData, type TodayRow } from "@/lib/manager";
import { useIsSchool } from "@/lib/module";
import { TRIPS_ON } from "@/lib/managerNav";
import { TZ, fmtTime, localeFor } from "@/lib/time";
import { listTrips, tripHref, type TripCounts } from "@/lib/trips";

const POLL_MS = 20000;

const day = (d: string, lang: string, opts: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(localeFor(lang), { ...opts, timeZone: TZ }).format(new Date(`${d}T12:00:00Z`));
const shift = (d: string, n: number) => new Date(Date.parse(`${d}T12:00:00Z`) + n * 86400_000).toISOString().slice(0, 10);

export default function TodayPage() {
  const { t, tx, lang } = useT();
  const router = useRouter();
  const [data, setData] = useState<TodayData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [past, setPast] = useState<{ today: TripCounts; yesterday: TripCounts; week: TripCounts } | null>(null);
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
    const id = setInterval(() => document.visibilityState === "visible" && load(), POLL_MS);
    const onVis = () => document.visibilityState === "visible" && load();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [load]);

  // Yesterday and the same weekday last week, from the trip list's own counts.
  const date = data?.date;
  useEffect(() => {
    if (!date || !TRIPS_ON) return;
    const on = (d: string) => listTrips({ date_from: d, date_to: d, page_size: 1, tests: "include" }).then((x) => x.counts);
    Promise.all([on(date), on(shift(date, -1)), on(shift(date, -7))])
      .then(([today, yesterday, week]) => setPast({ today, yesterday, week }))
      .catch(() => {});
  }, [date]);

  const g = useMemo(() => {
    const rows = data?.rows ?? [];
    const byStart = (a: TodayRow, b: TodayRow) => Date.parse(a.start_at ?? "") - Date.parse(b.start_at ?? "");
    const attention = rows.filter((r) => r.group === "attention");
    return {
      now: attention.filter((r) => !r.ended_at),
      review: attention.filter((r) => r.ended_at).sort((a, b) => Date.parse(b.ended_at!) - Date.parse(a.ended_at!)),
      running: rows.filter((r) => r.group === "running"),
      next: rows.filter((r) => r.group === "scheduled").sort(byStart),
      done: rows.filter((r) => r.group === "completed").sort((a, b) => Date.parse(b.ended_at ?? b.start_at ?? "") - Date.parse(a.ended_at ?? a.start_at ?? "")),
    };
  }, [data]);

  if (!data) {
    return (
      <>
        {error ? <ErrorNote onRetry={load}>{error}</ErrorNote> : <Loading />}
      </>
    );
  }

  const total = data.rows.length;
  const lead = !total
    ? tx("No trips today", "لا توجد رحلات اليوم")
    : `${tx(`${trips(total, lang)} today.`, `${trips(total, lang)} اليوم.`)} ${
        g.now.length
          ? tx(`${num(g.now.length, lang)} ${g.now.length === 1 ? "needs" : "need"} you now.`, g.now.length === 1 ? "واحدة تحتاج إليك الآن." : g.now.length === 2 ? "اثنتان تحتاجان إليك الآن." : `${num(g.now.length, lang)} منها تحتاج إليك الآن.`)
          : g.running.length || g.next.length
            ? tx("Nothing needs you right now.", "لا شيء يحتاج إليك الآن.")
            : tx("All finished.", "انتهت كلها.")
      }`;
  const facts = [
    g.running.length > 0 && tx(`${num(g.running.length, lang)} on the road`, `${num(g.running.length, lang)} على الطريق`),
    g.next.length > 0 && tx(`${num(g.next.length, lang)} still to leave`, `${num(g.next.length, lang)} لم تنطلق بعد`),
    g.done.length + g.review.length > 0 && tx(`${num(g.done.length + g.review.length, lang)} finished`, `${num(g.done.length + g.review.length, lang)} انتهت`),
  ].filter(Boolean) as string[];

  return (
    <div className="pb-10">
      <PageHeader
        title={<span className="t-lead">{lead}</span>}
        meta={
          <>
            {day(data.date, lang, { weekday: "long", day: "numeric", month: "long" })}
            {facts.length > 0 && <>{lang === "ar" ? "، " : ". "}{facts.join(tx(", ", "، "))}</>}
            {"."}
            {updatedAt && <span className="text-faint" aria-live="polite"> {t("today.updated")} <span className="tnum">{fmtTime(updatedAt, lang)}</span></span>}
          </>
        }
      />
      {error && <ErrorNote onRetry={load}>{error}</ErrorNote>}

      {!total ? (
        <Empty title={t("today.noTripsHint")} action={<><Link href="/manager/assignments" className="btn btn-primary">{tx("Open the schedule", "فتح الجدول")}</Link>{TRIPS_ON && <Link href="/manager/trips?preset=yesterday" className="btn btn-line">{tx("Yesterday's trips", "رحلات أمس")}</Link>}</>} />
      ) : (
        <>
          <DayBoard rows={data.rows} now={data.now} />
          <div className="mt-9 grid gap-x-12 gap-y-10 lg:grid-cols-[minmax(0,1fr)_296px] has-[>aside:empty]:lg:grid-cols-1">
            <div className="min-w-0 space-y-10">
              {g.now.length > 0 && (
                <Section title={tx("Needs you now", "تحتاج إليك الآن")} count={g.now.length}>
                  <Rows rows={g.now} max={6}>{(r) => <NowRow r={r} canDebug={canDebug} />}</Rows>
                </Section>
              )}
              {g.running.length > 0 && (
                <Section title={tx("On the road", "على الطريق")} count={g.running.length} action={<Link href="/manager/full-view" className="link text-[13px]">{tx("Open the live map", "فتح الخريطة المباشرة")}</Link>}>
                  <Rows rows={g.running} max={12}>{(r) => <RoadRow r={r} canDebug={canDebug} />}</Rows>
                </Section>
              )}
              {g.review.length > 0 && (
                <Section title={tx("Finished, but worth a look", "انتهت وتستحق المراجعة")} count={g.review.length}>
                  <Rows rows={g.review} max={5}>{(r) => <EndedRow r={r} canDebug={canDebug} />}</Rows>
                </Section>
              )}
              {g.done.length > 0 && (
                <Section title={tx("Finished well", "انتهت كما يجب")} count={g.done.length}>
                  <Rows rows={g.done} max={g.now.length + g.running.length + g.review.length > 4 ? 3 : 8}>{(r) => <EndedRow r={r} canDebug={canDebug} />}</Rows>
                </Section>
              )}
            </div>
            <aside className="min-w-0 space-y-9 empty:hidden">
              {g.next.length > 0 && (
                <Section title={tx("Next to leave", "الانطلاق التالي")} count={g.next.length}>
                  <Rows rows={g.next} max={8}>{(r) => <NextRow r={r} />}</Rows>
                </Section>
              )}
              {past && (past.yesterday.all > 0 || past.week.all > 0) && <Compare past={past} date={data.date} />}
              <EvaluationHighlight />
            </aside>
          </div>
        </>
      )}
    </div>
  );
}

function Rows({ rows, max, children }: { rows: TodayRow[]; max: number; children: (r: TodayRow) => React.ReactNode }) {
  const { tx, lang } = useT();
  const [all, setAll] = useState(false);
  const over = rows.length > max + 1;
  return (
    <>
      <ul className="border-t border-line">
        {(all || !over ? rows : rows.slice(0, max)).map((r) => <li key={r.assignment_id + (r.trip_id ?? "")} className="border-b border-line">{children(r)}</li>)}
      </ul>
      {over && <button className="link mt-2.5 text-[13px]" onClick={() => setAll((v) => !v)}>{all ? tx("Show fewer", "عرض أقل") : tx(`Show all ${num(rows.length, lang)}`, `عرض الكل (${num(rows.length, lang)})`)}</button>}
    </>
  );
}

const at = (r: TodayRow) => r.started_at ?? r.start_at;
const Time = ({ v }: { v: string | null }) => {
  const { lang } = useT();
  return <span className="w-[68px] shrink-0 text-[13px] font-medium leading-5 text-fg tnum">{v ? fmtTime(v, lang) : "–"}</span>;
};
const Where = ({ r }: { r: TodayRow }) => (
  <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 leading-5">
    <bdi className="min-w-0 truncate font-medium text-fg">{routeName(r.route_name, r.shift_label)}</bdi>
    <Bus n={r.bus_number} />
    {r.driver_name && <bdi className="truncate text-[13px] text-muted">{r.driver_name}</bdi>}
  </span>
);

const liveHref = (r: TodayRow) => `/manager/full-view${r.bus_number ? `?bus=${encodeURIComponent(r.bus_number)}` : ""}`;

/** The one thing to do is a button; everything else sits behind the dots. */
function Act({ r, canDebug, primary }: { r: TodayRow; canDebug: boolean; primary: "call" | "map" | "trip" | "none" }) {
  const school = useIsSchool();
  const { t, tx } = useT();
  const tel = telHref(r.driver_phone);
  const live = !!r.trip_id && !r.ended_at;
  const trip = r.trip_id ? (TRIPS_ON ? tripHref(r.trip_id) : "/manager/history") : null;
  const main = primary === "call" && tel ? "call" : live && primary !== "trip" ? "map" : trip ? "trip" : tel ? "call" : "none";
  const items = [
    main !== "call" && tel && { label: school ? tx("Call supervisor", "الاتصال بالمشرف") : t("today.callDriver"), icon: "phone" as const, href: tel },
    main !== "map" && live && { label: tx("Show on the map", "عرض على الخريطة"), icon: "map" as const, href: liveHref(r) },
    main !== "trip" && trip && { label: tx("Open the trip", "فتح الرحلة"), icon: "trips" as const, href: trip },
    canDebug && r.trip_id && { label: tx("Technical details", "تفاصيل فنية"), icon: "sliders" as const, href: `/manager/trip-debug?trip=${encodeURIComponent(r.trip_id)}` },
  ].filter(Boolean) as { label: string; icon: "phone"; href: string }[];
  const strong = primary !== "none";
  return (
    <span className="flex shrink-0 items-center gap-1">
      {main === "call" && tel && <a href={tel} className={cx("btn btn-sm", strong ? "btn-primary" : "btn-line")}><Ic n="phone" size={14} />{school ? tx("Call supervisor", "الاتصال بالمشرف") : t("today.callDriver")}</a>}
      {main === "map" && <Link href={liveHref(r)} className={cx("btn btn-sm", strong ? "btn-primary" : "btn-line")}>{tx("Show on map", "على الخريطة")}</Link>}
      {main === "trip" && trip && <Link href={trip} className="btn btn-sm btn-line">{tx("Open trip", "فتح الرحلة")}</Link>}
      {items.length > 0 ? <Menu items={items} label={tx("More", "المزيد")} /> : <span className="w-7" />}
    </span>
  );
}

function NowRow({ r, canDebug }: { r: TodayRow; canDebug: boolean }) {
  const { lang } = useT();
  const call = !r.trip_id || r.problem === "no_location" || r.problem === "moved_without_start";
  return (
    <div className="flex flex-wrap items-start gap-x-3 gap-y-2 py-3.5">
      <span className="flex w-[84px] shrink-0 items-center gap-2"><Dot tone={r.tone === "red" ? "bad" : "warn"} /><Time v={at(r)} /></span>
      <div className="min-w-0 flex-1 basis-60">
        <p className={cx("text-[15px] font-medium leading-5", r.tone === "red" ? "text-bad" : "text-warn")}>{lang === "ar" ? r.sentence_ar : r.sentence_en}</p>
        <div className="mt-1.5"><Where r={r} /></div>
      </div>
      <Act r={r} canDebug={canDebug} primary={call ? "call" : "map"} />
    </div>
  );
}

function RoadRow({ r, canDebug }: { r: TodayRow; canDebug: boolean }) {
  const { tx, lang } = useT();
  const total = r.stops_total ?? 0;
  const done = r.stops_done ?? 0;
  return (
    <div className="flex flex-wrap items-start gap-x-3 gap-y-2 py-3">
      <span className="w-[84px] shrink-0 ps-[15px]"><Time v={at(r)} /></span>
      <div className="min-w-0 flex-1 basis-60">
        <Where r={r} />
        <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-body">
          <StopLine total={total} done={done} live label={tx(`${done} of ${total} stops`, `${num(done, lang)} من ${num(total, lang)} محطات`)} />
          <span>{lang === "ar" ? r.sentence_ar : r.sentence_en}</span>
        </p>
      </div>
      <Act r={r} canDebug={canDebug} primary="none" />
    </div>
  );
}

function EndedRow({ r, canDebug }: { r: TodayRow; canDebug: boolean }) {
  const { lang } = useT();
  return (
    <div className="flex items-start gap-x-3 py-2.5">
      <span className="w-[84px] shrink-0 ps-[15px]"><Time v={at(r)} /></span>
      <div className="min-w-0 flex-1">
        <Where r={r} />
        <p className={cx("text-[13px]", r.group === "attention" || r.punctuality === "late" ? "text-warn" : "text-muted")}>{lang === "ar" ? r.sentence_ar : r.sentence_en}</p>
      </div>
      <Act r={r} canDebug={canDebug} primary="trip" />
    </div>
  );
}

function NextRow({ r }: { r: TodayRow }) {
  const { t, lang } = useT();
  const tel = telHref(r.driver_phone);
  return (
    <div className="flex items-start gap-3 py-2.5">
      <Time v={r.start_at} />
      <div className="min-w-0 flex-1">
        <p className="truncate leading-5 text-fg"><bdi>{routeName(r.route_name, r.shift_label)}</bdi></p>
        <p className="mt-0.5 flex items-center gap-1.5 truncate text-[12.5px] text-muted">
          {r.start_at ? <><Bus n={r.bus_number} />{r.driver_name && <bdi className="truncate">{r.driver_name}</bdi>}</> : lang === "ar" ? r.sentence_ar : r.sentence_en}
        </p>
        {r.phone_not_ready && <p className="mt-0.5 text-[12.5px] text-warn" title={t("today.phoneNotReadyHelp")}>{t("today.phoneNotReady")}</p>}
      </div>
      {r.phone_not_ready && tel && <a href={tel} className="btn btn-icon btn-sm" aria-label={t("today.callDriver")} title={t("today.callDriver")}><Ic n="phone" size={15} /></a>}
    </div>
  );
}

/** Today beside yesterday and the same weekday last week, so a number means something. */
function Compare({ past, date }: { past: { today: TripCounts; yesterday: TripCounts; week: TripCounts }; date: string }) {
  const { tx, lang } = useT();
  const cols = [
    { k: tx("Today", "اليوم"), c: past.today, d: date },
    { k: tx("Yesterday", "أمس"), c: past.yesterday, d: shift(date, -1) },
    { k: tx(`Last ${day(shift(date, -7), lang, { weekday: "short" })}`, lastDayAr(day(shift(date, -7), lang, { weekday: "long" }))), c: past.week, d: shift(date, -7) },
  ];
  const rows: [string, (c: TripCounts) => number][] = [
    [tx("Trips", "الرحلات"), (c) => c.all],
    [tx("Not run", "لم تُنفَّذ"), (c) => c.not_started],
    [tx("With a problem", "بها مشكلة"), (c) => c.problem],
  ];
  return (
    <Section title={tx("Compared with", "مقارنة بالأيام السابقة")}>
      <table className="tbl !text-[13px]">
        <thead>
          <tr>
            <th />
            {cols.map((c) => <th key={c.k} className="!text-end"><Link className="hover:text-fg hover:underline" href={`/manager/trips?date_from=${c.d}&date_to=${c.d}`}>{c.k}</Link></th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map(([l, f]) => (
            <tr key={l}>
              <td className="!py-2">{l}</td>
              {cols.map((c, i) => <td key={c.k} className={cx("num !py-2", i === 0 && "font-semibold !text-fg")}>{num(f(c.c), lang)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

function Loading() {
  return (
    <div aria-busy="true">
      <Sk w={340} h={26} />
      <Sk w={420} h={13} className="mt-3" />
      <div className="mt-9 space-y-px border-y border-line">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="flex items-center gap-6 py-2.5"><Sk w={130} /><Sk w={`${72 - i * 7}%`} h={10} /></div>)}</div>
      <div className="mt-10 space-y-5">{Array.from({ length: 4 }).map((_, i) => <div key={i} className="flex gap-6"><Sk w={60} /><div className="flex-1 space-y-2"><Sk w="46%" /><Sk w="30%" h={10} /></div></div>)}</div>
    </div>
  );
}

// "الخميس الماضي" but "الجمعة الماضية": the adjective follows the day's gender.
function lastDayAr(name: string): string {
  return `${name} ${name.includes("الجمعة") ? "الماضية" : "الماضي"}`;
}
