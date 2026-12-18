"use client";

import { useEffect, useState } from "react";
import { getSpeedSettings, patchSpeedSettings, type SpeedPolicy, type SpeedSettings } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { localizeDigits } from "@/lib/time";
import { useToast } from "@/lib/toast";
import { runtimeEnv } from "@/lib/runtimeEnv";

/** Road speed limits (alerts Task 4) — feature flag, ON by default. */
export const ROAD_SPEED_LIMITS_UI = runtimeEnv("NEXT_PUBLIC_ROAD_SPEED_LIMITS") !== "0";

/**
 * Edit Logs card: road limits on/off, the driver display, the slow-down
 * distance, the fleet maximum (set in the Speeding row), how the limits combine
 * and the legal limits for buses. Plain words, Arabic first; nothing technical.
 */
export default function SpeedLimitSettings({ fleetKmh }: { fleetKmh?: number | null }) {
  const { t, lang } = useT();
  const toast = useToast();
  const [data, setData] = useState<SpeedSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<keyof SpeedPolicy | null>(null);
  const L = (x: string) => localizeDigits(x, lang);

  useEffect(() => {
    getSpeedSettings()
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function toggle(key: keyof SpeedPolicy) {
    if (!data) return;
    setSaving(key);
    setError(null);
    try {
      const next = await patchSpeedSettings({ [key]: !data.policy[key] });
      setData(next);
      toast.success(t("speed.saved"));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setSaving(null);
    }
  }

  if (!ROAD_SPEED_LIMITS_UI || (!data && !error)) return null;
  const fleet = fleetKmh !== undefined ? fleetKmh : data?.fleet.kmh;

  const Switch = ({ k, label, help }: { k: keyof SpeedPolicy; label: string; help: string }) => {
    const on = !!data?.policy[k];
    return (
      <div className="flex items-start justify-between gap-4 px-4 py-3">
        <div>
          <div className="font-medium text-white">{label}</div>
          <p className="mt-0.5 text-xs text-slate-500">{help}</p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label={label}
          disabled={saving !== null}
          onClick={() => toggle(k)}
          className={
            "relative mt-0.5 inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors disabled:opacity-60 " +
            (on ? "bg-brand" : "bg-ink-700")
          }
        >
          <span className={"inline-block h-5 w-5 rounded-full bg-white shadow transition-transform " + (on ? "translate-x-[22px] rtl:-translate-x-[22px]" : "translate-x-0.5 rtl:-translate-x-0.5")} />
        </button>
      </div>
    );
  };

  return (
    <section className="mt-8 space-y-3">
      <div>
        <h2 className="text-lg font-semibold text-white">{t("speed.title")}</h2>
        <p className="mt-1 max-w-3xl text-sm text-slate-400">{t("speed.intro")}</p>
      </div>
      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      {data && !data.engine.enabled && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-300">{t("speed.engineOff")}</div>
      )}
      {data && (
        <>
          <div className="divide-y divide-ink-800 rounded-xl border border-ink-800">
            <div className="flex items-start justify-between gap-4 px-4 py-3">
              <div>
                <div className="font-medium text-white">{t("speed.fleetMax")}</div>
                <p className="mt-0.5 text-xs text-slate-500">{data.fleet.enabled ? t("speed.fleetMaxHelp") : t("speed.fleetOff")}</p>
              </div>
              <div className="shrink-0 text-lg font-semibold text-white">
                {data.fleet.enabled && fleet != null ? L(`${Math.round(fleet)} ${t("speed.kmh")}`) : "—"}
              </div>
            </div>
            <Switch k="road_limits" label={t("speed.roadLimits")} help={t("speed.roadLimitsHelp")} />
            <Switch k="driver_display" label={t("speed.driverDisplay")} help={t("speed.driverDisplayHelp")} />
            <Switch k="grace" label={t("speed.grace")} help={t("speed.graceHelp")} />
          </div>

          <div className="grid gap-3 lg:grid-cols-2">
            <div className="rounded-xl border border-ink-800 px-4 py-3">
              <div className="font-medium text-white">{t("speed.howCombine")}</div>
              <ul className="mt-2 list-disc space-y-1.5 ps-5 text-sm text-slate-300">
                {data.combine.map((c, i) => (
                  <li key={i}>{lang === "ar" ? c.ar : c.en}</li>
                ))}
              </ul>
            </div>
            <div className="rounded-xl border border-ink-800 px-4 py-3">
              <div className="font-medium text-white">{t("speed.law")}</div>
              <table className="mt-2 w-full text-sm">
                <thead className="text-xs text-slate-500">
                  <tr>
                    <th className="py-1 text-start font-normal">{t("speed.lawRoad")}</th>
                    <th className="py-1 text-end font-normal">{t("speed.lawBus")}</th>
                    <th className="py-1 text-end font-normal">{t("speed.lawCar")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink-800 text-slate-300">
                  {data.law.table.map((r) => (
                    <tr key={r.road_en}>
                      <td className="py-1.5">{lang === "ar" ? r.road_ar : r.road_en}</td>
                      <td className="py-1.5 text-end font-medium text-white">{L(String(r.bus))}</td>
                      <td className="py-1.5 text-end">{L(String(r.car))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!!data.law.posted_to_bus?.length && (
                <p className="mt-2 text-xs text-slate-500">
                  {t("speed.postedToBus")}:{" "}
                  {L(data.law.posted_to_bus.map((p) => `${p.posted}${lang === "ar" ? "←" : "→"}${p.bus}`).join(" · "))}
                </p>
              )}
              <p className="mt-1 text-[11px] text-slate-600">{lang === "ar" ? data.law.ref_ar : data.law.ref_en}</p>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
