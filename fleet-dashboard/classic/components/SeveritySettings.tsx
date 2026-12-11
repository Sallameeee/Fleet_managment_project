"use client";

import { useEffect, useState } from "react";
import {
  getSeveritySettings,
  patchSeveritySettings,
  type SeverityLevel,
  type SeveritySettings as Settings,
  type SeverityType,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { localizeDigits } from "@/lib/time";
import { useToast } from "@/lib/toast";
import Button from "@/classic/components/Button";

type Draft = Record<string, { yellow: Record<string, string>; red: Record<string, string>; extra: Record<string, string> }>;

function toDraft(types: SeverityType[], useDefaults = false): Draft {
  const lv = (l: SeverityLevel) => ({ value: l.value == null ? "" : String(l.value), minutes: l.minutes == null ? "" : String(l.minutes) });
  return Object.fromEntries(
    types.map((ty) => [
      ty.type,
      {
        yellow: lv(ty.yellow),
        red: lv(ty.red),
        extra: Object.fromEntries((ty.extra ?? []).map((x) => [x.key, String((useDefaults ? x.default : x.value ?? x.default) ?? "")])),
      },
    ]),
  );
}

/**
 * Importance levels (Edit Logs): when an event turns yellow (needs attention)
 * and red (urgent, with sound). Each level is reached by how big the event is
 * OR by how long it lasts. Plain words, Arabic first; nothing technical.
 */
export default function SeveritySettings() {
  const { t, lang } = useT();
  const toast = useToast();
  const [data, setData] = useState<Settings | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Task 3: when a bus counts as early / on time / late (labels only).
  const [win, setWin] = useState<{ early: string; late: string }>({ early: "", late: "" });

  useEffect(() => {
    getSeveritySettings()
      .then((d) => {
        setData(d);
        setDraft(toDraft(d.types));
        if (d.schedule) setWin({ early: String(d.schedule.early_min), late: String(d.schedule.late_min) });
      })
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function set(type: string, level: "yellow" | "red" | "extra", key: string, v: string) {
    setDraft((d) => ({ ...d, [type]: { ...d[type], [level]: { ...d[type][level], [key]: v } } }));
  }

  function defaults(ty: SeverityType) {
    setDraft((d) => ({ ...d, ...toDraft([{ ...ty, yellow: ty.default_yellow, red: ty.default_red }], true) }));
  }

  async function save() {
    if (!data) return;
    setSaving(true);
    setError(null);
    try {
      const body: Record<string, unknown> = {};
      for (const ty of data.types) {
        const d = draft[ty.type];
        if (!d) continue;
        const level = (l: Record<string, string>) =>
          Object.fromEntries(ty.measures.map((m) => [m.key, l[m.key]?.trim() === "" || l[m.key] == null ? null : Number(l[m.key])]));
        const entry: Record<string, unknown> = { yellow: level(d.yellow), red: level(d.red) };
        if (ty.extra?.length) {
          entry.extra = Object.fromEntries(ty.extra.map((x) => [x.key, d.extra[x.key]?.trim() ? Number(d.extra[x.key]) : null]));
        }
        body[ty.type] = entry;
      }
      if (data.schedule && win.early.trim() !== "" && win.late.trim() !== "") {
        body.schedule = { early_min: Number(win.early), late_min: Number(win.late) };
      }
      const next = await patchSeveritySettings(body);
      setData(next);
      setDraft(toDraft(next.types));
      if (next.schedule) setWin({ early: String(next.schedule.early_min), late: String(next.schedule.late_min) });
      toast.success(t("sevset.saved"));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  if (!data && !error) return null;
  const inputCls =
    "w-20 rounded-lg border border-ink-700 bg-ink-850 px-2 py-1 text-sm text-slate-100 focus:border-brand focus:outline-none";

  return (
    <section className="mt-8 space-y-3">
      <div>
        <h2 className="text-lg font-semibold text-white">{t("sevset.title")}</h2>
        <p className="mt-1 max-w-3xl text-sm text-slate-400">{t("sevset.intro")}</p>
        <div className="mt-2 flex flex-wrap gap-3 text-xs">
          <span className="inline-flex items-center gap-1.5 text-emerald-300"><span className="h-2 w-2 rounded-full bg-emerald-500" />{t("sev.green")}</span>
          <span className="inline-flex items-center gap-1.5 text-amber-300"><span className="h-2 w-2 rounded-full bg-amber-400" />{t("sev.yellow")}</span>
          <span className="inline-flex items-center gap-1.5 text-red-300"><span className="h-2 w-2 rounded-full bg-red-500" />{t("sev.red")}</span>
        </div>
      </div>
      {data && !data.policy_enabled && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-300">{t("sevset.policyOff")}</div>
      )}
      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      {data?.schedule && (
        <div className="rounded-xl border border-ink-800 px-4 py-3">
          <div className="flex items-center justify-between gap-2">
            <div className="font-medium text-white">{t("sevset.window.title")}</div>
            <button
              type="button"
              onClick={() => data.schedule && setWin({ early: String(data.schedule.default_early_min), late: String(data.schedule.default_late_min) })}
              className="text-xs text-slate-500 hover:text-white"
            >
              {t("sevset.reset")}
            </button>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-300">
            <span>{t("sevset.window.line")}</span>
            <input type="number" min={0} max={30} value={win.early} onChange={(e) => setWin((w) => ({ ...w, early: e.target.value }))} className={inputCls} />
            <span className="text-slate-400">{t("sevset.window.early")}</span>
            <input type="number" min={1} max={60} value={win.late} onChange={(e) => setWin((w) => ({ ...w, late: e.target.value }))} className={inputCls} />
            <span className="text-slate-400">{t("sevset.window.late")}</span>
          </div>
          <p className="mt-1 text-xs text-slate-500">{t("sevset.window.note")}</p>
        </div>
      )}
      {data && (
        <div className="divide-y divide-ink-800 rounded-xl border border-ink-800">
          {data.types.map((ty) => {
            const d = draft[ty.type];
            if (!d) return null;
            return (
              <div key={ty.type} className="px-4 py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="font-medium text-white">{lang === "ar" ? ty.label_ar : ty.label}</div>
                  <button type="button" onClick={() => defaults(ty)} className="text-xs text-slate-500 hover:text-white">{t("sevset.reset")}</button>
                </div>
                {ty.type === "speeding" && <p className="mt-0.5 text-xs text-slate-500">{t(ty.graded ? "sevset.speedNote2" : "sevset.speedNote")}</p>}
                {ty.type === "off_route" && ty.graded && <p className="mt-0.5 text-xs text-slate-500">{t("sevset.offRouteNote")}</p>}
                {ty.type === "running_late" && <p className="mt-0.5 text-xs text-slate-500">{t("sevset.scheduleNote")}</p>}
                {ty.type === "stop_departure" && <p className="mt-0.5 text-xs text-slate-500">{t("sevset.departNote")}</p>}
                {(["yellow", "red"] as const).map((level) => (
                  <div key={level} className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-300">
                    <span className={"inline-flex w-full items-center gap-1.5 sm:w-auto " + (level === "red" ? "text-red-300" : "text-amber-300")}>
                      <span className={"h-2 w-2 rounded-full " + (level === "red" ? "bg-red-500" : "bg-amber-400")} />
                      {t(level === "red" ? "sevset.redWhen" : "sevset.yellowWhen")}
                    </span>
                    {ty.measures.map((m, i) => (
                      <span key={m.key} className="inline-flex items-center gap-1.5">
                        {i > 0 && <span className="text-slate-500">{t("sevset.or")}</span>}
                        <input
                          type="number"
                          min={m.min}
                          max={m.max}
                          value={d[level][m.key] ?? ""}
                          placeholder="—"
                          title={t("sevset.off")}
                          onChange={(e) => set(ty.type, level, m.key, e.target.value)}
                          className={inputCls}
                        />
                        <span className="text-slate-400">{localizeDigits(lang === "ar" ? m.label_ar : m.label, lang)}</span>
                      </span>
                    ))}
                  </div>
                ))}
                {(ty.extra ?? []).length > 0 && (
                  <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {(ty.extra ?? []).map((x) => (
                      <label key={x.key} className="flex items-center gap-2 text-sm text-slate-300">
                        <input
                          type="number"
                          min={x.min}
                          max={x.max}
                          value={d.extra[x.key] ?? ""}
                          onChange={(e) => set(ty.type, "extra", x.key, e.target.value)}
                          className={inputCls}
                        />
                        <span className="text-slate-400">{localizeDigits(lang === "ar" ? x.label_ar : x.label, lang)}</span>
                      </label>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {data && (
        <div className="flex justify-end">
          <Button onClick={save} loading={saving} className="w-auto px-6">{t("sevset.save")}</Button>
        </div>
      )}
    </section>
  );
}
