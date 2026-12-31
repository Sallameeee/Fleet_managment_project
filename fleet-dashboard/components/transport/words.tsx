"use client";

// The module's sentences. One place, so the plan, the live day, the trip page
// and the reports always call the same thing by the same name.

import type { ReactNode } from "react";
import { Bus as Plate, Dot, cx, num, plural, type Tone } from "@/components/ui";
import { useT } from "@/lib/i18n";
import { fmtSpan, fmtTime } from "@/lib/time";
import { clock, dayName, shortName, type Dir, type Driver, type Issue, type Off, type Refs, type Row, type Why } from "@/lib/transport";

type Tx = (en: string, ar: string) => string;

export const dirWord = (d: Dir, tx: Tx) => (d === "in" ? tx("To work", "ذهاب") : tx("Return", "عودة"));
export const minutes = (n: number, lang: string) => plural(Math.abs(Math.round(n)), lang, ["min", "min"], ["دقيقة", "دقيقتان", "دقائق", "دقيقة"]);
/** The Arabic word that follows a counted noun: 1, 2, 3 to 10 (and 103 to 110), the rest. */
export const agree = (n: number, one: string, two: string, few: string, many: string) => (n === 1 ? one : n === 2 ? two : n % 100 >= 3 && n % 100 <= 10 ? few : many);
export const linesN = (n: number, lang: string) => plural(n, lang, ["line", "lines"], ["خط واحد", "خطان", "خطوط", "خطًا"]);
export const driversN = (n: number, lang: string) => plural(n, lang, ["driver", "drivers"], ["سائق واحد", "سائقان", "سائقين", "سائقًا"]);
export const tripsN = (n: number, lang: string) => plural(n, lang, ["trip", "trips"], ["رحلة واحدة", "رحلتان", "رحلات", "رحلة"]);
export const stopsN = (n: number, lang: string) => plural(n, lang, ["stop", "stops"], ["محطة واحدة", "محطتان", "محطات", "محطة"]);
export const busesN = (n: number, lang: string) => plural(n, lang, ["bus", "buses"], ["حافلة واحدة", "حافلتان", "حافلات", "حافلة"]);
export const carsN = (n: number, lang: string) => plural(n, lang, ["car", "cars"], ["سيارة واحدة", "سيارتان", "سيارات", "سيارة"]);
export const peopleN = (n: number, lang: string) => plural(n, lang, ["person", "people"], ["موظف واحد", "موظفان", "موظفين", "موظفًا"]);
/** A driver's own hours: "from 8:00 or 9:00 AM to 6:00 PM". The end may be past midnight. */
export function hoursText(d: Pick<Driver, "work_start_min" | "work_start_max" | "work_end_min" | "work_end_max">, tx: (e: string, a: string) => string, lang: string): string | null {
  const one = (a?: number | null, b?: number | null) => (a == null ? null : b != null && b !== a ? `${clock(a, lang)}${tx(" or ", " أو ")}${clock(b, lang)}` : clock(a, lang));
  const s = one(d.work_start_min, d.work_start_max), e = one(d.work_end_min, d.work_end_max);
  return s && e ? tx(`${s} to ${e}`, `من ${s} إلى ${e}`) : s ? tx(`from ${s}`, `من ${s}`) : e ? tx(`until ${e}`, `حتى ${e}`) : null;
}
export const rowsN = (n: number, lang: string) => plural(n, lang, ["row", "rows"], ["صف واحد", "صفان", "صفوف", "صفًا"]);
/** A counted noun after a preposition: "في رحلتين", not "في رحلتان". */
export const after = (counted: string) => counted.replace(/(ت|ق|ط|ص|ف)ان( ملاكي)?$/, "$1ين$2");

export const outsideN = (n: number, lang: string) => plural(n, lang, ["outside vehicle", "outside vehicles"], ["سيارة خارجية واحدة", "سيارتان خارجيتان", "سيارات خارجية", "سيارة خارجية"]);

/** What the vehicles are called. A company that works from sheets writes "باص" and "ملاكي" in its own lists, so its
 *  screens and messages say the same. The others keep their words, and English is the same for all.
 *  Its twins on the server are BUS and CAR in transport_msgs.py and the sentences of dispatch_engine/words.py. */
const FLEET = {
  lines: { bus: "حافلة", the: "الحافلة", his: "حافلته", none: "بلا حافلة", pick: "اختر حافلة", usual: "الحافلة المعتادة", sleeps: "مبيت الحافلة", car: "سيارة خاصة", drivesCar: "يقود سيارة خاصة", byCar: "بسيارة خاصة",
    broke: "تعطلت الحافلة", twice: "الحافلة على رحلة أخرى في الوقت نفسه", off: "الحافلة غير متاحة", expired: "رخصة الحافلة منتهية", small: "رخصته لا تسمح بهذه الحافلة", licence: "رخصته لا تسمح بحافلة", moves: "تنتقل الحافلة مع سائقها", fresh: "حافلة جديدة", waiting: "لم ترسل الحافلات التي على الطريق موقعها بعد.", quiet: "لا توجد حافلات على الطريق الآن. تظهر كل حافلة هنا عند بدء رحلتها.",
    n: ["حافلة واحدة", "حافلتان", "حافلات", "حافلة"], cars: ["سيارة خاصة واحدة", "سيارتان خاصتان", "سيارات خاصة", "سيارة خاصة"] },
  sheets: { bus: "باص", the: "الباص", his: "باصه", none: "بلا باص", pick: "اختر الباص", usual: "الباص المعتاد", sleeps: "مبيت الباص", car: "ملاكي", drivesCar: "يقود سيارة ملاكي", byCar: "بملاكي",
    broke: "الباص تعطل", twice: "الباص على رحلة أخرى في الوقت نفسه", off: "الباص غير متاح", expired: "رخصة الباص منتهية", small: "رخصته لا تسمح بهذا الباص", licence: "رخصته لا تسمح بباص", moves: "ينتقل الباص مع سائقه", fresh: "باص جديد", waiting: "لم ترسل الباصات التي على الطريق موقعها بعد.", quiet: "لا توجد باصات على الطريق الآن. يظهر كل باص هنا عند بدء رحلته.",
    n: ["باص واحد", "باصان", "باصات", "باصًا"], cars: ["سيارة ملاكي", "سيارتان ملاكي", "سيارات ملاكي", "سيارة ملاكي"] },
} satisfies Record<string, Record<string, string | [string, string, string, string]>>;
export const fleet = (refs: Refs) => (refs.sites.length ? FLEET.sheets : FLEET.lines);
type Four = [string, string, string, string];
export const vansN = (n: number, lang: string, refs: Refs) => plural(n, lang, ["bus", "buses"], fleet(refs).n as Four);
export const privateN = (n: number, lang: string, refs: Refs) => plural(n, lang, ["car", "cars"], fleet(refs).cars as Four);

export const LEAVE: Record<string, [string, string]> = {
  annual: ["Annual leave", "إجازة سنوية"], sick: ["Sick leave", "إجازة مرضية"], family: ["Family circumstance", "ظرف عائلي"], no_show: ["Did not come", "لم يحضر"], excused: ["Excused", "معتذر"], other: ["Other", "سبب آخر"],
  service: ["Service", "صيانة دورية"], repair: ["Repair", "إصلاح عطل"], accident: ["Accident", "حادث"],
};
export const PROBLEM: Record<string, [string, string]> = {
  sick: ["Sick", "مريض"], cannot_come: ["Cannot come", "لا يستطيع الحضور"], late: ["Will be late", "سيتأخر"], bus: ["Problem with the bus", "مشكلة في الحافلة"], breakdown: ["The bus broke down", "تعطلت الحافلة"], accident: ["Accident", "حادث"], other: ["Another problem", "مشكلة أخرى"],
};
export const LICENCE: Record<string, [string, string]> = { first: ["First class", "درجة أولى"], second: ["Second class", "درجة ثانية"], third: ["Third class", "درجة ثالثة"], private: ["Private", "خاصة"] };

export function offText(off: Off, tx: Tx, lang: string): string {
  if (!off) return "";
  const until = off.from_min != null ? tx(` from ${clock(off.from_min, "en")}`, ` من ${clock(off.from_min, lang)}`) : off.until ? tx(` until ${dayName(off.until, "en", { day: "numeric", month: "short" })}`, ` حتى ${dayName(off.until, "ar", { day: "numeric", month: "long" })}`) : "";
  if (off.why === "leave") return (off.reason && LEAVE[off.reason] ? tx(...LEAVE[off.reason]) : tx("On leave", "في إجازة")) + until;
  if (off.why === "sick") return tx("Ill", "مريض");
  if (off.why === "cannot_come") return tx("Cannot come", "اعتذر عن الحضور");
  if (off.why === "suspended") return tx("Suspended", "موقوف");
  if (off.why === "maintenance") return tx("In maintenance", "في الصيانة") + until;
  if (off.why === "out") return tx("Out of service", "خارج الخدمة");
  return lang === "ar" ? "لم يعد متاحًا" : "No longer available";
}

/** What is wrong, in one short line. */
export function issueText(i: Issue, refs: Refs, byId: Map<string, Row>, tx: Tx, lang: string): string {
  const other = i.other ? byId.get(i.other) : undefined, W = fleet(refs);
  const on = other ? `${refs.nameOf(other)}، ${clock(other.depart_min, lang)}`.replace("، ", lang === "ar" ? "، " : ", ") : "";
  switch (i.code) {
    case "no_driver": {
      const who = i.usual ? shortName(refs.driver.get(i.usual)?.name) : "";
      if (!i.why || !who) return tx("No driver", "بلا سائق");
      return `${who}: ${offText(i as unknown as Off, tx, lang)}`;
    }
    case "no_bus": {
      const no = i.usual ? refs.bus.get(i.usual)?.no : "";
      return !i.why || !no ? tx("No bus", W.none) : tx(`Bus ${no}: ${offText(i as unknown as Off, tx, lang)}`, `${W.the} ${no}: ${offText(i as unknown as Off, tx, lang)}`);
    }
    case "driver_twice": return tx(`The driver is on another trip at the same time: ${on}`, `السائق على رحلة أخرى في الوقت نفسه: ${on}`);
    case "driver_same_hour": return tx(`The driver has another group at the same hour: ${on}`, `مع السائق مجموعة أخرى في الساعة نفسها: ${on}`);
    case "bus_twice": return tx(`The bus is on another trip at the same time: ${on}`, `${W.twice}: ${on}`);
    case "driver_off": return tx("The driver is off: ", "السائق غير متاح: ") + offText(i as unknown as Off, tx, lang);
    case "bus_off": return tx("The bus is not available: ", `${W.off}: `) + offText(i as unknown as Off, tx, lang);
    case "driver_licence": return tx("The driver's licence has expired", "رخصة السائق منتهية");
    case "bus_licence": return tx("The bus licence has expired", W.expired);
    case "licence_class": return tx(`The licence does not cover a ${i.seats}-seat bus`, `${W.licence} ${num(i.seats, lang)} مقعدًا`);
    case "bus_small": return tx(`${i.seats} seats for ${i.expected ?? i.want} people`, `${num(i.seats, lang)} مقعدًا لعدد ${num(i.expected ?? i.want, lang)}`);
    case "driver_tight": case "bus_tight": return tx(`Only ${i.gap} min after the previous trip, needs about ${i.need}`, `${num(i.gap, lang)} دقيقة فقط بعد الرحلة السابقة، ويحتاج نحو ${num(i.need, lang)}`);
    case "driver_long": return tx(`A ${i.hours} h day`, `يوم عمل طوله ${num(i.hours, lang)} ساعة`);
    case "driver_rest": return tx(`Only ${i.hours} h of rest`, `راحته ${num(i.hours, lang, 1)} ساعات فقط`);
    case "pref_never": return tx("Not allowed here", "ممنوع هنا") + (i.note ? `: ${i.note}` : "");
    case "pref_avoid": return tx("Better avoided here", "يُفضَّل تجنبه هنا") + (i.note ? `: ${i.note}` : "");
    default: return i.code;
  }
}
export const issueTone = (i: Issue): Tone => (i.sev === "warn" ? "warn" : "bad");

/** Why the system suggests someone. */
export function whyText(w: Why, tx: Tx, lang: string): string | null {
  const n = (k: string) => Number(w[k] ?? 0);
  switch (w.code) {
    case "free": return tx("Free all day", "متفرغ اليوم كله");
    case "free_then": return tx("Free at this time", "متفرغ في هذا الوقت");
    case "tight": return tx(`Tight: ${n("gap")} min after their trip`, `الوقت ضيق: ${num(n("gap"), lang)} دقيقة بعد رحلته`);
    case "knows_line": return tx(`Drove this line ${n("times")} times`, `قاد هذا الخط ${plural(n("times"), lang, ["time", "times"], ["مرة", "مرتين", "مرات", "مرة"])}`);
    case "preferred": return tx("Preferred here", "مفضَّل هنا") + (w.note ? `: ${w.note}` : "");
    case "avoid": return tx("Better avoided here", "يُفضَّل تجنبه هنا") + (w.note ? `: ${w.note}` : "");
    case "long_day": return tx(`The day would be ${n("hours")} h long`, `يصبح يومه ${num(n("hours"), lang)} ساعة`);
    case "short_rest": return tx(`${n("hours")} h of rest only`, `راحته ${num(n("hours"), lang, 1)} ساعات فقط`);
    case "near_home": return tx(`Lives ${n("km")} km from the first stop`, `يسكن على بعد ${num(n("km"), lang, 1)} كم من أول محطة`);
    case "fewer_trips": return tx("Fewer trips than others lately", "رحلاته أقل من غيره مؤخرًا");
    case "rating": return tx("Highly rated", "تقييمه مرتفع");
    case "licence_expired": return tx("The licence has expired", "رخصته منتهية");
    case "own_bus": return tx("With their own bus", "ومعه حافلته");
    case "spare_bus": return tx("With a spare bus", "بحافلة احتياطية");
    case "no_bus_free": return tx("No free bus for them", "لا توجد حافلة متاحة له");
    default: return null;
  }
}

export function untilText(min: number, tx: Tx, lang: string): string {
  if (Math.abs(min) < 1) return tx("now", "الآن");
  return min > 0 ? tx(`in ${fmtSpan(min * 60, "en")}`, `بعد ${fmtSpan(min * 60, lang)}`) : tx(`${fmtSpan(-min * 60, "en")} ago`, `منذ ${fmtSpan(-min * 60, lang)}`);
}

/* ------------------------------------------------------------ small parts --- */

export function DirMark({ d, className = "" }: { d: Dir; className?: string }) {
  const { tx } = useT();
  return (
    <span className={cx("inline-flex shrink-0 items-center text-faint", className)} title={dirWord(d, tx)} aria-label={dirWord(d, tx)}>
      <svg width="13" height="13" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className={d === "in" ? "rtl:-scale-x-100" : "-scale-x-100 rtl:scale-x-100"} aria-hidden>
        <path d="M2 7h9M7.6 3.4 11.2 7l-3.6 3.6" />
      </svg>
    </span>
  );
}

export function LineName({ name, client, code, strong = true, className = "" }: { name: ReactNode; client?: string | null; code?: string | null; strong?: boolean; className?: string }) {
  return (
    <span className={cx("block min-w-0", className)}>
      <span className={cx("block truncate", strong ? "font-medium text-fg" : "text-body")} title={typeof name === "string" ? name : undefined}>{name}</span>
      {(client || code) && <span className="block truncate text-[13px] text-muted">{client}{client && code ? " " : ""}{code && <bdi className="text-faint">{code}</bdi>}</span>}
    </span>
  );
}

export function DriverTag({ refs, id, short = false }: { refs: Refs; id: string | null | undefined; short?: boolean }) {
  const d = id ? refs.driver.get(id) : null;
  return d ? <bdi className="truncate" title={d.name}>{short ? shortName(d.name) : d.name}</bdi> : null;
}
export function BusTag({ refs, id }: { refs: Refs; id: string | null | undefined }) {
  const b = id ? refs.bus.get(id) : null;
  return b ? <Plate n={b.no} /> : null;
}

/** sent → seen → confirmed, with the time of the last step. */
export function Told({ r, compact = false }: { r: Row; compact?: boolean }) {
  const { tx, lang } = useT();
  if (!r.pub) return <span className="text-faint">{tx("Not published", "لم تُنشر")}</span>;
  const c = r.confirmed_at, s = r.seen_at, x = r.sent_at;
  const tone: Tone = c ? "good" : s ? "info" : "none";
  const word = c ? tx("Confirmed", "أكّد") : s ? tx("Seen", "شاهدها") : x ? tx("Sent", "أُرسلت") : tx("Published", "نُشرت");
  const at = c ?? s ?? x;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <Dot tone={tone} hollow={!c && !s} />
      <span className={c ? "text-accent" : "text-body"}>{word}</span>
      {!compact && at && <span className="text-[13px] text-faint tnum">{fmtTime(at, lang)}</span>}
    </span>
  );
}
