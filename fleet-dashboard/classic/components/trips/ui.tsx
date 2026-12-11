"use client";

// Small shared pieces of the Trips feature, also meant for the Alerts redesign:
// status pill, severity counts, trip number chip, durations and deltas.

import { useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import { localizeDigits } from "@/lib/time";
import type { Severity, SevCounts, TripStatus } from "@/lib/trips";
import { tripHref } from "@/lib/trips";

export const SEV: Record<Severity | "info", { dot: string; text: string; ring: string; bg: string; hex: string }> = {
  red: { dot: "bg-red-500", text: "text-red-300", ring: "border-red-500/40", bg: "bg-red-500/10", hex: "#ef4444" },
  yellow: { dot: "bg-amber-400", text: "text-amber-300", ring: "border-amber-400/40", bg: "bg-amber-400/10", hex: "#f59e0b" },
  green: { dot: "bg-emerald-500", text: "text-emerald-300", ring: "border-emerald-500/30", bg: "bg-emerald-500/10", hex: "#3AA76D" },
  info: { dot: "bg-slate-500", text: "text-slate-300", ring: "border-slate-500/30", bg: "bg-slate-500/10", hex: "#64748b" },
};

const STATUS_STYLE: Record<TripStatus, string> = {
  live: "border-brand/50 bg-brand/15 text-brand-sage",
  completed: "border-ink-700 bg-ink-800/60 text-slate-300",
  cancelled: "border-slate-500/40 bg-slate-500/10 text-slate-400",
  upcoming: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  late_start: "border-amber-400/50 bg-amber-400/10 text-amber-300",
  not_started: "border-red-500/40 bg-red-500/10 text-red-300",
};

export function StatusPill({ status, small = false }: { status: TripStatus; small?: boolean }) {
  const { t } = useT();
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border font-medium ${small ? "px-2 py-0.5 text-[11px]" : "px-2.5 py-0.5 text-xs"} ${STATUS_STYLE[status]}`}>
      {status === "live" && (
        <span className="relative flex h-1.5 w-1.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand opacity-70" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-brand" />
        </span>
      )}
      {t(`tr.status.${status}`)}
    </span>
  );
}

/** ● 6  ● 4  ● 26 — red / yellow / green event counts (zeros fade out). */
export function SeverityCounts({ c, showGreen = true }: { c: SevCounts | null | undefined; showGreen?: boolean }) {
  const { t, lang } = useT();
  const all: Severity[] = showGreen ? ["red", "yellow", "green"] : ["red", "yellow"];
  // Zero levels are left out: a dot next to an Arabic zero (٠) reads as noise.
  const lv = c ? all.filter((k) => (c[k] ?? 0) > 0) : [];
  if (!c || !lv.length) return <span className="text-slate-600">—</span>;
  return (
    <span className="inline-flex items-center gap-2.5 tabular-nums">
      {lv.map((k) => (
        <span key={k} title={t(`tr.sev.${k}`)} className={"inline-flex items-center gap-1 text-xs " + SEV[k].text}>
          <span className={"h-1.5 w-1.5 rounded-full " + SEV[k].dot} />
          {localizeDigits(String(c[k] ?? 0), lang)}
        </span>
      ))}
    </span>
  );
}

/** The trip number as a quiet monospace chip that links to the trip (and copies on demand). */
export function TripCode({ code, href, copy = false, size = "sm" }: { code: string | null; href?: string; copy?: boolean; size?: "sm" | "lg" }) {
  const { t } = useT();
  const [done, setDone] = useState(false);
  if (!code) return <span className="text-xs text-slate-500">{t("tr.noNumber")}</span>;
  const cls = size === "lg"
    ? "font-mono text-2xl font-semibold tracking-tight text-white"
    : "font-mono text-[13px] font-semibold text-white";
  const body = href ? <Link href={href} className={cls + " hover:text-brand-sage"} dir="ltr">{code}</Link> : <span className={cls} dir="ltr">{code}</span>;
  if (!copy) return body;
  return (
    <span className="inline-flex items-center gap-2">
      {body}
      <button
        type="button"
        onClick={() => {
          navigator.clipboard?.writeText(code).then(() => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          });
        }}
        title={t("tr.copy")}
        aria-label={t("tr.copy")}
        className="rounded-md border border-ink-700 px-1.5 py-0.5 text-[11px] text-slate-400 transition-colors hover:border-brand hover:text-white print:hidden"
      >
        {done ? t("tr.copied") : (
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V6a2 2 0 0 1 2-2h9" /></svg>
        )}
      </button>
    </span>
  );
}

/** A link chip "TR-1042" for other pages (alerts, driver pages). */
export function TripLink({ id, code, event }: { id: string | null | undefined; code: string | null | undefined; event?: string | null }) {
  if (!id || !code) return null;
  return (
    <Link href={tripHref(id, event)} dir="ltr" className="inline-flex items-center rounded-md border border-ink-700 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-200 transition-colors hover:border-brand hover:text-brand-sage">
      {code}
    </Link>
  );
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
  const toneCls = tone === "bad" ? "text-red-300" : tone === "warn" ? "text-amber-300" : tone === "good" ? "text-brand-sage" : "text-white";
  return (
    <div className="min-w-0">
      <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">{label}</div>
      <div className={"mt-1 truncate text-lg font-semibold tabular-nums " + toneCls}>{value}</div>
      {sub ? <div className="mt-0.5 truncate text-xs text-slate-400">{sub}</div> : null}
    </div>
  );
}

export function Panel({ title, action, children, className = "" }: { title?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={"rounded-xl border border-ink-800 bg-ink-900/40 " + className}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b border-ink-800/80 px-4 py-2.5">
          <h2 className="text-[13px] font-semibold text-slate-200">{title}</h2>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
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
      className={className ?? "whitespace-nowrap rounded-md border border-ink-700 px-2 py-1 text-xs text-slate-300 hover:border-brand hover:text-white"}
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
