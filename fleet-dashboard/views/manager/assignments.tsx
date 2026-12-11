"use client";

import { Fragment, useCallback, useEffect, useState } from "react";
import {
  listAssignments,
  createAssignment,
  updateAssignment,
  deleteAssignment,
  listDrivers,
  listRoutes,
  listVehicles,
  listBusDrivers,
  AssignmentConflictError,
  type ManagerAssignment,
  type ManagerDriver,
  type ManagerRoute,
  type ManagerVehicle,
  type BusDriver,
  type AssignmentConflict,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import RouteEditor from "@/components/RouteEditor";
import SelectField from "@/components/SelectField";
import { Bus, Empty, Ic, PageHeader, SkRows, plural } from "@/components/ui";
import { fmtDate, localizeDigits } from "@/lib/time";
import { ask } from "@/lib/confirm";

const emptyForm = { driver_id: "", route_id: "", vehicle_id: "", trip_date: "", shift_label: "", start_time: "", end_time: "", bus_driver_id: "" };

// Fill "{name}"-style placeholders in a translated template.
function fill(template: string, vars: Record<string, string>): string {
  return Object.entries(vars).reduce((acc, [k, v]) => acc.split(`{${k}}`).join(v), template);
}

export default function ManagerAssignmentsPage() {
  const { t, tx, lang } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();
  const [assignments, setAssignments] = useState<ManagerAssignment[]>([]);
  const [dateFilter, setDateFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [drivers, setDrivers] = useState<ManagerDriver[]>([]);
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [vehicles, setVehicles] = useState<ManagerVehicle[]>([]);
  const [busDrivers, setBusDrivers] = useState<BusDriver[]>([]);

  const [open, setOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // "+ Add" next to the route select: opens the map route editor ON TOP of this
  // form (the modal + its state stay mounted underneath), and on save comes
  // straight back with the new route selected. Nothing typed is lost.
  const [routeEditorOpen, setRouteEditorOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setAssignments(await listAssignments(dateFilter || undefined));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dateFilter]);

  useEffect(() => {
    load();
  }, [load]);

  async function loadOptions() {
    // Each list is independent: one failed request must not blank the others
    // (seen live: a single transient failure left every select empty).
    const [d, r, v, b] = await Promise.allSettled([
      listDrivers(),
      listRoutes(),
      listVehicles(),
      isSchool ? listBusDrivers() : Promise.resolve([] as BusDriver[]), // school-only bus driver options
    ]);
    if (d.status === "fulfilled") setDrivers(d.value);
    if (r.status === "fulfilled") setRoutes(r.value);
    if (v.status === "fulfilled") setVehicles(v.value);
    if (b.status === "fulfilled") setBusDrivers(b.value);
  }

  async function openCreate() {
    setEditingId(null);
    setForm(emptyForm);
    setFormError(null);
    setOpen(true);
    await loadOptions();
  }

  async function openEdit(a: ManagerAssignment) {
    setEditingId(a.id);
    setForm({
      driver_id: a.driver_id,
      route_id: a.route_id,
      vehicle_id: a.vehicle_id,
      trip_date: a.trip_date,
      shift_label: a.shift_label ?? "",
      start_time: (a.start_time ?? "").slice(0, 5),
      end_time: (a.end_time ?? "").slice(0, 5),
      bus_driver_id: a.bus_driver_id ?? "",
    });
    setFormError(null);
    setOpen(true);
    await loadOptions();
  }

  function conflictMessage(c: AssignmentConflict): string {
    const vars = {
      name: c.name ?? "—",
      route: c.route_name ?? "—",
      start: c.start,
      end: c.end,
    };
    return fill(t(c.resource === "driver" ? "assign.conflictDriver" : "assign.conflictVehicle"), vars);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    // Client-side window sanity check (server enforces it too).
    if (form.start_time && form.end_time && form.end_time <= form.start_time) {
      setFormError(t("assign.endAfterStart"));
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const payload = {
        driver_id: form.driver_id,
        route_id: form.route_id,
        vehicle_id: form.vehicle_id,
        trip_date: form.trip_date,
        shift_label: form.shift_label.trim() || undefined,
        start_time: form.start_time || undefined,
        end_time: form.end_time || undefined,
        // School module: the linked bus driver (only sent for school orgs).
        bus_driver_id: isSchool ? form.bus_driver_id || undefined : undefined,
      };
      if (editingId) await updateAssignment(editingId, payload);
      else await createAssignment(payload);
      setOpen(false);
      toast.success(editingId ? t("toast.saved") : t("toast.created"));
      await load();
    } catch (err) {
      if (err instanceof AssignmentConflictError) setFormError(conflictMessage(err.conflict));
      else setFormError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(a: ManagerAssignment) {
    if (!(await ask(t("assign.deleteConfirm")))) return;
    try {
      await deleteAssignment(a.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    }
  }

  const canSubmit =
    !!form.driver_id && !!form.route_id && !!form.vehicle_id && !!form.trip_date && !!form.start_time && !!form.end_time;

  return (
    <div>
      <PageHeader
        title={t("nav.assignments")}
        meta={<>{loading ? t("common.loading") : plural(assignments.length, lang, ["assignment", "assignments"], ["تكليف واحد", "تكليفان", "تكليفات", "تكليفًا"])}</>}
        actions={<><input
            type="date"
            value={dateFilter}
            onChange={(e) => setDateFilter(e.target.value)}
            className={"field field-sm !w-auto" + (dateFilter ? " is-set" : "")}
            aria-label={t("common.date")}
          />
          {dateFilter && (
            <button onClick={() => setDateFilter("")} className="link text-[13px]">{t("assign.clear")}</button>
          )}
          <button onClick={openCreate} className="btn btn-primary">
            <Ic n="plus" size={15} />{t("assign.newAssignment")}
          </button></>}
      />

      {error && (
        <div className="note note-bad mb-4">{error}</div>
      )}

      {!loading && assignments.length === 0 && !error ? (
        <Empty
          title={dateFilter ? tx("Nothing on this day", "لا شيء في هذا اليوم") : t("assign.none")}
          action={<button onClick={openCreate} className="btn btn-primary"><Ic n="plus" size={15} />{t("assign.newAssignment")}</button>}
        >
          {tx("Each line puts a driver and a bus on a route for one trip.", "كل سطر يربط سائقًا وحافلة بمسار لرحلة واحدة.")}
        </Empty>
      ) : (
      <div className="tbl-wrap">
        <table className="tbl min-w-[720px]">
          <thead>
            <tr>
              <th className="w-[130px]">{tx("Time", "الوقت")}</th>
              <th>{t("common.route")}</th>
              <th>{t("common.vehicle")}</th>
              <th>{isSchool ? t("common.supervisor") : t("common.driver")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {loading && assignments.length === 0 && <SkRows rows={8} cols={[90, 200, 60, 160, 60]} />}
            {assignments.map((a, idx) => {
              const newDay = idx === 0 || assignments[idx - 1].trip_date !== a.trip_date;
              return (
                <Fragment key={a.id}>
                  {newDay && (
                    <tr className="!bg-transparent">
                      <td colSpan={5} className="!pb-1.5 !pt-5 text-[12.5px] font-semibold text-fg">
                        {a.trip_date ? fmtDate(a.trip_date + "T12:00:00", lang) : "–"}
                      </td>
                    </tr>
                  )}
                  <tr>
                    <td className="tnum text-fg">
                      {a.start_time ? localizeDigits(a.start_time.slice(0, 5), lang) : "–"}
                      <span className="text-faint">{" – "}</span>
                      <span className="text-muted">{a.end_time ? localizeDigits(a.end_time.slice(0, 5), lang) : "–"}</span>
                    </td>
                    <td>
                      <span className="main block"><bdi>{a.route_name ?? "–"}</bdi></span>
                      {a.shift_label && !(a.route_name ?? "").includes(a.shift_label) && <span className="sub">{a.shift_label}</span>}
                    </td>
                    <td>{a.vehicle_bus_number ? <Bus n={a.vehicle_bus_number} /> : <span className="text-muted">–</span>}</td>
                    <td>
                      <span className="block text-body"><bdi>{a.driver_name ?? "–"}</bdi></span>
                      {isSchool && a.bus_driver_name && <span className="sub">{t("common.busDriver")}: <bdi>{a.bus_driver_name}</bdi></span>}
                    </td>
                    <td>
                      <div className="flex items-center justify-end gap-0.5">
                        <button onClick={() => openEdit(a)} title={t("common.edit")} aria-label={t("common.edit")} className="btn btn-quiet btn-icon btn-sm"><Ic n="edit" size={15} /></button>
                        <button onClick={() => handleDelete(a)} title={t("common.delete")} aria-label={t("common.delete")} className="btn btn-quiet btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"><Ic n="trash" size={15} /></button>
                      </div>
                    </td>
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      )}

      <Modal open={open} onClose={() => setOpen(false)} title={editingId ? t("assign.editAssignment") : t("assign.newAssignment")}>
        <form onSubmit={handleSubmit} className="space-y-3">
          <SelectField label={`${isSchool ? t("common.supervisor") : t("common.driver")} *`} value={form.driver_id} onChange={(v) => setForm((f) => ({ ...f, driver_id: v }))} options={drivers.map((d) => ({ value: d.id, label: `${d.name} (${d.username})` }))} placeholder={t("assign.select")} />
          <SelectField
            label={`${t("common.route")} *`}
            value={form.route_id}
            onChange={(v) => setForm((f) => ({ ...f, route_id: v }))}
            options={routes.map((r) => ({ value: r.id, label: r.name }))}
            placeholder={t("assign.select")}
            action={
              <button
                type="button"
                onClick={() => setRouteEditorOpen(true)}
                title={t("assign.addRouteTitle")}
                className="btn btn-line btn-sm"
              >
                {t("assign.addRoute")}
              </button>
            }
          />
          <SelectField label={`${t("common.vehicle")} *`} value={form.vehicle_id} onChange={(v) => setForm((f) => ({ ...f, vehicle_id: v }))} options={vehicles.map((v) => ({ value: v.id, label: v.bus_number }))} placeholder={t("assign.select")} />
          <Input label={`${t("assign.tripDate")} *`} type="date" value={form.trip_date} onChange={(e) => setForm((f) => ({ ...f, trip_date: e.target.value }))} required />
          <div className="grid grid-cols-2 gap-3">
            <Input label={`${t("assign.startTime")} *`} type="time" value={form.start_time} onChange={(e) => setForm((f) => ({ ...f, start_time: e.target.value }))} required />
            <Input label={`${t("assign.endTime")} *`} type="time" value={form.end_time} onChange={(e) => setForm((f) => ({ ...f, end_time: e.target.value }))} required />
          </div>
          <Input label={t("assign.shiftLabel")} value={form.shift_label} onChange={(e) => setForm((f) => ({ ...f, shift_label: e.target.value }))} />
          {isSchool && (
            <SelectField
              label={t("assign.busDriver")}
              value={form.bus_driver_id}
              onChange={(v) => setForm((f) => ({ ...f, bus_driver_id: v }))}
              options={busDrivers.map((b) => ({ value: b.id, label: b.phone ? `${b.name} · ${b.phone}` : b.name }))}
              placeholder={t("assign.select")}
            />
          )}
          {formError && <div className="note note-bad">{formError}</div>}
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={() => setOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
            <Button type="submit" loading={saving} className="w-auto px-6" disabled={!canSubmit}>{editingId ? t("assign.save") : t("assign.assign")}</Button>
          </div>
        </form>
      </Modal>

      {/* Route editor launched from the assign form: stacks above the modal;
          closing it (save or cancel) returns to the untouched form. */}
      {routeEditorOpen && (
        <RouteEditor
          onClose={() => setRouteEditorOpen(false)}
          onSaved={(saved) => {
            setRouteEditorOpen(false);
            setRoutes((rs) => (rs.some((r) => r.id === saved.id) ? rs : [...rs, saved]));
            setForm((f) => ({ ...f, route_id: saved.id }));
            toast.success(t("toast.created"));
          }}
        />
      )}
    </div>
  );
}
