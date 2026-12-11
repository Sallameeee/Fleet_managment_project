"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getLogSettings, patchLogSettings, type LogSettingEvent, type LogSettings } from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import SeveritySettings from "@/components/SeveritySettings";
import SpeedLimitSettings from "@/components/SpeedLimitSettings";
import { PageHeader } from "@/components/ui";

/**
 * Edit Logs — per event type: log it or not, and its limit. Backed by
 * GET/PATCH /log-settings (organizations.log_settings). Module-aware: the
 * backend only returns the types that apply to this org's module, so nothing
 * from the other module can appear here. Detection reads the same settings on
 * every ping batch, for school and university alike.
 */
export default function EditLogsPage() {
  const { t, lang } = useT();
  // dict lookup with a fallback (t() returns the key itself when missing)
  const tOr = (key: string, fallback: string) => (t(key) === key ? fallback : t(key));
  const isSchool = useIsSchool();
  const toast = useToast();
  const [data, setData] = useState<LogSettings | null>(null);
  const [draft, setDraft] = useState<Record<string, { enabled: boolean; threshold: string; duration_s: string; notify: boolean }>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function seed(d: LogSettings) {
    setData(d);
    setDraft(
      Object.fromEntries(
        d.events.map((e) => [e.type, { enabled: e.enabled, threshold: e.threshold == null ? "" : String(e.threshold), duration_s: e.duration_s == null ? "" : String(e.duration_s), notify: e.notify !== false }]),
      ),
    );
  }

  useEffect(() => {
    getLogSettings()
      .then(seed)
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function save() {
    if (!data) return;
    setSaving(true);
    setError(null);
    try {
      const body: Record<string, { enabled?: boolean; threshold?: number; duration_s?: number; notify?: boolean }> = {};
      for (const e of data.events) {
        const v = draft[e.type];
        if (!v) continue;
        const entry: { enabled?: boolean; threshold?: number; duration_s?: number; notify?: boolean } = { enabled: v.enabled };
        if (e.notifiable) entry.notify = v.notify;
        if (e.default_threshold != null && v.threshold.trim() !== "") entry.threshold = Number(v.threshold);
        if (e.has_duration && v.duration_s.trim() !== "") entry.duration_s = Number(v.duration_s);
        body[e.type] = entry;
      }
      seed(await patchLogSettings(body));
      toast.success(t("editlogs.saved"));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  function resetDefaults() {
    if (!data) return;
    setDraft(
      Object.fromEntries(
        data.events.map((e) => [e.type, { enabled: true, threshold: e.default_threshold == null ? "" : String(e.default_threshold), duration_s: e.has_duration ? "60" : "", notify: true }]),
      ),
    );
  }

  const inputCls = "w-24 rounded-[6px] bg-sunken px-2 py-1.5 text-sm text-fg focus:border-accent-solid focus:outline-none disabled:opacity-50";

  return (
    <div>
      <PageHeader
        title={t("editlogs.title")}
        meta={t("editlogs.subtitle")}
      />

      {loading && <div className="text-muted">{t("common.loading")}</div>}
      {error && <div className="note note-bad mb-4">{error}</div>}

      {data && (
        <div className="space-y-4">
          {!data.configurable && (
            <div className="note note-warn">{t("editlogs.locked")}</div>
          )}
          <div className="tbl-wrap">
            <table className="tbl min-w-[640px]">
              <thead>
                <tr>
                  <th>{t("editlogs.event")}</th>
                  <th>{t("editlogs.logged")}</th>
                  <th>{t("editlogs.threshold")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {data.events.map((e: LogSettingEvent) => {
                  const v = draft[e.type];
                  if (!v) return null;
                  return (
                    <tr key={e.type} className={v.enabled ? "" : "opacity-60"}>
                      <td className="align-top">
                        <div className="font-medium text-fg">{lang === "ar" ? e.label_ar || tOr(`editlogs.type.${e.type}`, e.label) : e.label}</div>
                        <div className="text-xs text-muted">{lang === "ar" ? e.help_ar || tOr(`editlogs.help.${e.type}`, e.help) : e.help}</div>
                      </td>
                      <td className="align-top">
                        <label className="inline-flex cursor-pointer items-center gap-2">
                          <input
                            type="checkbox"
                            checked={v.enabled}
                            disabled={!data.configurable}
                            onChange={(ev) => setDraft((d) => ({ ...d, [e.type]: { ...d[e.type], enabled: ev.target.checked } }))}
                            className="h-5 w-5 "
                          />
                          <span className="text-sm text-body">{v.enabled ? t("common.yes") : t("common.no")}</span>
                        </label>
                        {e.notifiable && (
                          <label className="mt-2 flex cursor-pointer items-center gap-2 text-xs text-muted">
                            <input
                              type="checkbox"
                              checked={v.notify}
                              disabled={!data.configurable || !v.enabled}
                              onChange={(ev) => setDraft((d) => ({ ...d, [e.type]: { ...d[e.type], notify: ev.target.checked } }))}
                              className="h-4 w-4 "
                            />
                            {tOr("editlogs.notify", lang === "ar" ? "إشعار الإدارة" : "Notify admin")}
                          </label>
                        )}
                      </td>
                      <td className="align-top">
                        {e.default_threshold == null ? (
                          <span className="text-xs text-muted">{e.type === "short_stop" ? t("editlogs.noThreshold") : t("editlogs.noLimit")}</span>
                        ) : (
                          <div className="flex flex-wrap items-center gap-2">
                            <input
                              type="number"
                              min={e.min ?? 0}
                              max={e.max ?? undefined}
                              value={v.threshold}
                              disabled={!data.configurable || !v.enabled}
                              onChange={(ev) => setDraft((d) => ({ ...d, [e.type]: { ...d[e.type], threshold: ev.target.value } }))}
                              className={inputCls}
                            />
                            <span className="text-sm text-muted">{e.unit ? tOr(`editlogs.unit.${e.unit}`, e.unit) : ""}</span>
                            <span className="text-xs text-faint">({t("editlogs.default")} {e.default_threshold})</span>
                            {e.has_duration && (
                              <span className="flex items-center gap-1.5 text-sm text-muted">
                                · {t("editlogs.duration")}
                                <input
                                  type="number"
                                  min={0}
                                  max={900}
                                  value={v.duration_s}
                                  disabled={!data.configurable || !v.enabled}
                                  onChange={(ev) => setDraft((d) => ({ ...d, [e.type]: { ...d[e.type], duration_s: ev.target.value } }))}
                                  className={inputCls}
                                />
                                {t("editlogs.seconds")}
                              </span>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" onClick={resetDefaults} disabled={!data.configurable} className="btn btn-line disabled:opacity-50">
              {t("editlogs.resetDefaults")}
            </button>
            <Button onClick={save} loading={saving} disabled={!data.configurable} className="w-auto px-6">{t("common.save")}</Button>
          </div>
        </div>
      )}
      {/* Road speed limits (alerts Task 4): road limits, driver display, the law. */}
      <SpeedLimitSettings
        fleetKmh={(() => {
          const sp = data?.events.find((e) => e.type === "speeding");
          return sp && sp.explicit ? (sp.enabled ? sp.threshold : null) : undefined;
        })()}
      />
      {/* Importance levels: when an event is yellow / red (alerts Task 2). */}
      <SeveritySettings />
    </div>
  );
}
