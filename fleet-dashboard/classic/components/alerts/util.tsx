"use client";

// Small shared pieces of the Alerts page: filling {placeholders}, "5 min ago",
// the worst value and the limit in words, a once-a-second clock for live
// durations, and the severity chip.

import { useEffect, useState } from "react";
import type { Severity } from "@/lib/manager";
import type { Alert } from "@/lib/alerts";
import { fmtDur, fmtNum, countAr } from "@/classic/components/trips/ui";
import { fmtDate, localizeDigits } from "@/lib/time";

export function fill(s: string, vars: Record<string, string | number>): string {
  return s.replace(/\{(\w+)\}/g, (_, k) => (vars[k] !== undefined ? String(vars[k]) : `{${k}}`));
}

/** The School wording of a string when it has one (supervisors, students). */
export function schoolT(t: (k: string) => string, isSchool: boolean): (k: string) => string {
  return (k: string) => {
    if (!isSchool) return t(k);
    const v = t(`${k}.school`);
    return v === `${k}.school` ? t(k) : v;
  };
}

/** Re-render every `ms` (live durations, "2 min ago"). */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}

export function ago(iso: string | null | undefined, lang: string, t: (k: string) => string, now = Date.now()): string {
  if (!iso) return "";
  const s = (now - new Date(iso).getTime()) / 1000;
  if (s < 45) return t("al.ago.now");
  if (s > 12 * 3600) return fmtDate(iso, lang, false);
  return fill(t("al.ago"), { d: fmtDur(s, lang) });
}

/** How long the alert lasted; live (ticking) while it is still going on. */
export function lastedS(a: Alert, now = Date.now()): number | null {
  if (a.status === "ongoing" && a.started_at) return Math.max(0, (now - new Date(a.started_at).getTime()) / 1000);
  return a.duration_s ?? null;
}

const UNIT: Record<string, { en: string; ar: string }> = {
  kmh: { en: "km/h", ar: "كم/س" },
  "km/h": { en: "km/h", ar: "كم/س" },
  m: { en: "m", ar: "م" },
  min: { en: "min", ar: "د" },
  s: { en: "s", ar: "ث" },
};

/** The worst value of the alert, in words ("124 km/h", "3.3 km", "18 min"), or null when it has none worth showing. */
export function worstText(a: Alert, lang: string): string | null {
  if (a.peak_value == null) return null;
  const ar = lang === "ar";
  if (a.type === "speeding") return `${fmtNum(a.peak_value, lang, 0)} ${ar ? "كم/س" : "km/h"}`;
  if (a.type === "off_route" || a.type === "wrong_way") {
    const m = a.peak_value;
    return m >= 1000 ? `${fmtNum(m / 1000, lang, 1)} ${ar ? "كم" : "km"}` : `${fmtNum(m, lang, 0)} ${ar ? "م" : "m"}`;
  }
  if (a.type === "running_late") return `${fmtNum(a.peak_value, lang, 0)} ${ar ? "د" : "min"}`;
  const u = a.value_unit ? UNIT[a.value_unit] : null;
  if (!u) return null;
  return `${fmtNum(a.peak_value, lang, 1)} ${ar ? u.ar : u.en}`;
}

/** "80 km/h, posted road limit" */
export function limitText(a: Alert, lang: string, t: (k: string) => string): string | null {
  if (a.limit_value == null) return null;
  const ar = lang === "ar";
  let v: string;
  if (a.type === "speeding") v = `${fmtNum(a.limit_value, lang, 0)} ${ar ? "كم/س" : "km/h"}`;
  else if (a.type === "off_route" || a.type === "wrong_way") v = `${fmtNum(a.limit_value, lang, 0)} ${ar ? "م" : "m"}`;
  else if (a.type === "running_late") v = `${fmtNum(a.limit_value, lang, 0)} ${ar ? "د" : "min"}`;
  else v = localizeDigits(String(a.limit_value), lang);
  const src = a.limit_source ? t(`al.src.${a.limit_source}`) : "";
  return src && !src.startsWith("al.src.") ? `${v}${ar ? "، " : ", "}${src}` : v;
}

export const SEV_HEX: Record<Severity, string> = { red: "#ef4444", yellow: "#f59e0b", green: "#3AA76D" };

/** Arabic counted nouns used on this page. */
export function countWord(n: number, lang: string, en: [string, string], ar: [string, string, string, string]): string {
  if (lang !== "ar") return `${n} ${n === 1 ? en[0] : en[1]}`;
  return countAr(n, ar[0], ar[1], ar[2], ar[3]);
}

export const alertsWord = (n: number, lang: string) =>
  countWord(n, lang, ["alert", "alerts"], ["تنبيه واحد", "تنبيهان", "تنبيهات", "تنبيهًا"]);
export const driversWord = (n: number, lang: string) =>
  countWord(n, lang, ["driver", "drivers"], ["سائق واحد", "سائقان", "سائقين", "سائقًا"]);

export function SevChip({ s, t, small = false }: { s: Severity; t: (k: string) => string; small?: boolean }) {
  const cls =
    s === "red"
      ? "bg-red-500/15 text-red-300 ring-red-500/40"
      : s === "yellow"
        ? "bg-amber-400/10 text-amber-300 ring-amber-400/40"
        : "bg-emerald-500/10 text-emerald-300/90 ring-emerald-500/25";
  return (
    <span className={"inline-flex items-center gap-1.5 whitespace-nowrap rounded-full ring-1 " + cls + (small ? " px-1.5 py-px text-[10px]" : " px-2 py-0.5 text-[11px] font-medium")}>
      <span className={"h-1.5 w-1.5 rounded-full " + (s === "red" ? "bg-red-400" : s === "yellow" ? "bg-amber-400" : "bg-emerald-400")} />
      {t("sev." + s)}
    </span>
  );
}

export function LivePill({ t }: { t: (k: string) => string }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full bg-sky-500/15 px-2 py-0.5 text-[11px] font-medium text-sky-300">
      <span className="relative flex h-1.5 w-1.5">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-60" />
        <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-sky-400" />
      </span>
      {t("ev.ongoing")}
    </span>
  );
}
