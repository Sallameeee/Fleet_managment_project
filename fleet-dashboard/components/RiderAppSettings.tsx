"use client";

// The "Parents app" (School) / "Students app" (University) settings tab:
// which buses riders see, privacy, default language, what a student may
// choose, and which automatic notifications go out. The server applies it.

import { useEffect, useState } from "react";
import { useT } from "@/lib/i18n";
import Button from "@/components/Button";
import { num } from "@/components/ui";
import { fmt } from "@/components/PhoneReadiness";
import {
  getRiderSettings,
  saveRiderSettings,
  type RiderNotifyKind,
  type RiderSettings,
  type RiderSettingsView,
  type RiderVisibility,
  type RiderLang,
  type StudentChoice,
} from "@/lib/riderSettings";

function same(a: RiderSettings, b: RiderSettings): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export default function RiderAppSettings() {
  const { t, lang } = useT();
  const [view, setView] = useState<RiderSettingsView | null>(null);
  const [form, setForm] = useState<RiderSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const adopt = (v: RiderSettingsView) => {
    setView(v);
    setForm({ ...v.settings, notify: { ...v.settings.notify } });
  };

  useEffect(() => {
    getRiderSettings().then(adopt).catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!view || !form) {
    return error
      ? <div className="note note-bad max-w-2xl">{error}</div>
      : <div className="text-muted">{t("common.loading")}</div>;
  }

  const school = view.module === "school";
  const m = school ? "school" : "uni";
  const set = (patch: Partial<RiderSettings>) => {
    setSaved(false);
    setForm({ ...form, ...patch });
  };
  const dirty = !same(form, view.settings);
  const atDefaults = same(form, view.defaults);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (!form) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      adopt(await saveRiderSettings(form));
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  const recommended = <span className="ms-2 rounded border border-accent-line px-1.5 py-px text-[12px] font-medium text-accent">{t("rs.recommended")}</span>;

  const radio = <V extends string>(name: string, value: V, current: V, onPick: (v: V) => void, label: string, help: string | null, isDefault: boolean) => (
    <label
      key={value}
      className={"flex cursor-pointer items-start gap-3 rounded-lg border px-3.5 py-3 text-sm transition-colors " +
        (current === value ? "border-accent-line bg-accent-soft" : "border-line hover:border-faint")}
    >
      <input type="radio" name={name} checked={current === value} onChange={() => onPick(value)} className="mt-0.5 h-4 w-4 shrink-0 " />
      <span>
        <span className="font-medium text-fg">{label}</span>
        {isDefault && recommended}
        {help && <span className="mt-0.5 block text-xs leading-relaxed text-muted">{help}</span>}
      </span>
    </label>
  );

  const toggle = (checked: boolean, onChange: (v: boolean) => void, label: string, help: string) => (
    <label className="flex cursor-pointer items-start gap-3 text-sm text-fg">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 h-4 w-4 shrink-0 " />
      <span>
        <span className="font-medium">{label}</span>
        <span className="mt-0.5 block text-xs leading-relaxed text-muted">{help}</span>
      </span>
    </label>
  );

  const section = (title: string, help: string | null, children: React.ReactNode) => (
    <section className="space-y-3 border-t border-line pt-5 first:border-t-0 first:pt-0">
      <div>
        <h3 className="t-sec">{title}</h3>
        {help && <p className="mt-1 text-sm leading-relaxed text-muted">{help}</p>}
      </div>
      {children}
    </section>
  );

  const note = (text: string) => <p className="rounded-lg bg-canvas px-3 py-2 text-xs leading-relaxed text-muted">{text}</p>;

  const visHelp: Record<RiderVisibility, string> = {
    own: t("rs.vis.ownHelp"),
    nearby: fmt(t("rs.vis.nearbyHelp"), { km: view.options.nearby_km }),
    all: t(`rs.vis.allHelp.${m}`),
  };
  const visLabel: Record<RiderVisibility, string> = {
    own: t(`rs.vis.own.${m}`),
    nearby: t(`rs.vis.nearby.${m}`),
    all: t("rs.vis.all"),
  };

  const when = view.updated_at ? new Date(view.updated_at).toLocaleString(lang === "ar" ? "ar-EG" : "en-GB", { dateStyle: "medium", timeStyle: "short" }) : null;

  return (
    <form onSubmit={handleSave} className="border-t border-line pt-4 max-w-2xl space-y-5">
      <div>
        <h2 className="t-sec">{t(`settings.tabRiders.${m}`)}</h2>
        <p className="mt-1 text-sm text-muted">{t(`rs.intro.${m}`)}</p>
      </div>
      {!view.ready && <div className="note note-warn">{t("rs.notReady")}</div>}

      <div className="space-y-5">
        {section(t("rs.vis.title"), t(`rs.vis.help.${m}`), (
          <>
            <div className="space-y-2">
              {view.options.visibility.map((v) =>
                radio<RiderVisibility>("rs-vis", v, form.visibility, (x) => set({ visibility: x }), visLabel[v], visHelp[v], view.defaults.visibility === v))}
            </div>
            {note(t("rs.vis.always"))}
          </>
        ))}

        {section(t("rs.priv.title"), null, (
          <>
            <div className="space-y-3">
              {toggle(form.show_other_stops, (v) => set({ show_other_stops: v }), t("rs.priv.stops"), t(`rs.priv.stopsHelp.${m}`))}
              {school && toggle(form.show_supervisor_phone, (v) => set({ show_supervisor_phone: v }), t("rs.priv.supPhone"), t("rs.priv.supPhoneHelp"))}
              {toggle(form.show_driver_name, (v) => set({ show_driver_name: v }), t("rs.priv.drvName"), t("rs.priv.drvNameHelp"))}
              {toggle(form.show_driver_phone, (v) => set({ show_driver_phone: v }), t("rs.priv.drvPhone"), t("rs.priv.drvPhoneHelp"))}
            </div>
            {note(t("rs.priv.never"))}
          </>
        ))}

        {section(t("rs.lang.title"), t("rs.lang.help"), (
          <div className="grid gap-2 sm:grid-cols-3">
            {view.options.default_lang.map((v) =>
              radio<RiderLang>("rs-lang", v, form.default_lang, (x) => set({ default_lang: x }), t(`rs.lang.${v}`), null, false))}
          </div>
        ))}

        {!school && view.options.student_choice.length > 0 && section(t("rs.choice.title"), t("rs.choice.help"), (
          <div className="space-y-2">
            {view.options.student_choice.map((v) =>
              radio<StudentChoice>("rs-choice", v, form.student_choice, (x) => set({ student_choice: x }), t(`rs.choice.${v}`), null, view.defaults.student_choice === v))}
          </div>
        ))}

        {form.absences !== undefined && section(t("rs.abs.title"), t(`rs.abs.help.${m}`), (
          <>
            {view.part2_ready === false && <div className="note note-warn">{t("ab.notReady")}</div>}
            <div className="space-y-3">
              {toggle(!!form.absences, (v) => set({ absences: v }), t("rs.abs.on"), t(`rs.abs.onHelp.${m}`))}
              {form.absences && toggle(!!form.absence_late, (v) => set({ absence_late: v }), t("rs.abs.late"), t("rs.abs.lateHelp"))}
            </div>
            {form.absences && (view.options.absence_days_ahead ?? []).length > 0 && (
              <div>
                <div className="mb-2 text-sm font-medium text-fg">{t("rs.abs.ahead")}</div>
                <div className="grid gap-2 sm:grid-cols-4">
                  {(view.options.absence_days_ahead ?? []).map((n) =>
                    radio<string>("rs-ahead", String(n), String(form.absence_days_ahead ?? 30), (x) => set({ absence_days_ahead: Number(x) }), t(`rs.abs.days.${n}`), null, view.defaults.absence_days_ahead === n))}
                </div>
              </div>
            )}
          </>
        ))}

        {school && form.sharing !== undefined && section(t("rs.share.title"), t("rs.share.help"), (
          <>
            <div className="space-y-3">
              {toggle(!!form.sharing, (v) => set({ sharing: v }), t("rs.share.on"), t("rs.share.onHelp"))}
            </div>
            {form.sharing && (view.options.sharing_max ?? []).length > 0 && (
              <div>
                <div className="mb-2 text-sm font-medium text-fg">{t("rs.share.max")}</div>
                <div className="grid grid-cols-5 gap-2">
                  {(view.options.sharing_max ?? []).map((n) =>
                    radio<string>("rs-share-max", String(n), String(form.sharing_max ?? 3), (x) => set({ sharing_max: Number(x) }), num(n, lang), null, view.defaults.sharing_max === n))}
                </div>
              </div>
            )}
          </>
        ))}

        {section(t("rs.ntf.title"), t(`rs.ntf.help.${m}`), (
          <>
            <div className="space-y-3">
              {view.options.notify.map((k: RiderNotifyKind) => (
                <div key={k}>
                  {toggle(form.notify[k], (v) => set({ notify: { ...form.notify, [k]: v } }), t(`rs.ntf.${k}`), t(`rs.ntf.${k}Help`))}
                </div>
              ))}
            </div>
            {note(t("rs.ntf.push"))}
          </>
        ))}
      </div>

      {error && <div className="note note-bad">{error}</div>}
      {saved && <div className="rounded-lg border border-accent-line bg-accent-soft px-3 py-2 text-sm text-accent">{t("settings.saved")}</div>}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-4">
        <Button type="submit" loading={saving} disabled={!dirty || !view.ready} className="!w-auto px-6">{t("common.save")}</Button>
        <button
          type="button"
          disabled={atDefaults}
          onClick={() => set({ ...view.defaults, notify: { ...view.defaults.notify } })}
          className="text-sm text-muted underline-offset-4 hover:text-fg hover:underline disabled:cursor-default disabled:opacity-40 disabled:hover:no-underline"
        >
          {t("rs.reset")}
        </button>
        {when && view.updated_by_name && (
          <span className="ms-auto text-xs text-muted">{fmt(t("rs.updated"), { when, who: view.updated_by_name })}</span>
        )}
      </div>
    </form>
  );
}
