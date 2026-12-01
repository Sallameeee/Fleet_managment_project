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

function fmt(d: Date, lang: string, opts: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(localeFor(lang), { ...opts, timeZone: TZ }).format(d);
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
