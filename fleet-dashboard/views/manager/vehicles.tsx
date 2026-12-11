"use client";

import { useCallback, useEffect, useState } from "react";
import {
  listVehicles,
  createVehicle,
  updateVehicle,
  deleteVehicle,
  bulkCreateVehicles,
  trackingUrl,
  type ManagerVehicle,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import BulkImport from "@/components/BulkImport";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import StatusBadge from "@/components/StatusBadge";
import { EditIcon, TrashIcon } from "@/components/RowIcons";
import { TripsOfLink } from "@/components/trips/ui";
import { TRIPS_ON } from "@/lib/managerNav";
import { Bus, Empty, Ic, PageHeader, SkRows, num, plural } from "@/components/ui";
import { ask } from "@/lib/confirm";

const VEHICLE_COLUMNS = [
  { key: "bus_number", header: "bus_number", aliases: ["bus number", "bus"] },
  { key: "plate_number", header: "plate_number", aliases: ["plate", "plate number"] },
  { key: "capacity", header: "capacity", aliases: ["seats"] },
];
const VEHICLE_SAMPLE = [
  { bus_number: "BUS-101", plate_number: "ABC-1234", capacity: "40" },
  { bus_number: "BUS-102", plate_number: "XYZ-5678", capacity: "52" },
];

export default function ManagerVehiclesPage() {
  const { t, tx, lang } = useT();
  const toast = useToast();
  const [vehicles, setVehicles] = useState<ManagerVehicle[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ bus_number: "", plate_number: "", capacity: "" });
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);

  const [editVehicle, setEditVehicle] = useState<ManagerVehicle | null>(null);
  const [eForm, setEForm] = useState({ bus_number: "", plate_number: "", capacity: "", is_active: true });
  const [saving, setSaving] = useState(false);
  const [eError, setEError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setVehicles(await listVehicles());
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
    setForm({ bus_number: "", plate_number: "", capacity: "" });
    setCreateError(null);
    setOpen(true);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setCreateError(null);
    try {
      await createVehicle({
        bus_number: form.bus_number.trim(),
        plate_number: form.plate_number.trim() || undefined,
        capacity: form.capacity.trim() ? Number(form.capacity) : undefined,
      });
      setOpen(false);
      toast.success(t("toast.created"));
      await load();
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  function openEdit(v: ManagerVehicle) {
    setEditVehicle(v);
    setEForm({ bus_number: v.bus_number, plate_number: v.plate_number ?? "", capacity: v.capacity != null ? String(v.capacity) : "", is_active: v.is_active });
    setEError(null);
  }

  async function handleEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editVehicle) return;
    setSaving(true);
    setEError(null);
    try {
      await updateVehicle(editVehicle.id, { bus_number: eForm.bus_number.trim(), plate_number: eForm.plate_number.trim() || null, capacity: eForm.capacity.trim() ? Number(eForm.capacity) : null, is_active: eForm.is_active });
      setEditVehicle(null);
      toast.success(t("toast.saved"));
      await load();
    } catch (err) {
      setEError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(v: ManagerVehicle) {
    if (!(await ask(t("vehicles.deleteConfirm")))) return;
    try {
      await deleteVehicle(v.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("common.failed"));
    }
  }

  async function copyLink(id: string, url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(id);
      setTimeout(() => setCopied((c) => (c === id ? null : c)), 1500);
    } catch {
      /* clipboard blocked; the link is still visible to copy manually */
    }
  }

  return (
    <div>
      <PageHeader
        title={tx("Buses", "الحافلات")}
        meta={<>{loading ? t("common.loading") : plural(vehicles.length, lang, ["bus", "buses"], ["حافلة واحدة", "حافلتان", "حافلات", "حافلة"])}</>}
        actions={<><BulkImport templateName="vehicles_template.csv" columns={VEHICLE_COLUMNS} sample={VEHICLE_SAMPLE} onImport={bulkCreateVehicles} onDone={load} />
          <button
            onClick={openModal}
            className="btn btn-primary"
          >
            <Ic n="plus" size={15} />{t("vehicles.newVehicle")}
          </button></>}
      />

      {error && (
        <div className="note note-bad mb-4">
          {error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button>
        </div>
      )}

      {!loading && vehicles.length === 0 && !error ? (
        <Empty
          title={tx("No buses yet", "لا توجد حافلات بعد")}
          action={<button onClick={openModal} className="btn btn-primary"><Ic n="plus" size={15} />{t("vehicles.newVehicle")}</button>}
        >
          {tx("Add the fleet's buses, or import them from a sheet.", "أضف حافلات الأسطول، أو استوردها من ملف.")}
        </Empty>
      ) : (
      <div className="tbl-wrap">
        <table className="tbl min-w-[620px]">
          <thead>
            <tr>
              <th>{t("vehicles.busNumber")}</th>
              <th className="!text-end">{t("vehicles.capacity")}</th>
              <th>{t("vehicles.trackingLink")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {loading && vehicles.length === 0 && <SkRows rows={6} cols={[160, 50, 200, 80]} />}
            {vehicles.map((v) => {
              const url = trackingUrl(v.share_token);
              return (
                <tr key={v.id}>
                  <td>
                    <span className="flex items-center gap-2.5">
                      <Bus n={v.bus_number} />
                      <span className="text-muted tnum" dir="auto">{v.plate_number ?? ""}</span>
                      {!v.is_active && <StatusBadge status="inactive" />}
                    </span>
                  </td>
                  <td className="num">{v.capacity != null ? num(v.capacity, lang) : "–"}</td>
                  <td>
                    <span className="flex items-center gap-1">
                      <button onClick={() => copyLink(v.id, url)} className="btn btn-quiet btn-sm" title={url}>
                        <Ic n={copied === v.id ? "check" : "copy"} size={14} className={copied === v.id ? "text-accent" : ""} />
                        {copied === v.id ? t("vehicles.copied") : tx("Copy link", "نسخ الرابط")}
                      </button>
                      <a href={url} target="_blank" rel="noreferrer" className="btn btn-quiet btn-icon btn-sm" title={tx("Open the riders' page", "فتح صفحة الركاب")} aria-label={tx("Open the riders' page", "فتح صفحة الركاب")}>
                        <Ic n="link" size={14} />
                      </a>
                    </span>
                  </td>
                  <td>
                    <div className="flex items-center justify-end gap-0.5">
                      {TRIPS_ON && <TripsOfLink by="vehicle" id={v.id} label={t("nav.trips")} />}
                      <button onClick={() => openEdit(v)} title={t("vehicles.editVehicle")} aria-label={t("vehicles.editVehicle")} className="btn btn-quiet btn-icon btn-sm"><EditIcon /></button>
                      <button onClick={() => handleDelete(v)} title={t("common.delete")} aria-label={t("common.delete")} className="btn btn-quiet btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"><TrashIcon /></button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      )}

      <Modal open={open} onClose={() => setOpen(false)} title={t("vehicles.newVehicle")}>
        <form onSubmit={handleCreate} className="space-y-3">
          <Input label={`${t("vehicles.busNumber")} *`} value={form.bus_number} onChange={(e) => setForm((f) => ({ ...f, bus_number: e.target.value }))} required />
          <Input label={t("vehicles.plateNumber")} value={form.plate_number} onChange={(e) => setForm((f) => ({ ...f, plate_number: e.target.value }))} />
          <Input label={t("vehicles.capacity")} type="number" min={0} value={form.capacity} onChange={(e) => setForm((f) => ({ ...f, capacity: e.target.value }))} />
          {createError && <div className="note note-bad">{createError}</div>}
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={() => setOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
            <Button type="submit" loading={creating} className="w-auto px-6">{t("common.create")}</Button>
          </div>
        </form>
      </Modal>

      <Modal open={editVehicle !== null} onClose={() => setEditVehicle(null)} title={t("vehicles.editVehicle")}>
        {editVehicle && (
          <form onSubmit={handleEdit} className="space-y-3">
            <Input label={`${t("vehicles.busNumber")} *`} value={eForm.bus_number} onChange={(e) => setEForm((f) => ({ ...f, bus_number: e.target.value }))} required />
            <Input label={t("vehicles.plateNumber")} value={eForm.plate_number} onChange={(e) => setEForm((f) => ({ ...f, plate_number: e.target.value }))} />
            <Input label={t("vehicles.capacity")} type="number" min={0} value={eForm.capacity} onChange={(e) => setEForm((f) => ({ ...f, capacity: e.target.value }))} />
            <label className="flex items-center gap-2 text-sm text-body">
              <input type="checkbox" checked={eForm.is_active} onChange={(e) => setEForm((f) => ({ ...f, is_active: e.target.checked }))} className="h-4 w-4 " />
              {t("common.active")}
            </label>
            {eError && <div className="note note-bad">{eError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setEditVehicle(null)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
            </div>
          </form>
        )}
      </Modal>
    </div>
  );
}
