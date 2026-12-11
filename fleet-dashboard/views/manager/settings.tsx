"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  getTrackingHours,
  setTrackingHours,
  getSchoolSettings,
  updateSchoolCutoff,
  listUsers,
  createUser,
  updateUser,
  MANAGER_PERMISSIONS,
  type TrackingHours,
  type ManagerUser,
  type StaffRole,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import LogoUploader from "@/components/LogoUploader";
import { managerMe, removeMyLogo, uploadMyLogo, type ManagerProfile } from "@/lib/manager";
import { useIsSchool } from "@/lib/module";
import { getAutoTrip, saveAutoTrip, type AutoTripView } from "@/lib/manager";
import { fmt } from "@/components/PhoneReadiness";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import AccountAccess from "@/components/AccountAccess";
import CentersManager from "@/components/CentersManager";
import RiderAppSettings from "@/components/RiderAppSettings";
import { RIDER_SETTINGS_ON } from "@/lib/riderSettings";
import { Ic, PageHeader, Segmented, SettingRow, Tabs } from "@/components/ui";
import { setDesign, useDesign } from "@/lib/design";

function toInput(s: string | null): string {
  return s ? s.slice(0, 5) : "";
}

const ROLE_DEFAULTS: Record<StaffRole, string[]> = {
  manager: [...MANAGER_PERMISSIONS],
  dispatcher: ["manage_routes", "manage_trips", "view_tracking", "view_reports"],
  viewer: ["view_tracking", "view_reports"],
};

function permsFor(role: StaffRole): Record<string, boolean> {
  return Object.fromEntries(MANAGER_PERMISSIONS.map((p) => [p, ROLE_DEFAULTS[role].includes(p)]));
}

type SettingsTab = "tracking" | "users" | "centers" | "school" | "riders" | "appearance";

export default function ManagerSettingsPage() {
  const { t, tx } = useT();
  const isSchool = useIsSchool();
  const [tab, setTab] = useState<SettingsTab>("tracking");

  // School orgs get an extra "School" tab; University never sees it.
  // "Parents app" (School) / "Students app" (University): same tab key, each module's own wording and defaults.
  const base: SettingsTab[] = isSchool ? ["tracking", "users", "centers", "school"] : ["tracking", "users", "centers"];
  const tabs: SettingsTab[] = RIDER_SETTINGS_ON ? [...base, "riders"] : base;
  const tabLabel = (key: SettingsTab) =>
    key === "tracking" ? t("settings.tabTracking")
      : key === "users" ? t("settings.tabUsers")
      : key === "centers" ? t("settings.tabCenters")
      : key === "riders" ? t(isSchool ? "settings.tabRiders.school" : "settings.tabRiders.uni")
      : t("settings.tabSchool");

  return (
    <div>
      <PageHeader title={t("nav.settings")} meta={t("settings.subtitle")} />
      <Tabs
        className="-mt-2 mb-6"
        value={tab}
        onChange={setTab}
        tabs={[...tabs, "appearance" as SettingsTab].map((key) => ({ value: key, label: key === "appearance" ? tx("Appearance", "المظهر") : tabLabel(key) }))}
      />

      {tab === "tracking" ? <div className="space-y-8"><TrackingTab /><AutoTripSection /></div> : tab === "users" ? <UsersTab /> : tab === "school" ? <SchoolTab /> : tab === "riders" ? <RiderAppSettings /> : tab === "appearance" ? <AppearanceTab /> : <CentersManager />}
    </div>
  );
}

/** The organisation's logo and, for this browser, the dashboard's look. */
function AppearanceTab() {
  const { tx } = useT();
  const design = useDesign();
  return (
    <div className="max-w-3xl space-y-8">
      <BrandingSection />
      <section className="border-t border-line pt-4">
        <SettingRow
          title={tx("Dashboard look", "شكل لوحة التحكم")}
          hint={tx(
            "The new design is the default. The classic look is the previous design, kept whole. This choice is for this browser only.",
            "التصميم الجديد هو الافتراضي. الشكل الكلاسيكي هو التصميم السابق كما كان. هذا الاختيار لهذا المتصفح فقط.",
          )}
        >
          <Segmented
            label={tx("Dashboard look", "شكل لوحة التحكم")}
            value={design}
            onChange={(d) => d !== design && setDesign(d)}
            options={[
              { value: "new", label: tx("New", "الجديد") },
              { value: "classic", label: tx("Classic", "الكلاسيكي") },
            ]}
          />
        </SettingRow>
      </section>
    </div>
  );
}

function SchoolTab() {
  const { t } = useT();
  const [cutoff, setCutoff] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    getSchoolSettings()
      .then((s) => setCutoff((s.change_cutoff_time || "").slice(0, 5)))
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const s = await updateSchoolCutoff(cutoff);
      setCutoff((s.change_cutoff_time || "").slice(0, 5));
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="text-muted">{t("common.loading")}</div>;

  return (
    <form onSubmit={handleSave} className="border-t border-line pt-4 max-w-xl space-y-4">
      <div>
        <h2 className="t-sec">{t("settings.cutoffTitle")}</h2>
        <p className="mt-1 text-sm text-muted">{t("settings.cutoffHelp")}</p>
      </div>
      <label className="block max-w-[200px]">
        <span className="mb-1.5 block text-sm font-medium text-body">{t("settings.cutoffLabel")}</span>
        <input
          type="time"
          value={cutoff}
          onChange={(e) => setCutoff(e.target.value)}
          required
          className="field"
        />
      </label>
      {error && <div className="note note-bad">{error}</div>}
      {saved && <div className="rounded-lg border border-accent-line bg-accent-soft px-3 py-2 text-sm text-accent">{t("settings.saved")}</div>}
      <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
    </form>
  );
}

function TrackingTab() {
  const { t } = useT();
  const [current, setCurrent] = useState<TrackingHours | null>(null);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [alwaysOn, setAlwaysOn] = useState(true);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    getTrackingHours()
      .then((h) => {
        setCurrent(h);
        setStart(toInput(h.tracking_start_time));
        setEnd(toInput(h.tracking_end_time));
        setAlwaysOn(h.mode === "always_on");
      })
      .catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      // Only send the long-stop threshold when it can actually be stored.
      const h = alwaysOn ? await setTrackingHours(null, null) : await setTrackingHours(start, end);
      setCurrent(h);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="text-muted">{t("common.loading")}</div>;

  return (
    <form onSubmit={handleSave} className="border-t border-line pt-4 max-w-xl space-y-4">
      <div>
        <h2 className="t-sec">{t("settings.trackingHours")}</h2>
        <p className="mt-1 text-sm text-muted">
          {t("settings.current")}:{" "}
          <span className="text-accent">
            {current?.mode === "always_on" ? t("settings.alwaysOnLabel") : `${current?.tracking_start_time?.slice(0, 5)}–${current?.tracking_end_time?.slice(0, 5)}`}
          </span>
          .
        </p>
      </div>

      <label className="flex items-center gap-2 text-sm text-body">
        <input type="checkbox" checked={alwaysOn} onChange={(e) => setAlwaysOn(e.target.checked)} className="h-4 w-4 " />
        {t("settings.alwaysOnLabel")}
      </label>

      {!alwaysOn && (
        <div className="grid grid-cols-2 gap-3">
          <label className="block">
            <span className="mb-1.5 block text-sm font-medium text-body">{t("settings.start")}</span>
            <input type="time" value={start} onChange={(e) => setStart(e.target.value)} required className="field" />
          </label>
          <label className="block">
            <span className="mb-1.5 block text-sm font-medium text-body">{t("settings.end")}</span>
            <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} required className="field" />
          </label>
        </div>
      )}

      <p className="text-xs text-muted">{alwaysOn ? t("settings.alwaysOnHelp") : t("settings.windowHelp")}</p>

      <p className="border-t border-line pt-4 text-xs text-muted">
        {t("settings.longStopMoved")}{" "}
        <Link href="/manager/logs/settings" className="text-accent hover:underline">{t("nav.editLogs")} →</Link>
      </p>
      {error && <div className="note note-bad">{error}</div>}
      {saved && <div className="rounded-lg border border-accent-line bg-accent-soft px-3 py-2 text-sm text-accent">{t("settings.saved")}</div>}
      <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
    </form>
  );
}

function roleLabel(t: (k: string) => string, role: string): string {
  return role === "manager" ? t("users.roleManager") : role === "dispatcher" ? t("users.roleDispatcher") : t("users.roleViewer");
}

function UsersTab() {
  const { t } = useT();
  const toast = useToast();
  const [users, setUsers] = useState<ManagerUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // create
  const [createOpen, setCreateOpen] = useState(false);
  const [cForm, setCForm] = useState({ name: "", username: "", password: "", role: "dispatcher" as StaffRole });
  const [cPerms, setCPerms] = useState<Record<string, boolean>>(permsFor("dispatcher"));
  const [creating, setCreating] = useState(false);
  const [cError, setCError] = useState<string | null>(null);

  // edit
  const [editUser, setEditUser] = useState<ManagerUser | null>(null);
  const [eName, setEName] = useState("");
  const [eRole, setERole] = useState<StaffRole>("dispatcher");
  const [ePerms, setEPerms] = useState<Record<string, boolean>>({});
  const [eActive, setEActive] = useState(true);
  const [saving, setSaving] = useState(false);
  const [eError, setEError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setUsers(await listUsers());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  function openCreate() {
    setCForm({ name: "", username: "", password: "", role: "dispatcher" });
    setCPerms(permsFor("dispatcher"));
    setCError(null);
    setCreateOpen(true);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setCError(null);
    try {
      await createUser({ name: cForm.name.trim(), username: cForm.username.trim(), password: cForm.password, role: cForm.role, permissions: cPerms });
      setCreateOpen(false);
      toast.success(t("toast.created"));
      await reload();
    } catch (err) {
      setCError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  function openEdit(u: ManagerUser) {
    setEditUser(u);
    setEName(u.name);
    setERole(u.role);
    setEPerms(Object.fromEntries(MANAGER_PERMISSIONS.map((p) => [p, u.permissions?.[p] === true])));
    setEActive(u.is_active);
    setEError(null);
  }

  async function handleEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editUser) return;
    setSaving(true);
    setEError(null);
    try {
      await updateUser(editUser.id, { name: eName.trim(), role: eRole, is_active: eActive, permissions: ePerms });
      setEditUser(null);
      toast.success(t("toast.saved"));
      await reload();
    } catch (err) {
      setEError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-muted">{t("settings.usersSubtitle")}</p>
        <button onClick={openCreate} className="btn btn-primary"><Ic n="plus" size={15} />{t("users.newUser2")}</button>
      </div>

      {error && <div className="note note-bad mb-3">{error}</div>}

      <div className="tbl-wrap">
        <table className="tbl min-w-[640px]">
          <thead>
            <tr>
              <th>{t("common.name")}</th>
              <th>{t("common.username")}</th>
              <th>{t("common.role")}</th>
              <th>{t("users.permissions")}</th>
              <th>{t("common.active")}</th>
              <th className="text-end">{t("common.actions")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {loading && <tr><td colSpan={6} className="text-center text-muted">{t("common.loading")}</td></tr>}
            {!loading && users.length === 0 && <tr><td colSpan={6} className="text-center text-muted">{t("users.none")}</td></tr>}
            {users.map((u) => {
              const active = Object.entries(u.permissions || {}).filter(([, v]) => v).map(([k]) => k);
              return (
                <tr key={u.id} className="hover:bg-hover">
                  <td className="text-fg">{u.name}</td>
                  <td className="text-body">{u.username}</td>
                  <td className="text-body">{roleLabel(t, u.role)}</td>
                  <td className="text-muted">{active.length}</td>
                  <td>
                    <span className={"rounded-full px-2.5 py-0.5 text-xs " + (u.is_active ? "bg-accent-soft text-accent" : "bg-hover text-muted")}>
                      {u.is_active ? t("common.active") : t("common.inactive")}
                    </span>
                  </td>
                  <td className="text-end">
                    <button onClick={() => openEdit(u)} title={t("users.editUser")} aria-label={t("users.editUser")} className="rounded-md border border-line-strong p-1.5 text-body hover:border-accent-solid hover:text-fg">
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" /><path d="M18.5 2.5a2.12 2.12 0 0 1 3 3L12 15l-4 1 1-4Z" /></svg>
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Create */}
      <Modal open={createOpen} onClose={() => setCreateOpen(false)} title={t("users.newUser2")}>
        <form onSubmit={handleCreate} className="space-y-3">
          <Input label={`${t("common.name")} *`} value={cForm.name} onChange={(e) => setCForm((f) => ({ ...f, name: e.target.value }))} required />
          <div className="grid grid-cols-2 gap-3">
            <Input label={`${t("common.username")} *`} value={cForm.username} onChange={(e) => setCForm((f) => ({ ...f, username: e.target.value }))} required />
            <Input label={`${t("common.password")} *`} type="password" value={cForm.password} onChange={(e) => setCForm((f) => ({ ...f, password: e.target.value }))} required />
          </div>
          <label className="block">
            <span className="mb-1.5 block text-sm font-medium text-body">{t("common.role")}</span>
            <select value={cForm.role} onChange={(e) => { const r = e.target.value as StaffRole; setCForm((f) => ({ ...f, role: r })); setCPerms(permsFor(r)); }} className="field">
              <option value="manager">{t("users.roleManager")}</option>
              <option value="dispatcher">{t("users.roleDispatcher")}</option>
              <option value="viewer">{t("users.roleViewer")}</option>
            </select>
          </label>
          <div>
            <span className="mb-1.5 block text-sm font-medium text-body">{t("users.permissions")}</span>
            <PermChecks value={cPerms} onChange={setCPerms} />
          </div>
          {cError && <div className="note note-bad">{cError}</div>}
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={() => setCreateOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
            <Button type="submit" loading={creating} className="w-auto px-6">{t("common.create")}</Button>
          </div>
        </form>
      </Modal>

      {/* Edit */}
      <Modal open={editUser !== null} onClose={() => setEditUser(null)} title={t("users.editUser")}>
        {editUser && (
          <div className="space-y-4">
          <AccountAccess accountId={editUser.id} name={editUser.name} />
          <form onSubmit={handleEdit} className="space-y-3">
            <Input label={t("common.name")} value={eName} onChange={(e) => setEName(e.target.value)} required />
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-body">{t("common.role")}</span>
              <select value={eRole} onChange={(e) => setERole(e.target.value as StaffRole)} className="field">
                <option value="manager">{t("users.roleManager")}</option>
                <option value="dispatcher">{t("users.roleDispatcher")}</option>
                <option value="viewer">{t("users.roleViewer")}</option>
              </select>
            </label>
            <div>
              <span className="mb-1.5 block text-sm font-medium text-body">{t("users.permissions")}</span>
              <PermChecks value={ePerms} onChange={setEPerms} />
            </div>
            <label className="flex items-center gap-2 text-sm text-body">
              <input type="checkbox" checked={eActive} onChange={(e) => setEActive(e.target.checked)} className="h-4 w-4 " />
              {t("common.active")}
            </label>
            {eError && <div className="note note-bad">{eError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setEditUser(null)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
            </div>
          </form>
          </div>
        )}
      </Modal>
    </section>
  );
}

function PermChecks({ value, onChange }: { value: Record<string, boolean>; onChange: (next: Record<string, boolean>) => void }) {
  return (
    <div className="grid grid-cols-2 gap-2">
      {MANAGER_PERMISSIONS.map((p) => (
        <label key={p} className="flex items-center gap-2 text-sm text-body">
          <input type="checkbox" checked={!!value[p]} onChange={(e) => onChange({ ...value, [p]: e.target.checked })} className="h-4 w-4 " />
          {p}
        </label>
      ))}
    </div>
  );
}


/** Organization logo (branding): shown in the apps, sidebar, public page and PDFs. */
function BrandingSection() {
  const { t } = useT();
  const [me, setMe] = useState<ManagerProfile | null>(null);
  useEffect(() => {
    managerMe().then(setMe).catch(() => setMe(null));
  }, []);
  if (!me) return null;
  return (
    <section className="border-t border-line pt-4 space-y-3">
      <div>
        <h2 className="t-sec">{t("brand.title")}</h2>
        <p className="mt-1 text-sm text-muted">{t("brand.subtitle")}</p>
      </div>
      <LogoUploader
        currentUrl={me.org_logo_url ?? null}
        orgName={me.org_name ?? null}
        upload={uploadMyLogo}
        remove={removeMyLogo}
        onChanged={(url) => window.dispatchEvent(new CustomEvent("routemind:branding", { detail: url }))}
      />
    </section>
  );
}


/** Automatic trips: reminders, automatic start (off by default), automatic end. */
function AutoTripSection() {
  const { t } = useT();
  const [view, setView] = useState<AutoTripView | null>(null);
  const [form, setForm] = useState({ reminders: true, repeat: 5, autoStart: false, autoEnd: true, endWait: 5 });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const adopt = (v: AutoTripView) => {
    setView(v);
    const st = v.settings;
    setForm({ reminders: st.reminders, repeat: st.reminder_repeat_min, autoStart: st.auto_start, autoEnd: st.auto_end, endWait: st.end_wait_min });
  };

  useEffect(() => {
    getAutoTrip().then(adopt).catch((e) => setError(e instanceof Error ? e.message : t("common.loadFailed")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      adopt(await saveAutoTrip({
        reminders: form.reminders,
        reminder_repeat_min: Number(form.repeat),
        auto_start: form.autoStart,
        auto_end: form.autoEnd,
        // One number for the manager: the same wait applies at the last stop and when parked after the route.
        end_wait_min: Number(form.endWait),
        end_parked_min: Number(form.endWait),
      }));
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  if (!view) return error ? <div className="note note-bad max-w-xl">{error}</div> : null;
  const b = view.bounds;
  const toggle = (checked: boolean, onChange: (v: boolean) => void, label: string, help?: string) => (
    <label className="flex items-start gap-3 text-sm text-fg">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 h-4 w-4 shrink-0 " />
      <span>
        <span className="font-medium">{label}</span>
        {help && <span className="mt-0.5 block text-xs leading-relaxed text-muted">{help}</span>}
      </span>
    </label>
  );
  const number = (value: number, onChange: (v: number) => void, label: string, key: string, disabled: boolean) => (
    <label className={"ms-7 block max-w-[16rem] " + (disabled ? "opacity-50" : "")}>
      <span className="mb-1.5 block text-xs font-medium text-muted">{label}</span>
      <input
        type="number"
        min={b[key]?.min}
        max={b[key]?.max}
        step={1}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
        className="field w-28"
      />
    </label>
  );

  return (
    <form onSubmit={handleSave} className="border-t border-line pt-4 max-w-xl space-y-5">
      <div>
        <h2 className="t-sec">{t("autotrip.title")}</h2>
        <p className="mt-1 text-sm text-muted">{t("autotrip.subtitle")}</p>
      </div>
      <div className="space-y-3">
        {toggle(form.reminders, (v) => setForm({ ...form, reminders: v }), t("autotrip.reminders"), t("autotrip.remindersHelp"))}
        {number(form.repeat, (v) => setForm({ ...form, repeat: v }), t("autotrip.repeat"), "reminder_repeat_min", !form.reminders)}
      </div>
      <div className="space-y-3 border-t border-line pt-4">
        {toggle(form.autoStart, (v) => setForm({ ...form, autoStart: v }), t("autotrip.autoStart"),
          fmt(t("autotrip.autoStartHelp"), { b: view.settings.watch_before_min, a: view.settings.watch_after_min }))}
      </div>
      <div className="space-y-3 border-t border-line pt-4">
        {toggle(form.autoEnd, (v) => setForm({ ...form, autoEnd: v }), t("autotrip.autoEnd"), t("autotrip.autoEndHelp"))}
        {number(form.endWait, (v) => setForm({ ...form, endWait: v }), t("autotrip.endWait"), "end_wait_min", !form.autoEnd)}
      </div>
      {error && <div className="note note-bad">{error}</div>}
      {saved && <div className="rounded-lg border border-accent-line bg-accent-soft px-3 py-2 text-sm text-accent">{t("settings.saved")}</div>}
      <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
    </form>
  );
}
