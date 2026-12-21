"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  listPassengers,
  createPassenger,
  updatePassenger,
  deletePassenger,
  bulkCreatePassengers,
  bulkCreateStudents,
  listRoutes,
  type ManagerPassenger,
  type ManagerRoute,
  type PassengerCreateResult,
  type BulkPassengerRow,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useIsSchool } from "@/lib/module";
import { useToast } from "@/lib/toast";
import Button from "@/components/Button";
import BulkImport from "@/components/BulkImport";
import Input from "@/components/Input";
import Modal from "@/components/Modal";
import AccountAccess from "@/components/AccountAccess";
import StatusBadge from "@/components/StatusBadge";
import { EditIcon, TrashIcon } from "@/components/RowIcons";
import Icon from "@/components/Icon";
import { Empty, Ic, PageHeader, SearchBox, SkRows, num, plural } from "@/components/ui";
import { ask } from "@/lib/confirm";

// FRESH student bulk import with the CURRENT fields (parent email = login).
const STUDENT_COLUMNS = [
  { key: "name", header: "name", aliases: ["student name", "student_name"] },
  { key: "parent_phone", header: "parent_phone", aliases: ["parent phone"] },
  { key: "parent_email", header: "parent_email", aliases: ["parent email", "email"] },
  { key: "student_phone", header: "student_phone", aliases: ["student phone"] },
  { key: "grade", header: "grade", aliases: ["year", "school year"] },
  { key: "class_name", header: "class_name", aliases: ["class", "section"] },
  { key: "route", header: "route", aliases: ["route_id", "route name", "route_name"] },
  { key: "drop_off_stop", header: "drop_off_stop", aliases: ["drop off", "dropoff", "drop-off stop", "drop off stop", "stop"] },
];
const STUDENT_SAMPLE = [
  { name: "Nour Hassan", parent_phone: "0100-123-4567", parent_email: "nour.parent@example.com", student_phone: "", grade: "Grade 5", class_name: "5-B", route: "Maadi Morning", drop_off_stop: "Road 9" },
  { name: "Youssef Amir", parent_phone: "0111-222-3333", parent_email: "youssef.parent@example.com", student_phone: "0120-999-8888", grade: "Grade 3", class_name: "3-A", route: "Maadi Morning", drop_off_stop: "Victoria Square" },
];

function fill(s: string, v: Record<string, string | number>): string {
  return Object.entries(v).reduce((a, [k, val]) => a.split(`{${k}}`).join(String(val)), s);
}

// Very small CSV parser: splits lines/commas and trims. Header row maps columns
// by name so order is flexible. Fields with commas aren't supported (fine for
// this template).
function parseCsv(text: string): BulkPassengerRow[] {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  if (lines.length < 2) return [];
  const header = lines[0].split(",").map((h) => h.trim().toLowerCase());
  const idx = (names: string[]) => header.findIndex((h) => names.includes(h));
  const iName = idx(["name", "student name", "student_name"]);
  const iUni = idx(["university_id", "university id", "universityid"]);
  const iEmail = idx(["email"]);
  const iRoute = idx(["route", "route_id", "route name", "route_name"]);
  const rows: BulkPassengerRow[] = [];
  for (let i = 1; i < lines.length; i++) {
    const c = lines[i].split(",").map((x) => x.trim());
    rows.push({
      name: iName >= 0 ? c[iName] ?? "" : "",
      email: iEmail >= 0 ? c[iEmail] ?? "" : "",
      university_id: iUni >= 0 ? c[iUni] || undefined : undefined,
      route: iRoute >= 0 ? c[iRoute] ?? "" : "",
    });
  }
  return rows;
}

const STUDENT_EMPTY = { name: "", email: "", university_id: "", route_id: "", parent_email: "", parent_phone: "", student_phone: "", grade: "", class_name: "", drop_off_stop: "", return_route_id: "", return_stop: "" };

export default function ManagerPassengersPage() {
  const { t, tx, lang } = useT();
  const isSchool = useIsSchool();
  const toast = useToast();
  const [passengers, setPassengers] = useState<ManagerPassenger[]>([]);
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // ?q= (the search palette links here) and ?route= filter the list.
  const [q, setQ] = useState("");
  const [routeF, setRouteF] = useState("");
  useEffect(() => {
    const sp = new URLSearchParams(window.location.search);
    setQ(sp.get("q") ?? "");
    setRouteF(sp.get("route") ?? "");
  }, []);
  // Written only when the person changes it, so a shared link keeps its search.
  const setParam = (k: "q" | "route", v: string) => {
    (k === "q" ? setQ : setRouteF)(v);
    const sp = new URLSearchParams(window.location.search);
    if (v.trim()) sp.set(k, v.trim());
    else sp.delete(k);
    const qs = sp.toString();
    window.history.replaceState(null, "", window.location.pathname + (qs ? `?${qs}` : ""));
  };

  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ ...STUDENT_EMPTY });
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [created, setCreated] = useState<PassengerCreateResult | null>(null);

  const [editP, setEditP] = useState<ManagerPassenger | null>(null);
  const [eForm, setEForm] = useState({ name: "", university_id: "", route_id: "", is_active: true, parent_email: "", parent_phone: "", student_phone: "", grade: "", class_name: "", drop_off_stop: "", return_route_id: "", return_stop: "" });
  const [saving, setSaving] = useState(false);
  const [eError, setEError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setPassengers(await listPassengers());
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    load();
    listRoutes().then(setRoutes).catch(() => {});
  }, [load]);

  const routeName = (id: string | null) => routes.find((r) => r.id === id)?.name ?? "—";

  function openCreate() {
    setForm({ ...STUDENT_EMPTY });
    setCreateError(null);
    setCreated(null);
    setOpen(true);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setCreateError(null);
    try {
      // School: the parent's email IS the login (the parent tracks the bus).
      const payload = isSchool
        ? {
            name: form.name.trim(),
            email: form.parent_email.trim(),
            route_id: form.route_id || undefined, // no route yet is allowed
            parent_email: form.parent_email.trim(),
            parent_phone: form.parent_phone.trim() || undefined,
            student_phone: form.student_phone.trim() || undefined,
            grade: form.grade.trim() || undefined,
            class_name: form.class_name.trim() || undefined,
            drop_off_stop: form.drop_off_stop.trim() || undefined,
            // the trip home on another bus (empty = the same route both ways)
            return_route_id: form.return_route_id || undefined,
            return_stop: form.return_route_id ? form.return_stop.trim() || undefined : undefined,
          }
        : { name: form.name.trim(), email: form.email.trim(), university_id: form.university_id.trim() || undefined, route_id: form.route_id || undefined };
      const res = await createPassenger(payload);
      setCreated(res);
      toast.success(t("toast.created"));
      await load();
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setCreating(false);
    }
  }

  function openEdit(p: ManagerPassenger) {
    setEditP(p);
    setEForm({
      name: p.name ?? "",
      university_id: p.university_id ?? "",
      route_id: p.route_id ?? "",
      is_active: p.is_active,
      parent_email: p.parent_email ?? "",
      parent_phone: p.parent_phone ?? "",
      student_phone: p.student_phone ?? "",
      grade: p.grade ?? "",
      class_name: p.class_name ?? "",
      drop_off_stop: p.drop_off_stop ?? "",
      return_route_id: p.return_route_id ?? "",
      return_stop: p.return_stop ?? "",
    });
    setEError(null);
  }

  async function handleEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editP) return;
    setSaving(true);
    setEError(null);
    try {
      const patch = isSchool
        ? {
            name: eForm.name.trim(),
            route_id: eForm.route_id || null, // empty = clear the route
            is_active: eForm.is_active,
            parent_email: eForm.parent_email.trim() || null,
            parent_phone: eForm.parent_phone.trim() || null,
            student_phone: eForm.student_phone.trim() || null,
            grade: eForm.grade.trim() || null,
            class_name: eForm.class_name.trim() || null,
            drop_off_stop: eForm.drop_off_stop.trim() || null,
            // sent only when changed, so editing works before database update 068 too
            ...(eForm.return_route_id !== (editP.return_route_id ?? "") || eForm.return_stop !== (editP.return_stop ?? "")
              ? { return_route_id: eForm.return_route_id || null, return_stop: eForm.return_route_id ? eForm.return_stop.trim() || null : null }
              : {}),
          }
        : { name: eForm.name.trim(), university_id: eForm.university_id.trim() || null, route_id: eForm.route_id || null, is_active: eForm.is_active };
      await updatePassenger(editP.id, patch);
      setEditP(null);
      toast.success(t("toast.saved"));
      await load();
    } catch (err) {
      setEError(err instanceof Error ? err.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(p: ManagerPassenger) {
    if (!(await ask(t("pax.deleteConfirm")))) return;
    try {
      await deletePassenger(p.id);
      toast.success(t("toast.deleted"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("common.failed"));
    }
  }

  function downloadTemplate() {
    const csv = "name,university_id,email,route\nAhmed Ali,2021001,ahmed@example.com,Downtown Loop\n";
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "passengers_template.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) {
      try {
        const text = await file.text();
        const rows = parseCsv(text);
        if (rows.length === 0) {
          toast.error(t("common.failed"));
        } else {
          const res = await bulkCreatePassengers(rows);
          toast.success(fill(t("pax.bulkResult"), { created: res.created, failed: res.failed }));
          res.errors.slice(0, 6).forEach((er) => toast.error(fill(t("pax.rowError"), { row: er.row, email: er.label ?? "", error: er.error })));
          await load();
        }
      } catch (err) {
        toast.error(err instanceof Error ? err.message : t("common.failed"));
      }
    }
    if (fileRef.current) fileRef.current.value = ""; // allow re-upload of the same file
  }

  const fold = (x: string | null | undefined) => (x ?? "").toLowerCase().normalize("NFKD").replace(/[\u064B-\u065F\u0670]/g, "").replace(/[أإآ]/g, "ا").replace(/ى/g, "ي").replace(/ة/g, "ه");
  const needle = fold(q.trim());
  const shown = passengers.filter(
    (p) =>
      (!routeF || (routeF === "none" ? !p.route_id : p.route_id === routeF)) &&
      (!needle || fold(`${p.name ?? ""} ${p.email ?? ""} ${p.university_id ?? ""} ${p.class_name ?? ""} ${p.parent_phone ?? ""} ${p.student_phone ?? ""} ${p.route_name ?? ""}`).includes(needle)),
  );
  const filtered = !!(needle || routeF);

  return (
    <div>
      <PageHeader
        title={isSchool ? t("nav.students") : t("nav.passengers")}
        meta={<>{loading ? t("common.loading") : `${isSchool ? plural(passengers.length, lang, ["student", "students"], ["طالب واحد", "طالبان", "طلاب", "طالبًا"]) : plural(passengers.length, lang, ["passenger", "passengers"], ["راكب واحد", "راكبان", "ركاب", "راكبًا"])}${isSchool ? "" : (lang === "ar" ? "، " : ". ") + t("pax.subtitle")}`}</>}
        actions={<>{isSchool ? (
            // Fresh student bulk import (current fields; parent email = login).
            <BulkImport templateName="students_template.csv" columns={STUDENT_COLUMNS} sample={STUDENT_SAMPLE} onImport={bulkCreateStudents} onDone={load} />
          ) : (
            <>
              <button onClick={downloadTemplate} className="btn btn-line">{t("pax.downloadTemplate")}</button>
              <button onClick={() => fileRef.current?.click()} className="btn btn-line">{t("pax.upload")}</button>
              <input ref={fileRef} type="file" accept=".csv,text/csv" onChange={handleUpload} className="hidden" />
            </>
          )}
          <button onClick={openCreate} className="btn btn-primary"><Ic n="plus" size={15} />{isSchool ? t("students.new") : t("pax.newPassenger")}</button></>}
      />

      {error && <div className="note note-bad mb-4">{error} <button onClick={load} className="underline hover:text-bad">{t("common.retry")}</button></div>}

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <SearchBox value={q} onChange={(v) => setParam("q", v)} placeholder={isSchool ? tx("Name, class or parent phone", "الاسم أو الفصل أو هاتف ولي الأمر") : tx("Name, email or university ID", "الاسم أو البريد أو الرقم الجامعي")} className="w-72 max-w-full" />
        <select value={routeF} onChange={(e) => setParam("route", e.target.value)} className={"field field-sm !w-auto" + (routeF ? " is-set" : "")} aria-label={t("pax.route")}>
          <option value="">{tx("All routes", "كل المسارات")}</option>
          {routes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          <option value="none">{t("common.notDefined")}</option>
        </select>
        {filtered && (
          <>
            <span className="text-[13px] text-muted tnum">{tx(`${num(shown.length, lang)} of ${num(passengers.length, lang)}`, `${num(shown.length, lang)} من ${num(passengers.length, lang)}`)}</span>
            <button onClick={() => { setParam("q", ""); setParam("route", ""); }} className="link text-[13px]">{tx("Clear", "مسح")}</button>
          </>
        )}
      </div>

      {!loading && shown.length === 0 && !error ? (
        <Empty
          title={filtered ? tx("Nobody matches this search", "لا أحد يطابق هذا البحث") : t("pax.none")}
          action={filtered ? <button onClick={() => { setParam("q", ""); setParam("route", ""); }} className="btn btn-line">{tx("Clear the search", "مسح البحث")}</button> : <button onClick={openCreate} className="btn btn-primary"><Ic n="plus" size={15} />{isSchool ? t("students.new") : t("pax.newPassenger")}</button>}
        />
      ) : (
      <div className="tbl-wrap">
        <table className="tbl min-w-[680px]">
          <thead>
            <tr>
              <th>{t("pax.studentName")}</th>
              <th>{isSchool ? t("students.class") : t("pax.universityId")}</th>
              <th>{t("pax.route")}</th>
              <th className="w-[1%]"><span className="sr-only">{t("common.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {loading && passengers.length === 0 && <SkRows rows={8} cols={[220, 90, 180, 60]} />}
            {shown.map((p) => (
              <tr key={p.id}>
                <td>
                  <span className="main block"><bdi>{p.name}</bdi></span>
                  <span className="sub" dir="ltr">{isSchool ? (p.parent_phone ?? "–") : p.email}</span>
                </td>
                <td className="tnum">{isSchool ? (p.class_name ?? "–") : (p.university_id ?? "–")}</td>
                <td>
                  {p.route_name ? <bdi className="text-body">{p.route_name}</bdi> : <span className="text-muted">{t("common.notDefined")}</span>}
                  {isSchool && p.return_route_name && <span className="sub block">{t("students.returnTitle")}: <bdi>{p.return_route_name}</bdi></span>}
                  {!p.is_active && <span className="ms-2"><StatusBadge status="inactive" /></span>}
                </td>
                <td>
                  <div className="flex items-center justify-end gap-0.5">
                    <button onClick={() => openEdit(p)} title={t("pax.editPassenger")} aria-label={t("pax.editPassenger")} className="btn btn-quiet btn-icon btn-sm"><EditIcon /></button>
                    <button onClick={() => handleDelete(p)} title={t("common.delete")} aria-label={t("common.delete")} className="btn btn-quiet btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"><TrashIcon /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}

      {/* Create */}
      <Modal open={open} onClose={() => setOpen(false)} title={isSchool ? t("students.new") : t("pax.newPassenger")}>
        {created ? (
          <div className="space-y-4">
            {created.parent_created === false ? (
              // School: an existing parent was reused (sibling) — no new login.
              <div className="rounded-lg border border-accent-line bg-accent-soft px-4 py-3 text-sm text-accent">
                <div className="font-semibold text-fg">{t("students.linkedExisting")}</div>
                <div className="mt-2 select-all tnum text-base text-fg">{created.email}</div>
              </div>
            ) : (
              <div className="rounded-lg border border-accent-line bg-accent-soft px-4 py-3 text-sm text-accent">
                <div className="font-semibold text-fg">{t("pax.loginTitle")}</div>
                <p className="mt-1 text-xs text-body">{t("pax.loginNote")}</p>
                <div className="mt-2 select-all tnum text-base text-fg">{created.email}</div>
                <div className="mt-1 text-sm">{t("pax.tempPassword")}: <span className="select-all tnum text-fg">{created.default_password}</span></div>
                <div className="mt-1 text-xs text-warn"><Icon name="warning" className="me-1" />{t("pax.mustChange")}</div>
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button onClick={openCreate} className="btn btn-line"><Ic n="plus" size={15} />{t("pax.newPassenger")}</button>
              <Button type="button" onClick={() => setOpen(false)} className="w-auto px-4">{t("common.done")}</Button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleCreate} className="space-y-3">
            <Input label={`${t("pax.studentName")} *`} value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} required />
            {isSchool ? (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <Input label={`${t("students.parentEmail")} *`} type="email" value={form.parent_email} onChange={(e) => setForm((f) => ({ ...f, parent_email: e.target.value }))} required />
                  <Input label={`${t("students.parentPhone")} *`} value={form.parent_phone} onChange={(e) => setForm((f) => ({ ...f, parent_phone: e.target.value }))} required />
                </div>
                <div className="grid grid-cols-3 gap-3">
                  <Input label={t("students.studentPhone")} value={form.student_phone} onChange={(e) => setForm((f) => ({ ...f, student_phone: e.target.value }))} />
                  <Input label={t("students.grade")} value={form.grade} onChange={(e) => setForm((f) => ({ ...f, grade: e.target.value }))} />
                  <Input label={t("students.class")} value={form.class_name} onChange={(e) => setForm((f) => ({ ...f, class_name: e.target.value }))} />
                </div>
              </>
            ) : (
              <div className="grid grid-cols-2 gap-3">
                <Input label={t("pax.universityId")} value={form.university_id} onChange={(e) => setForm((f) => ({ ...f, university_id: e.target.value }))} />
                <Input label={`${t("common.email")} *`} type="email" value={form.email} onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} required />
              </div>
            )}
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-body">{t("pax.route")} <span className="font-normal text-muted">({t("common.optional")})</span></span>
              {/* Changing the route clears the drop-off stop (it belongs to a route). */}
              <RouteAutocomplete routes={routes} value={form.route_id} onChange={(id) => setForm((f) => ({ ...f, route_id: id, drop_off_stop: "" }))} />
              <span className="mt-1 block text-[12px] text-muted">{t("pax.routeOptionalHint")}</span>
            </label>
            {isSchool && (
              <label className="block">
                <span className="mb-1.5 block text-sm font-medium text-body">{t("students.dropOffStop")}</span>
                <StopSelect routes={routes} routeId={form.route_id} value={form.drop_off_stop} onChange={(v) => setForm((f) => ({ ...f, drop_off_stop: v }))} />
              </label>
            )}
            {isSchool && (
              <ReturnTrip
                routes={routes}
                routeId={form.return_route_id}
                stop={form.return_stop}
                onRoute={(id) => setForm((f) => ({ ...f, return_route_id: id, return_stop: "" }))}
                onStop={(v) => setForm((f) => ({ ...f, return_stop: v }))}
              />
            )}
            {createError && <div className="note note-bad">{createError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setOpen(false)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={creating} className="w-auto px-6">{t("common.create")}</Button>
            </div>
          </form>
        )}
      </Modal>

      {/* Edit */}
      <Modal open={editP !== null} onClose={() => setEditP(null)} title={isSchool ? t("students.edit") : t("pax.editPassenger")}>
        {editP && (
          <div className="space-y-4">
          {!isSchool && <AccountAccess accountId={editP.id} name={editP.name} />}
          <form onSubmit={handleEdit} className="space-y-3">
            <Input label={`${t("pax.studentName")} *`} value={eForm.name} onChange={(e) => setEForm((f) => ({ ...f, name: e.target.value }))} required />
            {isSchool ? (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <Input label={t("students.parentEmail")} type="email" value={eForm.parent_email} onChange={(e) => setEForm((f) => ({ ...f, parent_email: e.target.value }))} />
                  <Input label={t("students.parentPhone")} value={eForm.parent_phone} onChange={(e) => setEForm((f) => ({ ...f, parent_phone: e.target.value }))} />
                </div>
                <div className="grid grid-cols-3 gap-3">
                  <Input label={t("students.studentPhone")} value={eForm.student_phone} onChange={(e) => setEForm((f) => ({ ...f, student_phone: e.target.value }))} />
                  <Input label={t("students.grade")} value={eForm.grade} onChange={(e) => setEForm((f) => ({ ...f, grade: e.target.value }))} />
                  <Input label={t("students.class")} value={eForm.class_name} onChange={(e) => setEForm((f) => ({ ...f, class_name: e.target.value }))} />
                </div>
              </>
            ) : (
              <Input label={t("pax.universityId")} value={eForm.university_id} onChange={(e) => setEForm((f) => ({ ...f, university_id: e.target.value }))} />
            )}
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-body">{t("pax.route")} <span className="font-normal text-muted">({t("common.optional")})</span></span>
              <RouteAutocomplete routes={routes} value={eForm.route_id} onChange={(id) => setEForm((f) => ({ ...f, route_id: id, drop_off_stop: "" }))} />
            </label>
            {isSchool && (
              <label className="block">
                <span className="mb-1.5 block text-sm font-medium text-body">{t("students.dropOffStop")}</span>
                <StopSelect routes={routes} routeId={eForm.route_id} value={eForm.drop_off_stop} onChange={(v) => setEForm((f) => ({ ...f, drop_off_stop: v }))} />
              </label>
            )}
            {isSchool && (
              <ReturnTrip
                routes={routes}
                routeId={eForm.return_route_id}
                stop={eForm.return_stop}
                onRoute={(id) => setEForm((f) => ({ ...f, return_route_id: id, return_stop: "" }))}
                onStop={(v) => setEForm((f) => ({ ...f, return_stop: v }))}
              />
            )}
            <label className="flex items-center gap-2 text-sm text-body">
              <input type="checkbox" checked={eForm.is_active} onChange={(e) => setEForm((f) => ({ ...f, is_active: e.target.checked }))} className="h-4 w-4 " />
              {t("common.active")}
            </label>
            {eError && <div className="note note-bad">{eError}</div>}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setEditP(null)} className="btn btn-line">{t("common.cancel")}</button>
              <Button type="submit" loading={saving} className="w-auto px-6">{t("common.save")}</Button>
            </div>
          </form>
          </div>
        )}
      </Modal>
    </div>
  );
}

// Drop-off stop picker: a plain dropdown of the SELECTED route's stops (by name).
// Disabled until a route is chosen; the stop belongs to that route. If an existing
// value isn't among the route's current stops (e.g. the route was edited), it's
// still shown as an option so the manager can see/keep or replace it.
/** School: the trip home on a different bus (riders app part 2). Optional. */
function ReturnTrip({ routes, routeId, stop, onRoute, onStop }: { routes: ManagerRoute[]; routeId: string; stop: string; onRoute: (id: string) => void; onStop: (v: string) => void }) {
  const { t } = useT();
  return (
    <fieldset className="space-y-2 rounded-lg border border-line px-3 pb-3 pt-2">
      <legend className="px-1 text-sm font-medium text-body">{t("students.returnTitle")} <span className="font-normal text-muted">({t("common.optional")})</span></legend>
      <p className="text-[12px] leading-relaxed text-muted">{t("students.returnHint")}</p>
      <label className="block">
        <span className="mb-1.5 block text-sm text-body">{t("students.returnRoute")}</span>
        <RouteAutocomplete routes={routes} value={routeId} onChange={onRoute} />
      </label>
      {routeId && (
        <>
          <label className="block">
            <span className="mb-1.5 block text-sm text-body">{t("students.returnStop")}</span>
            <StopSelect routes={routes} routeId={routeId} value={stop} onChange={onStop} />
          </label>
          <button type="button" onClick={() => onRoute("")} className="text-[12px] text-muted underline-offset-4 hover:text-fg hover:underline">{t("students.returnClear")}</button>
        </>
      )}
    </fieldset>
  );
}

function StopSelect({ routes, routeId, value, onChange }: { routes: ManagerRoute[]; routeId: string; value: string; onChange: (v: string) => void }) {
  const { t } = useT();
  const route = routes.find((r) => r.id === routeId);
  const stops = [...(route?.stops ?? [])].sort((a, b) => a.stop_order - b.stop_order);
  const names = stops.map((s) => s.name);
  const orphan = value && !names.some((n) => n.toLowerCase() === value.toLowerCase());
  const disabled = !routeId || stops.length === 0;
  return (
    <select
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      className="field disabled:opacity-50"
    >
      <option value="">{!routeId ? t("students.dropOffStopHint") : t("students.dropOffNone")}</option>
      {orphan && <option value={value}>{value}</option>}
      {names.map((n) => (
        <option key={n} value={n}>{n}</option>
      ))}
    </select>
  );
}

// Type-ahead route picker: filters the org's existing routes by the typed text.
function RouteAutocomplete({ routes, value, onChange }: { routes: ManagerRoute[]; value: string; onChange: (id: string) => void }) {
  const { t } = useT();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const selected = routes.find((r) => r.id === value);
  const q = query.trim().toLowerCase();
  const matches = (q ? routes.filter((r) => r.name.toLowerCase().includes(q)) : routes).slice(0, 8);
  return (
    <div className="relative">
      <input
        value={open ? query : selected?.name ?? ""}
        onFocus={() => { setOpen(true); setQuery(selected?.name ?? ""); }}
        onChange={(e) => { setOpen(true); setQuery(e.target.value); }}
        onBlur={() => window.setTimeout(() => setOpen(false), 150)}
        placeholder={t("pax.searchRoute")}
        className="field pe-9"
      />
      {selected && !open && (
        <button
          type="button"
          onClick={() => { onChange(""); setQuery(""); }}
          title={t("pax.clearRoute")}
          aria-label={t("pax.clearRoute")}
          className="absolute end-2 top-1/2 -translate-y-1/2 rounded-md px-1.5 text-muted hover:bg-hover hover:text-fg"
        >
          ✕
        </button>
      )}
      {open && matches.length > 0 && (
        <ul className="absolute z-10 mt-1 max-h-56 w-full overflow-auto rounded-lg border border-line-strong bg-raised shadow-xl">
          {matches.map((r) => (
            <li key={r.id}>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => { onChange(r.id); setQuery(r.name); setOpen(false); }}
                className={"block w-full px-3 py-2 text-start text-sm hover:bg-hover " + (r.id === value ? "text-accent" : "text-fg")}
              >
                {r.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
