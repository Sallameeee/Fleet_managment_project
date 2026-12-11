"use client";

// Small shared pieces of the Trips feature, also meant for the Alerts redesign:
// status pill, severity counts, trip number chip, durations and deltas.

import { useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import { Ic } from "@/components/ui";
import { localizeDigits } from "@/lib/time";
import type { Severity, SevCounts, TripStatus } from "@/lib/trips";
import { tripHref } from "@/lib/trips";

export const SEV: Record<Severity | "info", { dot: string; text: string; ring: string; bg: string; hex: string }> = {
  red: { dot: "bg-bad-solid", text: "text-bad", ring: "border-bad-line", bg: "bg-bad-soft", hex: "#cb3a2d" },
  yellow: { dot: "bg-warn-solid", text: "text-warn", ring: "border-warn-line", bg: "bg-warn-soft", hex: "#d68e1b" },
  green: { dot: "bg-accent-solid", text: "text-accent", ring: "border-accent-line", bg: "bg-accent-soft", hex: "#257c50" },
  info: { dot: "bg-faint", text: "text-muted", ring: "border-line-strong", bg: "bg-hover", hex: "#8a968f" },
};

const STATUS_CHIP: Record<TripStatus, string> = {
  live: "chip-good",
  completed: "",
  cancelled: "chip-line",
  upcoming: "chip-info",
  late_start: "chip-warn",
  not_started: "chip-bad",
};

export function StatusPill({ status }: { status: TripStatus; small?: boolean }) {
  const { t } = useT();
  return (
    <span className={`chip ${STATUS_CHIP[status]}`}>
      {status === "live" && <span className="dot dot-good live-dot" />}
      {t(`tr.status.${status}`)}
    </span>
  );
}

/** Events of a trip in words: "2 serious, 3 to check" (the informational ones only on request). */
export function SeverityCounts({ c, showGreen = false }: { c: SevCounts | null | undefined; showGreen?: boolean }) {
  const { lang, tx } = useT();
  const n = (v: number) => localizeDigits(String(v), lang);
  const parts = [
    c?.red ? <span key="r" className="font-medium text-bad">{tx(`${n(c.red)} serious`, `${n(c.red)} خطير`)}</span> : null,
    c?.yellow ? <span key="y" className="text-warn">{tx(`${n(c.yellow)} to check`, `${n(c.yellow)} للمراجعة`)}</span> : null,
    showGreen && c?.green ? <span key="g" className="text-muted">{tx(`${n(c.green)} notes`, `${n(c.green)} ملاحظة`)}</span> : null,
  ].filter(Boolean);
  if (!parts.length) return <span className="text-faint">{tx("None", "لا شيء")}</span>;
  return <span className="inline-flex flex-wrap gap-x-2.5 tnum">{parts}</span>;
}

/** The trip number, set like a ticket number; links to the trip and copies on demand. */
export function TripCode({ code, href, copy = false, size = "sm" }: { code: string | null; href?: string; copy?: boolean; size?: "sm" | "lg" }) {
  const { t } = useT();
  const [done, setDone] = useState(false);
  if (!code) return <span className="text-[12.5px] text-muted">{t("tr.noNumber")}</span>;
  const cls = size === "lg" ? "t-page tnum" : "font-semibold text-fg tnum";
  const body = href ? <Link href={href} className={cls + " hover:underline"} dir="ltr">{code}</Link> : <span className={cls} dir="ltr">{code}</span>;
  if (!copy) return body;
  return (
    <span className="inline-flex items-center gap-1.5">
      {body}
      <button
        type="button"
        onClick={() => navigator.clipboard?.writeText(code).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); })}
        title={t("tr.copy")}
        aria-label={t("tr.copy")}
        className="btn btn-icon btn-sm print:hidden"
      >
        {done ? <Ic n="check" size={15} className="text-accent" /> : <Ic n="copy" size={15} />}
      </button>
    </span>
  );
}

/** A link chip "TR-1042" for other pages (alerts, driver pages). */
export function TripLink({ id, code, event }: { id: string | null | undefined; code: string | null | undefined; event?: string | null }) {
  if (!id || !code) return null;
  return <Link href={tripHref(id, event)} dir="ltr" className="plate !font-medium hover:!shadow-[inset_0_0_0_1px_rgb(var(--accent-solid))] hover:text-accent">{code}</Link>;
}

/** 2 h 14 min · 14 min · 45 s */
export function fmtDur(s: number | null | undefined, lang: string): string {
  if (s === null || s === undefined || !Number.isFinite(s)) return "—";
  const v = Math.max(0, Math.round(s));
  const h = Math.floor(v / 3600);
  const m = Math.floor((v % 3600) / 60);
  const sec = v % 60;
  const ar = lang === "ar";
  let out: string;
  if (h) out = ar ? `${h} س ${m ? `${m} د` : ""}` : `${h} h ${m ? `${m} min` : ""}`;
  else if (m) out = ar ? `${m} د` : `${m} min`;
  else out = ar ? `${sec} ث` : `${sec} s`;
  return localizeDigits(out.trim(), lang);
}

/** "+14 min late" / "3 min early" / "on time" for a start or stop delta. */
export function fmtDelta(s: number | null | undefined, lang: string, t: (k: string) => string, tolerance = 60): { text: string; tone: "late" | "early" | "ok" } | null {
  if (s === null || s === undefined) return null;
  if (Math.abs(s) <= tolerance) return { text: t("tr.onTimeShort"), tone: "ok" };
  const d = fmtDur(Math.abs(s), lang);
  return s > 0 ? { text: `${d} ${t("tr.late")}`, tone: "late" } : { text: `${d} ${t("tr.early")}`, tone: "early" };
}

export function fmtNum(v: number | null | undefined, lang: string, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return new Intl.NumberFormat(lang === "ar" ? "ar-EG-u-nu-arab" : "en-GB", { maximumFractionDigits: digits, minimumFractionDigits: 0 }).format(v);
}

/** A labelled figure for headers and summaries. */
export function Figure({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "warn" | "bad" | "good" }) {
  const toneCls = tone === "bad" ? "text-bad" : tone === "warn" ? "text-warn" : tone === "good" ? "text-accent" : "text-fg";
  return (
    <div className="min-w-0">
      <div className="t-label">{label}</div>
      <div className={"mt-0.5 truncate text-[19px] font-semibold tnum " + toneCls}>{value}</div>
      {sub ? <div className="mt-0.5 text-[12.5px] leading-snug text-muted">{sub}</div> : null}
    </div>
  );
}

/** A titled part of a page: heading and a hairline, not a box. */
export function Panel({ title, action, children, className = "" }: { title?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={"min-w-0 " + className}>
      {(title || action) && (
        <header className="mb-2 flex items-center justify-between gap-3">
          <h2 className="t-sec">{title}</h2>
          {action}
        </header>
      )}
      <div>{children}</div>
    </section>
  );
}

/** "Trips" button for a driver, vehicle or route row: opens the trips list
 *  filtered to it over the last 30 days. */
export function TripsOfLink({ by, id, label, className }: { by: "driver" | "vehicle" | "route"; id: string; label: string; className?: string }) {
  return (
    <Link
      href={`/manager/trips?${by}=${encodeURIComponent(id)}&preset=30d`}
      title={label}
      className={className ?? "btn btn-quiet btn-sm"}
    >
      {label}
    </Link>
  );
}

/** "15 times" / "١٥ مرة" — Arabic counted-noun agreement (مرة / مرتان / مرات / مرة). */
export function timesText(n: number, lang: string): string {
  if (lang !== "ar") return `${n} ${n === 1 ? "time" : "times"}`;
  if (n === 1) return "مرة واحدة";
  if (n === 2) return "مرتان";
  const d = n.toLocaleString("ar-EG", { useGrouping: false });
  return n >= 3 && n <= 10 ? `${d} مرات` : `${d} مرة`;
}

/** Separator between short facts. In Arabic a middle dot reads like the Arabic
 *  zero (١ · ديسمبر looks like ١٠ ديسمبر), so Arabic uses its own comma. */
export function dot(lang: string): string {
  return lang === "ar" ? "، " : " · ";
}

/** Arabic counted noun: 1 → one, 2 → two, 3–10 → plural, 11+ → singular accusative. */
export function countAr(n: number, one: string, two: string, few: string, many: string): string {
  if (n === 1) return one;
  if (n === 2) return two;
  const d = n.toLocaleString("ar-EG", { useGrouping: false });
  return n >= 3 && n <= 10 ? `${d} ${few}` : `${d} ${many}`;
}
