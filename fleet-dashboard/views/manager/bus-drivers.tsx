"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listBusDrivers,
  createBusDriver,
  updateBusDriver,
  deleteBusDriver,
  bulkCreateBusDrivers,
  type BusDriver,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import BulkImport from "@/components/BulkImport";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import { EditIcon, TrashIcon } from "@/components/RowIcons";
import { PageHeader, Ic } from "@/components/ui";
import { ask } from "@/lib/confirm";
import { fmtDate } from "@/lib/time";

const BUS_DRIVER_COLUMNS = [
  { key: "name", header: "name" },
  { key: "phone", header: "phone" },
  { key: "license_number", header: "license_number", aliases: ["license", "license no"] },
  { key: "license_start_date", header: "license_start_date", aliases: ["license start", "start_date"] },
  { key: "license_end_date", header: "license_end_date", aliases: ["license end", "end_date", "expiry"] },
];
const BUS_DRIVER_SAMPLE = [
  { name: "Mahmoud Salah", phone: "0100-111-2222", license_number: "DL-55123", license_start_date: "2023-01-15", license_end_date: "2028-01-14" },
  { name: "Osama Fathy", phone: "0101-333-4444", license_number: "DL-55987", license_start_date: "2022-06-01", license_end_date: "2027-05-31" },
];

const EMPTY = { name: "", phone: "", license_number: "", license_start_date: "", license_end_date: "" };

function isExpired(endDate: string | null): boolean {
  if (!endDate) return false;
  const d = new Date(endDate);
  if (Number.isNaN(d.getTime())) return false;
  // Compare on date only (end of that day still valid).
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return d < today;
}

export default function ManagerBusDriversPage() {
  const { t, lang } = useT();
  const toast = useToast();
  const [rows, setRows] = useState<BusDriver[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<BusDriver | null>(null);
  const [form, setForm] = useState({ ...EMPTY });
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await listBusDrivers());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function openCreate() {
    setEditing(null);
    setForm({ ...EMPTY });
    setFormError(null);
    setOpen(true);
  }

  function openEdit(b: BusDriver) {
    setEditing(b);
    setForm({
      name: b.name,
      phone: b.phone ?? "",
      license_number: b.license_number ?? "",
      license_start_date: (b.license_start_date ?? "").slice(0, 10),
      license_end_date: (b.license_end_date ?? "").slice(0, 10),
    });
    setFormError(null);
    setOpen(true);
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setFormError(null);
    try {
      const payload = {
        name: form.name.trim(),
        phone: form.phone.trim() || null,
        license_number: form.license_number.trim() || null,
        license_start_date: form.license_start_date || null,
        license_end_date: form.license_end_date || null,
      };
      if (editing) await updateBusDriver(editing.id, payload);
      else await createBusDriver(payload);
      setOpen(false);
      toast.success(editing ? t("toast.saved") : t("toast.created"));
      await load();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(b: BusDriver) {
    if (!(await ask(t("busDrivers.deleteConfirm")))) return;
    try {
      await deleteBusDriver(b.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("common.failed"));
    }
  }

  return (
    <div>
      <PageHeader
        title={t("nav.busDrivers")}
        meta={loading ? t("common.loading") : t("busDrivers.subtitle")}
        actions={<><BulkImport templateName="bus_drivers_template.csv" columns={BUS_DRIVER_COLUMNS} sample={BUS_DRIVER_SAMPLE} onImport={bulkCreateBusDrivers} onDone={load} />
          <button
            onClick={openCreate}
            className="btn btn-primary"
          >
            <Ic n="plus" size={15} />{t("busDrivers.new")}
          </button></>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      <div className="tbl-wrap">
        <table className="tbl min-w-[640px]">
          <thead>
            <tr>
              <th>{t("common.name")}</th>
              <th>{t("common.phone")}</th>
              <th>{t("drivers.license")}</th>
              <th>{t("busDrivers.licenseValidity")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {!loading && rows.length === 0 && !error && (
              <tr><td colSpan={5} className="text-center text-muted">—</td></tr>
            )}
            {rows.map((b) => {
              const expired = isExpired(b.license_end_date);
              return (
                <tr key={b.id} className={expired ? "row-bad" : undefined}>
                  <td><span className="main block"><bdi>{b.name}</bdi></span></td>
                  <td className="tnum text-body" dir="ltr">{b.phone ? <a className="link-quiet" href={`tel:${b.phone}`}>{b.phone}</a> : "–"}</td>
                  <td className="tnum text-muted">{b.license_number ?? "–"}</td>
                  <td>
                    {b.license_start_date || b.license_end_date ? (
                      <span className="inline-flex items-center gap-2">
                        <span className="text-body">
                          <span className="tnum">{b.license_start_date ? fmtDate(b.license_start_date.slice(0, 10) + "T12:00:00", lang) : "–"}</span>{" → "}<span className="tnum">{b.license_end_date ? fmtDate(b.license_end_date.slice(0, 10) + "T12:00:00", lang) : "–"}</span>
                        </span>
                        {expired && (
                          <span className="chip chip-bad">
                            {t("busDrivers.expired")}
                          </span>
                        )}
                      </span>
                    ) : (
                      <span className="text-muted">—</span>
                    )}
                  </td>
                  <td>
                    <div className="flex items-center justify-end gap-0.5">
                      <button onClick={() => openEdit(b)} title={t("busDrivers.edit")} aria-label={t("busDrivers.edit")} className="btn btn-quiet btn-icon btn-sm"><EditIcon /></button>
                      <button onClick={() => handleDelete(b)} title={t("common.delete")} aria-label={t("common.delete")} className="btn btn-quiet btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"><TrashIcon /></button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <Modal open={open} onClose={() => setOpen(false)} title={editing ? t("busDrivers.edit") : t("busDrivers.new")}>
        <form onSubmit={handleSave} className="space-y-3">
          <Input label={`${t("common.name")} *`} value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} required />
          <Input label={t("common.phone")} value={form.phone} onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))} />
          <Input label={t("drivers.license")} value={form.license_number} onChange={(e) => setForm((f) => ({ ...f, license_number: e.target.value }))} />
          <div className="grid grid-cols-2 gap-3">
            <Input label={t("drivers.licenseStart")} type="date" value={form.license_start_date} onChange={(e) => setForm((f) => ({ ...f, license_start_date: e.target.value }))} />
            <Input label={t("drivers.licenseExpiry")} type="date" value={form.license_end_date} onChange={(e) => setForm((f) => ({ ...f, license_end_date: e.target.value }))} />
          </div>
          {formError && <div className="note note-bad">{formError}</div>}
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={() => setOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
            <Button type="submit" loading={saving} className="w-auto px-6">{editing ? t("common.save") : t("common.create")}</Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
