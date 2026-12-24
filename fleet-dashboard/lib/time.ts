/**
 * Display time for the whole dashboard: ALWAYS Africa/Cairo (DST-aware through
 * the IANA zone, never a fixed +2), whatever the viewer's computer is set to.
 * Stored times are UTC; slicing the raw string ("2026-12-01T09:08…") showed the
 * alerts page two hours behind the times written inside the alert texts.
 *
 * Numerals: one style per language. Arabic UI → Arabic-Indic digits (٠١٢…, the
 * same digits the backend writes into Arabic messages); English UI → Western.
 */

export const TZ = "Africa/Cairo";

export function localeFor(lang: string): string {
  // "nu" pins the digits so a browser default can never mix styles.
  return lang === "ar" ? "ar-EG-u-nu-arab" : "en-GB-u-nu-latn";
}

/** Parse an ISO timestamp from the API. A value without an offset is UTC. */
export function toDate(iso: string | Date | null | undefined): Date | null {
  if (!iso) return null;
  if (iso instanceof Date) return Number.isNaN(iso.getTime()) ? null : iso;
  let s = String(iso).trim().replace(" ", "T");
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) s += "Z";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}

const made = new Map<string, Intl.DateTimeFormat>(); // making a formatter is slow: once per kind
function fmt(d: Date, lang: string, opts: Intl.DateTimeFormatOptions): string {
  const loc = localeFor(lang), k = loc + JSON.stringify(opts);
  let f = made.get(k);
  if (!f) made.set(k, (f = new Intl.DateTimeFormat(loc, { ...opts, timeZone: TZ })));
  return f.format(d);
}

/** "9:08 AM" / "٩:٠٨ ص" (Cairo). */
export function fmtTime(iso: string | Date | null | undefined, lang: string, seconds = false): string {
  const d = toDate(iso);
  if (!d) return "";
  return fmt(d, lang, { hour: "numeric", minute: "2-digit", ...(seconds ? { second: "2-digit" } : {}), hour12: true });
}

/** "1 Dec 2026" / "١ ديسمبر ٢٠٢٦" (Cairo). */
export function fmtDate(iso: string | Date | null | undefined, lang: string, withYear = true): string {
  const d = toDate(iso);
  if (!d) return "";
  return fmt(d, lang, { day: "numeric", month: "short", ...(withYear ? { year: "numeric" } : {}) });
}

/** "1 Dec, 9:08 AM" — or only the time when it is today in Cairo. */
export function fmtDateTime(iso: string | Date | null | undefined, lang: string, opts: { seconds?: boolean; alwaysDate?: boolean } = {}): string {
  const d = toDate(iso);
  if (!d) return "";
  const time = fmtTime(d, lang, !!opts.seconds);
  if (!opts.alwaysDate && cairoDay(d) === cairoDay(new Date())) return time;
  return `${fmt(d, lang, { day: "numeric", month: "short" })}${lang === "ar" ? "، " : ", "}${time}`;
}

/** The Cairo calendar day of a moment, "YYYY-MM-DD" (for filters and grouping). */
export function cairoDay(iso: string | Date | null | undefined): string {
  const d = toDate(iso);
  if (!d) return "";
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

const AR_DIGITS = "٠١٢٣٤٥٦٧٨٩";

/** One numeral style per language inside free text (messages, place names). */
export function localizeDigits(text: string | null | undefined, lang: string): string {
  if (!text) return "";
  if (lang === "ar") return text.replace(/[0-9]/g, (c) => AR_DIGITS[Number(c)]);
  return text.replace(/[٠-٩]/g, (c) => String(AR_DIGITS.indexOf(c)));
}

const unit = (n: number, lang: string, en: string, ar: [string, string, string, string]) => {
  const v = new Intl.NumberFormat(localeFor(lang)).format(n);
  if (lang !== "ar") return `${v} ${en}`;
  if (n === 1) return ar[0];
  if (n === 2) return ar[1];
  return `${v} ${n % 100 >= 3 && n % 100 <= 10 ? ar[2] : ar[3]}`;
};

/** A length of time in words: "40 s", "12 min", "1 h 5 min" / "٤٠ ثانية", "١٢ دقيقة". */
export function fmtSpan(seconds: number | null | undefined, lang: string): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "–";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return unit(s, lang, "s", ["ثانية واحدة", "ثانيتان", "ثوانٍ", "ثانية"]);
  const m = Math.round(s / 60);
  if (m < 60) return unit(m, lang, "min", ["دقيقة واحدة", "دقيقتان", "دقائق", "دقيقة"]);
  const h = Math.floor(m / 60);
  if (h >= 48) return unit(Math.round(h / 24), lang, "days", ["يوم واحد", "يومان", "أيام", "يومًا"]);
  const hh = unit(h, lang, "h", ["ساعة", "ساعتان", "ساعات", "ساعة"]);
  return m % 60 ? `${hh}${lang === "ar" ? " و" : " "}${unit(m % 60, lang, "min", ["دقيقة", "دقيقتان", "دقائق", "دقيقة"])}` : hh;
}

/** "just now", "4 min ago" / "الآن", "منذ ٤ دقائق". */
export function fmtAgo(iso: string | Date | null | undefined, lang: string): string {
  const d = toDate(iso);
  if (!d) return "–";
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 45) return lang === "ar" ? "الآن" : "just now";
  const h = s / 3600;
  const t = h >= 2 && h < 48 ? fmtSpan(Math.round(h) * 3600, lang) : fmtSpan(s, lang);
  return lang === "ar" ? `منذ ${t.replace("دقيقتان", "دقيقتين").replace("ساعتان", "ساعتين").replace("يومان", "يومين")}` : `${t} ago`;
}
