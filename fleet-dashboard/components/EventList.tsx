"use client";

import { useT } from "@/lib/i18n";
import { type LogEvent } from "@/lib/manager";
import { alertText } from "@/lib/alertText";
import { fmtDateTime, localizeDigits } from "@/lib/time";
import Icon, { type IconName } from "@/components/Icon";

// Per-type styling for the event badge — one entry for EVERY alert type the
// engine writes (shared with the Alerts page).
export const TYPE_STYLE: Record<string, { cls: string; icon: IconName }> = {
  speeding: { cls: "border-bad-line bg-bad-soft text-bad", icon: "warning" },
  off_route: { cls: "border-warn-line bg-warn-soft text-warn", icon: "compass" },
  wrong_way: { cls: "border-bad-line bg-bad-soft text-bad", icon: "compass" },
  short_stop: { cls: "border-info-line bg-info-soft text-info", icon: "clock" },
  stop_missed: { cls: "border-warn-line bg-warn-soft text-warn", icon: "clock" },
  offline: { cls: "border-line-strong bg-hover text-body", icon: "signalOff" },
  long_stop: { cls: "border-violet-500/40 bg-violet-500/10 text-violet-300", icon: "pause" },
  gps_lost: { cls: "border-line-strong bg-hover text-body", icon: "signalOff" },
  trip_not_started: { cls: "border-warn-line bg-warn-soft text-warn", icon: "clock" },
  // trip-lifecycle log points
  trip_started: { cls: "border-accent-line bg-accent-soft text-accent", icon: "play" },
  trip_ended: { cls: "border-rose-500/40 bg-rose-500/10 text-rose-300", icon: "stop" },
  connection_lost: { cls: "border-line-strong bg-hover text-body", icon: "signalOff" },
  connection_restored: { cls: "border-info-line bg-info-soft text-info", icon: "signal" },
};
export const DEFAULT_STYLE: { cls: string; icon: IconName } = { cls: "border-line-strong bg-hover text-body", icon: "dot" };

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
    return <div className="rounded-lg border border-line px-4 py-6 text-center text-sm text-muted">{emptyText}</div>;
  }
  return (
    <div className="space-y-2">
      {events.map((e) => {
        const st = TYPE_STYLE[e.type] ?? DEFAULT_STYLE;
        return (
          <div key={e.id} className="rounded-lg border border-line bg-transparent p-3">
            <div className="flex items-start gap-3">
              <span className={"mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-sm " + st.cls}><Icon name={st.icon} /></span>
              <div className="min-w-0 flex-1">
                <div className="text-sm text-fg">
                  {showDriver && <span className="font-semibold text-fg">{e.driver_name ?? "—"} </span>}
                  {showDriver && <span className="text-muted">{t("logs.on")} </span>}
                  <span className="inline-flex items-center gap-1 font-medium text-fg"><Icon name="bus" />{e.vehicle_bus_number ?? "—"}</span>
                  <span className="text-muted"> · {t("logs.route")} </span>
                  <span className="text-fg">{e.route_name ? localizeDigits(e.route_name, lang) : "—"}</span>
                  <span className="text-muted"> — </span>
                  <span className={"font-semibold " + st.cls.split(" ").find((c) => c.startsWith("text-"))}>
                    {lang === "ar" && e.label_ar ? e.label_ar : e.label}
                  </span>
                </div>
                {(e.detail || e.detail_ar) && (
                  <div className="mt-0.5 text-xs text-muted">{alertText(lang, e.type, e.detail, e.detail_ar)}</div>
                )}
                <div className="mt-1 text-[12px] text-muted">{fmtDateTime(e.occurred_at, lang)}</div>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
