"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { bi, getScoringSettings, nf, saveScoringSettings, type ScoringSettings } from "@/lib/scoring";

// Evaluation settings: three presets and three visibility switches cover what
// most organisations need; every number lives under "Advanced", each clamped
// by the server to safe bounds.

const PRESETS = ["balanced", "safety_first", "punctuality_first"] as const;
const BASIC = ["speed_limit_kmh", "start_grace_min", "min_trips"] as const;
const ADVANCED = [
  "start_zero_min",
  "early_grace_min",
  "stop_early_grace_min",
  "pass_weight",
  "auto_end_deduction",
  "running_tolerance",
  "window_weeks",
  "half_life_weeks",
  "shrink_trips",
  "min_days",
  "severe_cap_count",
  "severe_cap_days",
  "severe_cap_score",
] as const;
const VIS = ["driver_sees_score", "driver_sees_rank", "leaderboard_top3"] as const;

type Form = Record<string, unknown> & { weights: Record<string, number>; preset: string };

export default function EvaluationSettingsPage() {
  const { t, lang } = useT();
  const toast = useToast();
  const [s, setS] = useState<ScoringSettings | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [adv, setAdv] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const f = nf(lang, 2);

  useEffect(() => {
    getScoringSettings()
      .then((x) => {
        setS(x);
        setForm({ ...(x.effective as Form) });
      })
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const total = useMemo(() => Object.values(form?.weights ?? {}).reduce((a, b) => a + Number(b || 0), 0), [form]);

  function set(k: string, v: unknown) {
    setForm((x) => (x ? { ...x, [k]: v } : x));
  }

  function pickPreset(p: string) {
    if (!s) return;
    setForm((x) => (x ? { ...x, preset: p, weights: { ...s.presets[p] } } : x));
  }

  async function save() {
    if (!form || !s) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = {};
      for (const k of [...BASIC, ...ADVANCED, ...VIS, "count_missed", "severe_cap"]) body[k] = form[k];
      const preset = PRESETS.find((p) => JSON.stringify(s.presets[p]) === JSON.stringify(form.weights));
      if (preset) body.preset = preset;
      else body.weights = form.weights;
      const res = await saveScoringSettings(body);
      setForm({ ...(res.effective as Form) });
      toast.success(t("ev.savedToast"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setBusy(false);
    }
  }

  const presetNow = form && s ? PRESETS.find((p) => JSON.stringify(s.presets[p]) === JSON.stringify(form.weights)) ?? "custom" : "balanced";

  return (
    <div className="mx-auto max-w-3xl pb-16">
      <Link href="/manager/evaluation" className="text-sm text-slate-400 hover:text-white">
        {t("ev.back")}
      </Link>
      <h1 className="mt-3 text-[1.75rem] font-semibold tracking-tight text-white">{t("ev.settingsTitle")}</h1>
      <p className="mt-1 max-w-xl text-[0.95rem] text-slate-400">{t("ev.settingsSubtitle")}</p>
      {error && <div className="mt-6 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      {!form && !error && <p className="mt-8 text-sm text-slate-500">{t("common.loading")}</p>}
      {form && s && (
        <>
          <section className="mt-8">
            <h2 className="text-base font-semibold text-white">{t("ev.setEmphasis")}</h2>
            <div className="mt-3 grid gap-2 sm:grid-cols-3" role="radiogroup" aria-label={t("ev.setEmphasis")}>
              {PRESETS.map((p) => (
                <button
                  key={p}
                  type="button"
                  role="radio"
                  aria-checked={presetNow === p}
                  onClick={() => pickPreset(p)}
                  className={`rounded-lg border px-4 py-3 text-start focus:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
                    presetNow === p ? "border-brand bg-brand/10" : "border-ink-700 hover:border-slate-500"
                  }`}
                >
                  <span className="block text-[0.95rem] font-medium text-white">{t(`ev.preset.${p}`)}</span>
                  <span className="mt-1 block text-sm leading-snug text-slate-400">{t(`ev.presetHelp.${p}`)}</span>
                </button>
              ))}
            </div>
            {presetNow === "custom" && <p className="mt-2 text-sm text-slate-400">{t("ev.presetCustom")}</p>}
          </section>

          <section className="mt-8">
            <h2 className="text-base font-semibold text-white">{t("ev.setVisibility")}</h2>
            <p className="mt-1 text-sm text-slate-400">{t("ev.setVisibilityHelp")}</p>
            <div className="mt-3 space-y-2">
              {VIS.map((k) => (
                <label key={k} className="flex cursor-pointer items-start gap-3 rounded-lg px-1 py-1.5">
                  <input
                    type="checkbox"
                    checked={!!form[k]}
                    disabled={k !== "driver_sees_score" && !form.driver_sees_score}
                    onChange={(e) => set(k, e.target.checked)}
                    className="mt-1 h-4 w-4 accent-[#3AA76D]"
                  />
                  <span>
                    <span className="block text-[0.95rem] text-slate-200">{t(`ev.vis.${k}`)}</span>
                    <span className="block text-sm text-slate-500">{t(`ev.visHelp.${k}`)}</span>
                  </span>
                </label>
              ))}
            </div>
          </section>

          <section className="mt-8">
            <h2 className="text-base font-semibold text-white">{t("ev.setBasics")}</h2>
            <div className="mt-3 grid gap-4 sm:grid-cols-3">
              {BASIC.map((k) => (
                <NumField key={k} k={k} form={form} s={s} set={set} t={t} />
              ))}
            </div>
          </section>

          <section className="mt-8">
            <button
              type="button"
              onClick={() => setAdv((v) => !v)}
              aria-expanded={adv}
              className="text-[0.95rem] font-medium text-brand-sage hover:underline"
            >
              {adv ? t("ev.hideAdvanced") : t("ev.showAdvanced")}
            </button>
            {adv && (
              <div className="mt-4 space-y-8">
                <div>
                  <h3 className="text-sm font-semibold text-white">{t("ev.setWeights")}</h3>
                  <p className="mt-1 text-sm text-slate-400">{t("ev.setWeightsHelp").replace("{n}", nf(lang).format(total))}</p>
                  <div className="mt-3 space-y-2">
                    {s.criteria.map((c) => (
                      <div key={c.key} className="grid grid-cols-[1fr_8rem_3rem] items-center gap-3">
                        <label htmlFor={`w-${c.key}`} className="text-sm text-slate-300">
                          {bi(c.name, lang)}
                        </label>
                        <input
                          id={`w-${c.key}`}
                          type="range"
                          min={s.weight_bounds[0]}
                          max={s.weight_bounds[1]}
                          value={form.weights[c.key] ?? 0}
                          onChange={(e) => setForm((x) => (x ? { ...x, weights: { ...x.weights, [c.key]: Number(e.target.value) } } : x))}
                          className="accent-[#3AA76D]"
                        />
                        <span className="text-end text-sm tabular-nums text-slate-200">
                          {new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { style: "percent" }).format(total ? (form.weights[c.key] ?? 0) / total : 0)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
                <div className="grid gap-4 sm:grid-cols-3">
                  {ADVANCED.map((k) => (
                    <NumField key={k} k={k} form={form} s={s} set={set} t={t} />
                  ))}
                </div>
                <div className="space-y-2">
                  {(["count_missed", "severe_cap"] as const).map((k) => (
                    <label key={k} className="flex items-start gap-3">
                      <input type="checkbox" checked={!!form[k]} onChange={(e) => set(k, e.target.checked)} className="mt-1 h-4 w-4 accent-[#3AA76D]" />
                      <span className="text-sm text-slate-300">{t(`ev.set.${k}`)}</span>
                    </label>
                  ))}
                </div>
                <p className="text-xs text-slate-500">{t("ev.boundsNote").replace("{x}", f.format(1))}</p>
              </div>
            )}
          </section>

          <div className="mt-10 flex items-center gap-3 border-t border-ink-800 pt-5">
            <button
              onClick={save}
              disabled={busy}
              className="rounded-lg bg-brand px-5 py-2 text-sm font-medium text-white hover:bg-brand-dark disabled:opacity-50"
            >
              {t("ev.saveSettings")}
            </button>
            <span className="text-sm text-slate-500">{t("ev.saveNote")}</span>
          </div>
        </>
      )}
    </div>
  );
}

function NumField({
  k,
  form,
  s,
  set,
  t,
}: {
  k: string;
  form: Form;
  s: ScoringSettings;
  set: (k: string, v: unknown) => void;
  t: (k: string) => string;
}) {
  const [lo, hi] = s.bounds[k] ?? [0, 100];
  const step = hi - lo <= 2 ? 0.05 : hi - lo <= 20 ? 0.5 : 1;
  return (
    <label className="block text-sm text-slate-300">
      {t(`ev.set.${k}`)}
      <input
        type="number"
        min={lo}
        max={hi}
        step={step}
        value={form[k] === null || form[k] === undefined ? "" : String(form[k])}
        onChange={(e) => set(k, e.target.value === "" ? null : Number(e.target.value))}
        className="mt-1 w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm tabular-nums text-slate-100 focus:border-brand focus:outline-none"
      />
      <span className="mt-0.5 block text-xs text-slate-500">
        {lo} – {hi}
      </span>
    </label>
  );
}
