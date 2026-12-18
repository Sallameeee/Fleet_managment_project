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
          <div className="font-medium text-fg">{label}</div>
          <p className="mt-0.5 text-xs text-muted">{help}</p>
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
            (on ? "bg-accent-solid" : "bg-line-strong")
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
        <h2 className="t-sec">{t("speed.title")}</h2>
        <p className="mt-1 max-w-3xl text-sm text-muted">{t("speed.intro")}</p>
      </div>
      {error && <div className="note note-bad">{error}</div>}
      {data && !data.engine.enabled && (
        <div className="note note-warn">{t("speed.engineOff")}</div>
      )}
      {data && (
        <>
          <div className="divide-y divide-line border-y border-line">
            <div className="flex items-start justify-between gap-4 px-4 py-3">
              <div>
                <div className="font-medium text-fg">{t("speed.fleetMax")}</div>
                <p className="mt-0.5 text-xs text-muted">
                  {!data.fleet.enabled ? t("speed.fleetOff") : data.fleet.fallback_only ? t("speed.fleetFallback") : t("speed.fleetMaxHelp")}
                </p>
              </div>
              <div className="shrink-0 t-sec">
                {data.fleet.enabled && fleet != null ? L(`${Math.round(fleet)} ${t("speed.kmh")}`) : "—"}
              </div>
            </div>
            <Switch k="road_limits" label={t("speed.roadLimits")} help={t("speed.roadLimitsHelp")} />
            <Switch k="driver_display" label={t("speed.driverDisplay")} help={t("speed.driverDisplayHelp")} />
            <Switch k="grace" label={t("speed.grace")} help={t("speed.graceHelp")} />
            <Switch k="bus_law" label={t("speed.busLaw")} help={t("speed.busLawHelp")} />
          </div>

          <div className="grid gap-3 lg:grid-cols-2">
            <div className="border-t border-line pt-4 px-4 py-3">
              <div className="font-medium text-fg">{t("speed.howCombine")}</div>
              <ul className="mt-2 list-disc space-y-1.5 ps-5 text-sm text-body">
                {data.combine.map((c, i) => (
                  <li key={i}>{lang === "ar" ? c.ar : c.en}</li>
                ))}
              </ul>
            </div>
            <div className="border-t border-line pt-4 px-4 py-3">
              <div className="font-medium text-fg">{t("speed.law")}</div>
              <table className="tbl mt-2">
                <thead>
                  <tr>
                    <th className="text-start font-normal">{t("speed.lawRoad")}</th>
                    <th className="text-end font-normal">{t("speed.lawBus")}</th>
                    <th className="text-end font-normal">{t("speed.lawCar")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line text-body">
                  {data.law.table.map((r) => (
                    <tr key={r.road_en}>
                      <td>{lang === "ar" ? r.road_ar : r.road_en}</td>
                      <td className="text-end text-fg">{L(String(r.bus))}</td>
                      <td className="text-end">{L(String(r.car))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-[12px] text-faint">{lang === "ar" ? data.law.ref_ar : data.law.ref_en}</p>
              {!!data.law.sources?.length && (
                <p className="mt-1 text-[12px] text-faint">
                  {t("speed.lawSources")}:{" "}
                  {data.law.sources.map((u, i) => (
                    <span key={u}>
                      {i > 0 && " · "}
                      <a href={u} target="_blank" rel="noreferrer" className="underline hover:text-fg">
                        {new URL(u).hostname.replace(/^www\./, "")}
                      </a>
                    </span>
                  ))}
                </p>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
