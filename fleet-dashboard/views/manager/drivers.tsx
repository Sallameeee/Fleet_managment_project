"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listDrivers,
  createDriver,
  updateDriver,
  deleteDriver,
  bulkCreateDrivers,
  getManagerSlug,
  type ManagerDriver,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import BulkImport from "@/components/BulkImport";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import StatusBadge from "@/components/StatusBadge";
import { EditIcon, TrashIcon } from "@/components/RowIcons";
import { ReadinessCell, ReadinessModal, fmt } from "@/components/PhoneReadiness";
import AccountAccess from "@/components/AccountAccess";
import { TripsOfLink } from "@/components/trips/ui";
import { TRIPS_ON } from "@/lib/managerNav";
import { Avatar, Bus, Dot, Empty, Ic, PageHeader, SkRows, plural } from "@/components/ui";
import { ask } from "@/lib/confirm";

// Supervisors log into the app, so bulk rows include login credentials.
const SUPERVISOR_COLUMNS = [
  { key: "name", header: "name" },
  { key: "username", header: "username", aliases: ["login", "user"] },
  { key: "password", header: "password", aliases: ["pass"] },
  { key: "phone", header: "phone" },
  // Supervisors don't drive — they carry a national ID, not a licence.
  { key: "national_id", header: "national_id", aliases: ["nationalid", "national id", "nid"] },
];
const SUPERVISOR_SAMPLE = [
  { name: "Sara Adel", username: "sara.adel", password: "changeme1", phone: "0102-555-1212", national_id: "29801011234567" },
  { name: "Khaled Nabil", username: "khaled.nabil", password: "changeme2", phone: "0106-777-3434", national_id: "29905026543210" },
];

const EMPTY = { name: "", username: "", password: "", phone: "", email: "", license_number: "", license_start_date: "", license_expiry_date: "", national_id: "" };

export default function ManagerDriversPage() {
  const { t, tx, lang } = useT();
  const isSchool = useIsSchool();
  // School orgs relabel the "Driver" wording to "Supervisor"; University keeps "Driver".
  const dt = (driverKey: string, supervisorKey: string) => t(isSchool ? supervisorKey : driverKey);
  const toast = useToast();
  const [drivers, setDrivers] = useState<ManagerDriver[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ ...EMPTY });
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createdLogin, setCreatedLogin] = useState<string | null>(null);

  const [editDriver, setEditDriver] = useState<ManagerDriver | null>(null);
  const [eForm, setEForm] = useState({ name: "", phone: "", is_active: true, license_number: "", license_start_date: "", license_expiry_date: "", national_id: "" });
  const [saving, setSaving] = useState(false);
  const [eError, setEError] = useState<string | null>(null);
  // Phone readiness (latest check from the driver app).
  const [readyFor, setReadyFor] = useState<ManagerDriver | null>(null);
  const attention = drivers.filter((d) => d.is_active && d.readiness?.state === "not_ready").length;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDrivers(await listDrivers());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function openModal() {
    setForm({ ...EMPTY });
    setCreateError(null);
    setCreatedLogin(null);
    setOpen(true);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setCreateError(null);
    try {
      const res = await createDriver({
        name: form.name.trim(),
        username: form.username.trim(),
        password: form.password,
        phone: form.phone.trim() || undefined,
        email: form.email.trim() || undefined,
        // A school SUPERVISOR carries a national ID; a university DRIVER a licence.
        national_id: isSchool ? form.national_id.trim() || undefined : undefined,
        license_number: isSchool ? undefined : form.license_number.trim() || undefined,
        license_start_date: isSchool ? undefined : form.license_start_date || undefined,
        license_expiry_date: isSchool ? undefined : form.license_expiry_date || undefined,
      });
      const slug = getManagerSlug();
      setCreatedLogin(slug ? `${res.username}@${slug}` : res.username);
      toast.success(t("toast.created"));
      await load();
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  function openEdit(d: ManagerDriver) {
    setEditDriver(d);
    setEForm({
      name: d.name,
      phone: d.phone ?? "",
      is_active: d.is_active,
      national_id: d.national_id ?? "",
      license_number: d.license_number ?? "",
      license_start_date: (d.license_start_date ?? "").slice(0, 10),
      license_expiry_date: (d.license_expiry_date ?? "").slice(0, 10),
    });
    setEError(null);
  }

  async function handleEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editDriver) return;
    setSaving(true);
    setEError(null);
    try {
      await updateDriver(editDriver.id, {
        name: eForm.name.trim(),
        phone: eForm.phone.trim() || null,
        is_active: eForm.is_active,
        national_id: isSchool ? eForm.national_id.trim() || null : undefined,
        license_number: isSchool ? undefined : eForm.license_number.trim() || null,
        license_start_date: isSchool ? undefined : eForm.license_start_date || null,
        license_expiry_date: isSchool ? undefined : eForm.license_expiry_date || null,
      });
      setEditDriver(null);
      toast.success(t("toast.saved"));
      await load();
    } catch (err) {
      setEError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(d: ManagerDriver) {
    if (!(await ask(dt("drivers.deleteConfirm", "drivers.deleteConfirmSupervisor")))) return;
    try {
      await deleteDriver(d.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("common.failed"));
    }
  }

  return (
    <div>
      <PageHeader
        title={isSchool ? t("nav.supervisors") : t("nav.drivers")}
        meta={<>{loading ? t("common.loading") : isSchool ? plural(drivers.length, lang, ["supervisor", "supervisors"], ["مشرف واحد", "مشرفان", "مشرفين", "مشرفًا"]) : plural(drivers.length, lang, ["driver", "drivers"], ["سائق واحد", "سائقان", "سائقين", "سائقًا"])}
            {!loading && attention > 0 && (
              <span className="chip chip-bad ms-2.5">
                {fmt(t("ready.attention"), { n: attention })}
              </span>
            )}</>}
        actions={<>{/* Bulk import is school-only (supervisors). University drivers unchanged. */}
          {isSchool && (
            <BulkImport templateName="supervisors_template.csv" columns={SUPERVISOR_COLUMNS} sample={SUPERVISOR_SAMPLE} onImport={bulkCreateDrivers} onDone={load} />
          )}
          <button
            onClick={openModal}
            className="btn btn-primary"
          >
            <Ic n="plus" size={15} />{dt("drivers.newDriver", "drivers.newSupervisor")}
          </button></>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      {!loading && drivers.length === 0 && !error ? (
        <Empty
          title={isSchool ? tx("No supervisors yet", "لا يوجد مشرفون بعد") : tx("No drivers yet", "لا يوجد سائقون بعد")}
          action={<button onClick={openModal} className="btn btn-primary"><Ic n="plus" size={15} />{dt("drivers.newDriver", "drivers.newSupervisor")}</button>}
        >
          {isSchool ? tx("Add a supervisor, then give them a bus on the schedule.", "أضف مشرفًا، ثم اربطه بحافلة في الجدول.") : tx("Add a driver, then give them a bus on the schedule.", "أضف سائقًا، ثم اربطه بحافلة في الجدول.")}
        </Empty>
      ) : (
      <div className="tbl-wrap">
        <table className="tbl min-w-[760px]">
          <thead>
            <tr>
              <th>{isSchool ? t("common.supervisor") : t("common.driver")}</th>
              <th>{tx("Now", "الآن")}</th>
              <th>{t("ready.col")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {loading && drivers.length === 0 && <SkRows rows={6} cols={[200, 160, 120, 80]} />}
            {drivers.map((d) => {
              const attentionRow = d.is_active && d.readiness?.state === "not_ready";
              return (
                <tr key={d.id} className={attentionRow ? "row-bad" : undefined}>
                  <td>
                    <span className="flex items-center gap-3">
                      <Avatar name={d.name} />
                      <span className="min-w-0">
                        <span className="main block truncate"><bdi>{d.name}</bdi></span>
                        <span className="sub tnum" dir="ltr">{[d.username, isSchool ? d.national_id : null].filter(Boolean).join(" · ")}</span>
                      </span>
                    </span>
                  </td>
                  <td>
                    {!d.is_active ? (
                      <StatusBadge status="inactive" />
                    ) : d.online ? (
                      <span className="flex items-center gap-2 text-fg">
                        <Dot tone="good" live />
                        {t("common.online")}
                        {d.current_vehicle && <Bus n={d.current_vehicle} />}
                      </span>
                    ) : (
                      <span className="flex items-center gap-2 text-muted">
                        <Dot hollow />
                        {tx("Offline", "غير متصل")}
                        {d.current_vehicle && <Bus n={d.current_vehicle} />}
                      </span>
                    )}
                  </td>
                  <td>
                    <ReadinessCell summary={d.readiness} onOpen={() => setReadyFor(d)} />
                  </td>
                  <td>
                    <div className="flex items-center justify-end gap-0.5">
                      {TRIPS_ON && <TripsOfLink by="driver" id={d.id} label={t("nav.trips")} />}
                      <button onClick={() => openEdit(d)} title={dt("drivers.editDriver", "drivers.editSupervisor")} aria-label={dt("drivers.editDriver", "drivers.editSupervisor")} className="btn btn-quiet btn-icon btn-sm"><EditIcon /></button>
                      <button onClick={() => handleDelete(d)} title={t("common.delete")} aria-label={t("common.delete")} className="btn btn-quiet btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"><TrashIcon /></button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      )}

      <Modal open={open} onClose={() => setOpen(false)} title={dt("drivers.newDriver", "drivers.newSupervisor")}>
        {createdLogin ? (
          <div className="space-y-4">
            <div className="rounded-lg border border-accent-line bg-accent-soft px-4 py-3 text-sm text-accent">
              {dt("drivers.appLogin", "drivers.appLoginSupervisor")}
              <div className="mt-2 select-all tnum text-base text-fg">{createdLogin}</div>
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={openModal} className="btn btn-line">{t("drivers.addAnother")}</button>
              <Button type="button" onClick={() => setOpen(false)} className="w-auto px-4">{t("common.done")}</Button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleCreate} className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <Input label={`${t("common.name")} *`} value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} required />
              <Input label={`${t("common.username")} *`} value={form.username} onChange={(e) => setForm((f) => ({ ...f, username: e.target.value }))} required />
            </div>
            <Input label={`${t("common.password")} *`} type="password" value={form.password} onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))} required minLength={6} />
            <div className="grid grid-cols-2 gap-3">
              <Input label={t("common.phone")} value={form.phone} onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))} />
              <Input label={t("common.email")} type="email" value={form.email} onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} />
            </div>
            {/* Supervisors do not drive -> national ID. University drivers keep the licence. */}
            {isSchool ? (
              <Input label={t("drivers.nationalId")} value={form.national_id} onChange={(e) => setForm((f) => ({ ...f, national_id: e.target.value }))} />
            ) : (
              <>
                <Input label={t("drivers.license")} value={form.license_number} onChange={(e) => setForm((f) => ({ ...f, license_number: e.target.value }))} />
                <div className="grid grid-cols-2 gap-3">
                  <Input label={t("drivers.licenseStart")} type="date" value={form.license_start_date} onChange={(e) => setForm((f) => ({ ...f, license_start_date: e.target.value }))} />
                  <Input label={t("drivers.licenseExpiry")} type="date" value={form.license_expiry_date} onChange={(e) => setForm((f) => ({ ...f, license_expiry_date: e.target.value }))} />
                </div>
              </>
            )}
            {createError &&<div className="note note-bad">{createError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={creating} className="w-auto px-6">{t("common.create")}</Button>
            </div>
          </form>
        )}
      </Modal>

      <ReadinessModal driverId={readyFor?.id ?? null} driverName={readyFor?.name ?? ""} open={readyFor !== null} onClose={() => setReadyFor(null)} />

      <Modal open={editDriver !== null} onClose={() => setEditDriver(null)} title={dt("drivers.editDriver", "drivers.editSupervisor")}>
        {editDriver && (
          <div className="space-y-4">
          <AccountAccess accountId={editDriver.id} name={editDriver.name} />
          <form onSubmit={handleEdit} className="space-y-3">
            <Input label={`${t("common.name")} *`} value={eForm.name} onChange={(e) => setEForm((f) => ({ ...f, name: e.target.value }))} required />
            <Input label={t("common.phone")} value={eForm.phone} onChange={(e) => setEForm((f) => ({ ...f, phone: e.target.value }))} />
            {isSchool ? (
              <Input label={t("drivers.nationalId")} value={eForm.national_id} onChange={(e) => setEForm((f) => ({ ...f, national_id: e.target.value }))} />
            ) : (
              <>
                <Input label={t("drivers.license")} value={eForm.license_number} onChange={(e) => setEForm((f) => ({ ...f, license_number: e.target.value }))} />
                <div className="grid grid-cols-2 gap-3">
                  <Input label={t("drivers.licenseStart")} type="date" value={eForm.license_start_date} onChange={(e) => setEForm((f) => ({ ...f, license_start_date: e.target.value }))} />
                  <Input label={t("drivers.licenseExpiry")} type="date" value={eForm.license_expiry_date} onChange={(e) => setEForm((f) => ({ ...f, license_expiry_date: e.target.value }))} />
                </div>
              </>
            )}
            <label className="flex items-center gap-2 text-sm text-body">
              <input type="checkbox" checked={eForm.is_active} onChange={(e) => setEForm((f) => ({ ...f, is_active: e.target.checked }))} className="h-4 w-4 " />
              {t("common.active")}
            </label>
            {eError && <div className="note note-bad">{eError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setEditDriver(null)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
            </div>
          </form>
          </div>
        )}
      </Modal>
    </div>
  );
}
