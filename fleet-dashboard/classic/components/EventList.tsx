"use client";

import { useT } from "@/lib/i18n";
import { type LogEvent } from "@/lib/manager";
import { alertText } from "@/lib/alertText";
import { fmtDateTime, localizeDigits } from "@/lib/time";
import Icon, { type IconName } from "@/classic/components/Icon";

// Per-type styling for the event badge — one entry for EVERY alert type the
// engine writes (shared with the Alerts page).
export const TYPE_STYLE: Record<string, { cls: string; icon: IconName }> = {
  speeding: { cls: "border-red-500/40 bg-red-500/10 text-red-300", icon: "warning" },
  off_route: { cls: "border-amber-500/40 bg-amber-500/10 text-amber-300", icon: "compass" },
  wrong_way: { cls: "border-red-500/40 bg-red-500/10 text-red-300", icon: "compass" },
  short_stop: { cls: "border-sky-500/40 bg-sky-500/10 text-sky-300", icon: "clock" },
  stop_missed: { cls: "border-orange-500/40 bg-orange-500/10 text-orange-300", icon: "clock" },
  offline: { cls: "border-slate-500/40 bg-slate-500/10 text-slate-300", icon: "signalOff" },
  long_stop: { cls: "border-violet-500/40 bg-violet-500/10 text-violet-300", icon: "pause" },
  gps_lost: { cls: "border-slate-500/40 bg-slate-500/10 text-slate-300", icon: "signalOff" },
  trip_not_started: { cls: "border-amber-500/40 bg-amber-500/10 text-amber-300", icon: "clock" },
  // trip-lifecycle log points
  trip_started: { cls: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300", icon: "play" },
  trip_ended: { cls: "border-rose-500/40 bg-rose-500/10 text-rose-300", icon: "stop" },
  connection_lost: { cls: "border-slate-500/40 bg-slate-500/10 text-slate-300", icon: "signalOff" },
  connection_restored: { cls: "border-blue-500/40 bg-blue-500/10 text-blue-300", icon: "signal" },
};
export const DEFAULT_STYLE: { cls: string; icon: IconName } = { cls: "border-slate-500/40 bg-slate-500/10 text-slate-300", icon: "dot" };

/** Renders a list of detected driver events. `showDriver=false` on a per-driver
 * view (the driver is already known). */
export default function EventList({
  events,
  showDriver = true,
  emptyText,
}: {
  events: LogEvent[];
  showDriver?: boolean;
  emptyText: string;
}) {
  const { t, lang } = useT();
  if (events.length === 0) {
    return <div className="rounded-lg border border-ink-800 px-4 py-6 text-center text-sm text-slate-500">{emptyText}</div>;
  }
  return (
    <div className="space-y-2">
      {events.map((e) => {
        const st = TYPE_STYLE[e.type] ?? DEFAULT_STYLE;
        return (
          <div key={e.id} className="rounded-lg border border-ink-800 bg-ink-900/40 p-3">
            <div className="flex items-start gap-3">
              <span className={"mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-sm " + st.cls}><Icon name={st.icon} /></span>
              <div className="min-w-0 flex-1">
                <div className="text-sm text-slate-200">
                  {showDriver && <span className="font-semibold text-white">{e.driver_name ?? "—"} </span>}
                  {showDriver && <span className="text-slate-400">{t("logs.on")} </span>}
                  <span className="inline-flex items-center gap-1 font-medium text-white"><Icon name="bus" />{e.vehicle_bus_number ?? "—"}</span>
                  <span className="text-slate-500"> · {t("logs.route")} </span>
                  <span className="text-slate-200">{e.route_name ? localizeDigits(e.route_name, lang) : "—"}</span>
                  <span className="text-slate-500"> — </span>
                  <span className={"font-semibold " + st.cls.split(" ").find((c) => c.startsWith("text-"))}>
                    {lang === "ar" && e.label_ar ? e.label_ar : e.label}
                  </span>
                </div>
                {(e.detail || e.detail_ar) && (
                  <div className="mt-0.5 text-xs text-slate-400">{alertText(lang, e.type, e.detail, e.detail_ar)}</div>
                )}
                <div className="mt-1 text-[11px] text-slate-500">{fmtDateTime(e.occurred_at, lang)}</div>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
