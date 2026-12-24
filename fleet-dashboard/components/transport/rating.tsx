"use client";

// A driver's rating and, beside it, why: five things that are his to control,
// compared with drivers on the same lines at the same hours.

import Link from "next/link";
import { Spark, cx, num } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { useGet } from "./store";
import { plural } from "@/components/ui";
import { after, tripsN } from "./words";
import { dayName } from "@/lib/transport";

export type Rated = {
  driver_id: string; status: "rated" | "not_enough"; score: number | null; stars: number | null; rank: number | null; rank_of: number | null; period_start: string; computed_at: string; weeks: { w: string; score: number | null }[];
  detail: { n: number; parts: Record<string, number>; counts: Record<string, number>; km: number; lag_h: number | null; trips: { id: string; why: string; day?: string | null }[] };
};
export type Board = { drivers: Rated[]; min_trips: number; weights: Record<string, number> };
export const PART: Record<string, [string, string]> = { start: ["Leaves on time", "التحرك في الموعد"], arrive: ["Arrives on time", "الوصول في الموعد"], attend: ["Comes when expected", "الحضور والالتزام"], confirm: ["Answers the plan", "تأكيد التكليف"], safe: ["Keeps to the speed limit", "الالتزام بحد السرعة"] };
const WHY: Record<string, [string, string]> = { late_start: ["Left late", "تحرك متأخرًا"], late: ["Arrived late", "وصل متأخرًا"], missed: ["Did not run", "لم تتم"], no_show: ["Did not come", "لم يحضر"], speeding: ["Speeding", "تجاوز السرعة"], gap: ["Turned tracking off", "أوقف التتبع"] };

export function StarMark({ v, size = 13 }: { v: number | null | undefined; size?: number }) {
  if (v == null) return null;
  return (
    <span className="inline-flex gap-px" dir="ltr" role="img" aria-label={`${v} / 5`}>
      {[1, 2, 3, 4, 5].map((i) => {
        const f = Math.max(0, Math.min(1, v - i + 1));
        return <svg key={i} width={size} height={size} viewBox="0 0 20 20" aria-hidden><defs><linearGradient id={`st${i}${f}`}><stop offset={f} stopColor="rgb(var(--star, 224 160 40))" /><stop offset={f} stopColor="rgb(var(--line-strong))" /></linearGradient></defs><path fill={`url(#st${i}${f})`} d="M10 1.8l2.5 5.2 5.7.8-4.1 4 1 5.7L10 14.8l-5.1 2.7 1-5.7-4.1-4 5.7-.8z" /></svg>;
      })}
    </span>
  );
}

export function Score({ x }: { x?: { score?: number | null; stars?: number | null } | null }) {
  const { tx, lang } = useT();
  if (!x || x.score == null) return <span className="text-[12.5px] text-faint">{tx("Not enough data", "بيانات غير كافية")}</span>;
  return <span className="inline-flex items-center gap-2"><span className="w-[24px] font-medium tnum text-fg">{num(Math.round(x.score), lang)}</span><StarMark v={x.stars} /></span>;
}

export function RatingBlock({ x, min, weights }: { x?: Rated | null; min: number; weights: Record<string, number> }) {
  const { tx, lang } = useT();
  const sep = lang === "ar" ? "، " : ", ";
  if (!x || x.score == null) return <p className="py-2 text-[13.5px] text-muted">{tx(`Not enough data yet. A rating needs ${min} tracked trips in four weeks${x ? `; so far ${x.detail.n}` : ""}.`, `البيانات غير كافية بعد. يحتاج التقييم إلى ${after(tripsN(min, lang))} متتبَّعة خلال أربعة أسابيع${x ? `، ولديه ${num(x.detail.n, lang)}` : ""}.`)}</p>;
  const c = x.detail.counts, t = (n: number, en: [string, string], ar: [string, string, string, string]) => plural(n, lang, en, ar);
  const facts: Record<string, string> = {
    start: c.late_start ? tx(`left more than 5 minutes late ${t(c.late_start, ["time", "times"], ["", "", "", ""])}`, `تحرك متأخرًا أكثر من ٥ دقائق ${t(c.late_start, ["", ""], ["مرة واحدة", "مرتين", "مرات", "مرة"])}`) : tx("always within 5 minutes", "دائمًا في حدود ٥ دقائق"),
    arrive: c.late ? tx(`${t(c.late, ["trip", "trips"], ["", "", "", ""])} arrived late`, `${tripsN(c.late, lang)} وصلت متأخرة`) : tx("no late arrival", "بلا تأخير في الوصول"),
    attend: [c.no_show ? tx(`did not come ${c.no_show}`, `غاب ${t(c.no_show, ["", ""], ["مرة واحدة", "مرتين", "مرات", "مرة"])} بلا إذن`) : "", c.missed ? tx(`${c.missed} missed`, `${tripsN(c.missed, lang)} لم تتم`) : ""].filter(Boolean).join(sep) || tx("never missed a trip", "لم يتخلف عن أي رحلة"),
    confirm: [x.detail.lag_h != null ? (x.detail.lag_h < 1 ? tx("usually within an hour", "يؤكد عادة خلال ساعة") : tx(`usually after ${x.detail.lag_h} h`, `يؤكد عادة بعد ${num(x.detail.lag_h, lang, 1)} ساعات`)) : "", c.unconfirmed ? tx(`${c.unconfirmed} never confirmed`, `لم يؤكد ${num(c.unconfirmed, lang)}`) : ""].filter(Boolean).join(sep) || "–",
    safe: c.speeding ? tx(`${t(c.speeding, ["time", "times"], ["", "", "", ""])} above the limit in ${num(x.detail.km, "en")} km`, `تجاوز الحد ${t(c.speeding, ["", ""], ["مرة واحدة", "مرتين", "مرات", "مرة"])} في ${num(x.detail.km, lang)} كم`) : tx("within the limit", "ملتزم بالحد"),
  };
  return (
    <div>
      <div className="flex items-end justify-between gap-4 py-2">
        <div><p className="flex items-baseline gap-2.5"><span className="text-[30px] font-semibold leading-none tnum text-fg">{num(Math.round(x.score), lang)}</span><StarMark v={x.stars} size={16} /></p><p className="mt-1.5 text-[13px] text-muted">{x.rank && x.rank_of ? tx(`${num(x.rank, "en")} of ${num(x.rank_of, "en")} drivers`, `المركز ${num(x.rank, lang)} من ${num(x.rank_of, lang)} سائقًا`) : ""}{sep}{tx(`from ${tripsN(x.detail.n, "en")}`, `من ${after(tripsN(x.detail.n, lang))}`)}</p></div>
        {x.weeks.filter((w) => w.score != null).length > 1 && <span className="text-end"><Spark values={x.weeks.map((w) => w.score)} width={110} height={30} /><span className="block text-[12px] text-faint">{tx("Last weeks", "الأسابيع الأخيرة")}</span></span>}
      </div>
      <ul className="mt-1">
        {Object.keys(PART).map((k) => { const v = x.detail.parts[k] ?? 0; return (
          <li key={k} className="grid grid-cols-[minmax(0,1fr)_92px_30px] items-center gap-x-3 border-t border-line py-2 text-[13.5px]" title={tx(`Weighs ${Math.round((weights[k] ?? 0) * 100)}%`, `وزنه ${num(Math.round((weights[k] ?? 0) * 100), lang)}٪`)}>
            <span className="min-w-0"><span className="block text-fg">{tx(...PART[k])}</span><span className="block truncate text-[12.5px] text-muted">{facts[k]}</span></span>
            <span className="h-[6px] overflow-hidden rounded-full bg-hover"><span className={cx("block h-full rounded-full", v < 60 ? "bg-bad-solid" : v < 80 ? "bg-warn-solid" : "bg-accent-solid")} style={{ width: `${v}%` }} /></span>
            <span className="text-end tnum text-fg">{num(v, lang)}</span>
          </li>); })}
      </ul>
      {c.helped > 0 && <p className="border-t border-line py-2 text-[13.5px] text-accent">{tx(`Covered ${tripsN(c.helped, "en")} for others`, `غطى ${tripsN(c.helped, lang)} بدلًا من غيره`)}</p>}
      {c.unseen > 0 && <p className="border-t border-line py-2 text-[12.5px] text-muted">{tx(`${tripsN(c.unseen, "en")} had no tracking for a reason that is not theirs, so they do not count.`, `${tripsN(c.unseen, lang)} بلا تتبع لسبب لا يخصه، فلم تُحسب عليه.`)}</p>}
      {x.detail.trips.length > 0 && <div className="border-t border-line pt-2"><p className="text-[12.5px] text-muted">{tx("The trips that weighed most", "الرحلات الأكثر تأثيرًا")}</p><ul className="mt-0.5">{x.detail.trips.map((q) => <li key={q.id}><Link href={`/transport/trips/${q.id}`} className="flex items-center justify-between gap-3 py-1 text-[13px] text-body hover:text-accent"><span>{q.day ? dayName(q.day, lang) : tx("Open the trip", "افتح الرحلة")}</span><span className="text-muted">{tx(...(WHY[q.why] ?? WHY.late))}</span></Link></li>)}</ul></div>}
    </div>
  );
}

export function DriverRating({ id }: { id: string }) {
  const { data } = useGet<Board>("/ratings");
  const { tx } = useT();
  if (!data) return <p className="py-2 text-[13px] text-muted">{tx("Loading…", "جارٍ التحميل…")}</p>;
  return <RatingBlock x={data.drivers.find((d) => d.driver_id === id)} min={data.min_trips} weights={data.weights} />;
}
