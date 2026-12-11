"use client";

import { useEffect, useState } from "react";
import { getDriverReadiness, type DriverReadiness, type ReadinessItem, type ReadinessSummary } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import Modal from "@/classic/components/Modal";

/** "{n} to improve" → "3 to improve". */
export function fmt(s: string, vars: Record<string, string | number>): string {
  return s.replace(/\{(\w+)\}/g, (_, k) => (vars[k] === undefined ? `{${k}}` : String(vars[k])));
}

/** "5 minutes ago" / "منذ ٥ دقائق" (Cairo phones report UTC; the browser shows local). */
export function timeAgo(iso: string | null | undefined, lang: string): string {
  if (!iso) return "—";
  const ms = new Date(iso).getTime();
  if (Number.isNaN(ms)) return "—";
  const s = Math.round((ms - Date.now()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(lang === "ar" ? "ar-EG" : "en", { numeric: "auto" });
  const a = Math.abs(s);
  if (a < 60) return rtf.format(Math.round(s), "second");
  if (a < 3600) return rtf.format(Math.round(s / 60), "minute");
  if (a < 86400) return rtf.format(Math.round(s / 3600), "hour");
  return rtf.format(Math.round(s / 86400), "day");
}

const TONE: Record<string, string> = {
  ready: "border-brand/30 bg-brand/10 text-brand-sage",
  warnings: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  not_ready: "border-red-500/40 bg-red-500/10 text-red-300",
  stale: "border-ink-700 bg-ink-800 text-slate-400",
  never: "border-ink-700 bg-transparent text-slate-500",
};

const DOT: Record<string, string> = {
  ready: "bg-brand-sage",
  warnings: "bg-amber-400",
  not_ready: "bg-red-400",
  stale: "bg-slate-500",
  never: "bg-slate-600",
};

/** Compact cell for the drivers list: state pill + app version under it. */
export function ReadinessCell({ summary, onOpen }: { summary?: ReadinessSummary; onOpen: () => void }) {
  const { t } = useT();
  const s = summary ?? { state: "never" as const };
  const label =
    s.state === "warnings" ? fmt(t("ready.state.warnings"), { n: s.warning_count ?? 0 }) : t(`ready.state.${s.state}`);
  return (
    <button
      onClick={onOpen}
      title={t("ready.open")}
      aria-label={`${t("ready.open")}: ${label}`}
      className="group flex flex-col items-start gap-1 rounded-lg text-start focus:outline-none focus-visible:ring-2 focus-visible:ring-brand"
    >
      <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${TONE[s.state]}`}>
        <span className={`h-1.5 w-1.5 rounded-full ${DOT[s.state]}`} />
        {label}
      </span>
      {s.app_version && (
        <span className={`text-[11px] ${s.outdated ? "font-semibold text-amber-300" : "text-slate-500"} group-hover:text-slate-300`}>
          v{s.app_version}
        </span>
      )}
    </button>
  );
}

function StatusIcon({ item }: { item: ReadinessItem }) {
  const good = item.status === "ok" || item.status === "confirmed";
  const color = good
    ? "text-brand-sage"
    : item.blocking && item.status !== "unknown"
      ? "text-red-400"
      : item.status === "unknown"
        ? "text-slate-500"
        : "text-amber-400";
  return (
    <span className={`mt-0.5 shrink-0 ${color}`} aria-hidden>
      {good ? (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10" /><path d="m8 12.5 2.8 2.8L16 10" /></svg>
      ) : item.status === "unknown" ? (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><circle cx="12" cy="12" r="10" /><path d="M12 17h.01M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6" /></svg>
      ) : (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"><circle cx="12" cy="12" r="10" /><path d="M12 7v6M12 16.5h.01" /></svg>
      )}
    </span>
  );
}

/** The driver's last phone check, item by item, in plain words. */
export function ReadinessModal({ driverId, driverName, open, onClose }: { driverId: string | null; driverName: string; open: boolean; onClose: () => void }) {
  const { t, lang } = useT();
  const [data, setData] = useState<DriverReadiness | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !driverId) return;
    let alive = true;
    setData(null);
    setError(null);
    getDriverReadiness(driverId)
      .then((d) => alive && setData(d))
      .catch((e) => alive && setError(e instanceof Error ? e.message : t("common.loadFailed")));
    return () => {
      alive = false;
    };
  }, [open, driverId]);

  const r = data?.readiness ?? null;
  const state = data?.summary.state ?? "never";
  const items = r ? [...r.items].sort((a, b) => rank(a) - rank(b)) : [];
  const detail = (i: ReadinessItem) => {
    if (!i.detail) return null;
    if (i.key === "battery_level" && /^\d+$/.test(i.detail)) return `${i.detail}%`;
    const k = `ready.detail.${i.detail}`;
    const v = t(k);
    return v === k ? null : v;
  };

  return (
    <Modal open={open} onClose={onClose} title={`${t("ready.title")}: ${driverName}`}>
      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-sm text-red-300">{error}</div>}
      {!error && !data && <p className="text-sm text-slate-400">{t("common.loading")}</p>}
      {data && !r && <p className="text-sm leading-relaxed text-slate-400">{t("ready.none")}</p>}
      {data && r && (
        <div className="space-y-5">
          <div className={`rounded-xl border px-4 py-3 ${TONE[state]}`}>
            <p className="text-sm font-semibold">
              {state === "warnings" ? fmt(t("ready.state.warnings"), { n: r.warning_count }) : t(`ready.state.${state}`)}
            </p>
            <p className="mt-0.5 text-sm text-slate-300">
              {t(`ready.summary.${r.ready ? (r.warning_count > 0 ? "warnings" : "ready") : "not_ready"}`)}
            </p>
            <p className="mt-2 text-xs text-slate-400">
              {fmt(t("ready.lastCheck"), { t: timeAgo(r.checked_at, lang), ctx: t(`ready.ctx.${r.context}`) })}
            </p>
          </div>

          <dl className="grid grid-cols-3 gap-3 text-sm">
            <div className="min-w-0">
              <dt className="text-xs text-slate-500">{t("ready.phone")}</dt>
              <dd className="truncate font-medium text-white" dir="ltr" title={`${r.manufacturer ?? ""} ${r.phone_model ?? ""}`}>
                {r.phone_model ?? "—"}
              </dd>
              {r.manufacturer && <dd className="truncate text-xs capitalize text-slate-500" dir="ltr">{r.manufacturer}</dd>}
            </div>
            <div>
              <dt className="text-xs text-slate-500">{t("ready.android")}</dt>
              <dd className="font-medium text-white" dir="ltr">{r.android_version ?? "—"}</dd>
              {r.sdk_int != null && <dd className="text-xs text-slate-500" dir="ltr">API {r.sdk_int}</dd>}
            </div>
            <div>
              <dt className="text-xs text-slate-500">{t("ready.app")}</dt>
              <dd className="font-medium text-white" dir="ltr">{r.app_version ? `${r.app_version} (${r.app_build})` : "—"}</dd>
              {data.summary.outdated && data.latest_release && (
                <dd className="text-xs font-semibold text-amber-300">{fmt(t("ready.outdated"), { v: data.latest_release.version })}</dd>
              )}
            </div>
          </dl>

          <ul className="divide-y divide-ink-800 rounded-xl border border-ink-800">
            {items.map((i) => {
              const d = detail(i);
              return (
                <li key={i.key} className="flex items-start gap-3 px-4 py-2.5">
                  <StatusIcon item={i} />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm text-white">{t(`ready.item.${i.key}`)}</p>
                    {d && <p className="text-xs text-slate-500">{d}</p>}
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <span className="text-xs text-slate-400">{t(`ready.st.${i.status}`)}</span>
                    {i.blocking && i.status !== "ok" && i.status !== "confirmed" && (
                      <span className="rounded-full bg-red-500/15 px-2 py-px text-[10px] font-semibold text-red-300">{t("ready.mustFix")}</span>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </Modal>
  );
}

/** Problems first (must-fix, then warnings), ready items last. */
function rank(i: ReadinessItem): number {
  const good = i.status === "ok" || i.status === "confirmed";
  if (good) return 3;
  if (i.blocking) return 0;
  return i.status === "unknown" ? 2 : 1;
}
