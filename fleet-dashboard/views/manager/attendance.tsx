"use client";

import { useCallback, useEffect, useState } from "react";
import {
  getAttendanceColumns,
  exportAttendance,
  listRoutes,
  listPassengers,
  type AttendanceColumn,
  type ManagerRoute,
  type ManagerPassenger,
  type AttendanceStatusFilter,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { useToast } from "@/lib/toast";
import { Ic, PageHeader } from "@/components/ui";

type Scope = "all" | "student";
type Fmt = "xlsx" | "pdf";

// Last day of a YYYY-MM month.
function monthRange(month: string): { from: string; to: string } | null {
  const m = /^(\d{4})-(\d{2})$/.exec(month);
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const last = new Date(y, mo, 0).getDate();
  return { from: `${month}-01`, to: `${month}-${String(last).padStart(2, "0")}` };
}

// The server names the columns in English; the Arabic page says them in Arabic.
const COL_AR: Record<string, string> = {
  student_name: "الطالب",
  class_name: "الفصل",
  grade: "الصف",
  route_name: "المسار",
  date: "التاريخ",
  session: "الفترة",
  boarded: "ركب",
  drop_off_stop: "محطة النزول",
  time: "الوقت",
  parent_phone: "هاتف ولي الأمر",
  student_phone: "هاتف الطالب",
};

export default function ManagerAttendancePage() {
  const { t, lang } = useT();
  const toast = useToast();

  const [columns, setColumns] = useState<AttendanceColumn[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [routes, setRoutes] = useState<ManagerRoute[]>([]);
  const [students, setStudents] = useState<ManagerPassenger[]>([]);

  const [scope, setScope] = useState<Scope>("all");
  const [routeId, setRouteId] = useState("");
  const [studentId, setStudentId] = useState("");
  const [month, setMonth] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [format, setFormat] = useState<Fmt>("xlsx");
  // Which records the sheet includes — boarded only / not-boarded only / all.
  const [status, setStatus] = useState<AttendanceStatusFilter>("both");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const c = await getAttendanceColumns();
      setColumns(c.columns);
      setSelected(new Set(c.default));
    } catch {
      /* columns stay empty */
    }
    listRoutes().then(setRoutes).catch(() => {});
    listPassengers().then(setStudents).catch(() => {});
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function toggle(key: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  async function doExport() {
    // Keep the manager's chosen column ORDER as defined by the columns list.
    const cols = columns.map((c) => c.key).filter((k) => selected.has(k));
    if (cols.length === 0) {
      toast.error(t("att.columns"));
      return;
    }
    let dateFrom = from || undefined;
    let dateTo = to || undefined;
    if (scope === "student") {
      if (!studentId) {
        toast.error(t("att.pickStudent"));
        return;
      }
      const r = month ? monthRange(month) : null;
      if (r) {
        dateFrom = r.from;
        dateTo = r.to;
      }
    }
    setBusy(true);
    try {
      await exportAttendance({
        format,
        columns: cols,
        route_id: scope === "all" ? routeId || undefined : undefined,
        student_id: scope === "student" ? studentId : undefined,
        date_from: dateFrom,
        date_to: dateTo,
        status,
      });
    } catch (e) {
      toast.error(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  const box = "field";

  return (
    <div className="max-w-3xl">
      <PageHeader title={t("att.title")} meta={t("att.subtitle")} />

      <div className="space-y-6">
        {/* Scope */}
        <div className="seg">
          {(["all", "student"] as Scope[]).map((s) => (
            <button key={s} onClick={() => setScope(s)} aria-pressed={scope === s}>
              {s === "all" ? t("att.scopeAll") : t("att.scopeStudent")}
            </button>
          ))}
        </div>

        {/* Filters */}
        {scope === "all" ? (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block">
              <span className="t-label mb-1.5 block">{t("att.route")}</span>
              <select value={routeId} onChange={(e) => setRouteId(e.target.value)} className={box + " w-full"}>
                <option value="">{t("att.allRoutes")}</option>
                {routes.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
            </label>
            <label className="block">
              <span className="t-label mb-1.5 block">{t("att.from")}</span>
              <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className={box + " w-full"} />
            </label>
            <label className="block">
              <span className="t-label mb-1.5 block">{t("att.to")}</span>
              <input type="date" value={to} onChange={(e) => setTo(e.target.value)} className={box + " w-full"} />
            </label>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="t-label mb-1.5 block">{t("att.student")}</span>
              <select value={studentId} onChange={(e) => setStudentId(e.target.value)} className={box + " w-full"}>
                <option value="">{t("att.pickStudent")}</option>
                {students.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </label>
            <label className="block">
              <span className="t-label mb-1.5 block">{t("att.month")}</span>
              <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} className={box + " w-full"} />
            </label>
          </div>
        )}

        {/* Column picker */}
        <div>
          <span className="t-label mb-2 block">{t("att.columns")}</span>
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            {columns.map((c) => {
              const on = selected.has(c.key);
              return (
                <label key={c.key} className="flex cursor-pointer items-center gap-2 text-[13.5px] text-body">
                  <input type="checkbox" checked={on} onChange={() => toggle(c.key)} className="h-4 w-4 accent-[rgb(var(--accent-solid))]" />
                  {lang === "ar" ? (COL_AR[c.key] ?? c.label) : c.label}
                </label>
              );
            })}
          </div>
        </div>

        {/* Include: present (boarded) / absent (not boarded) / both */}
        <div>
          <span className="t-label mb-2 block">{t("att.include")}</span>
          <div className="seg">
            {(["both", "present", "absent"] as AttendanceStatusFilter[]).map((s) => (
              <button key={s} onClick={() => setStatus(s)} aria-pressed={status === s}>
                {s === "both" ? t("att.incBoth") : s === "present" ? t("att.incPresent") : t("att.incAbsent")}
              </button>
            ))}
          </div>
        </div>

        {/* Format + export */}
        <div className="flex flex-wrap items-end justify-between gap-3 border-t border-line pt-5">
          <label className="block">
            <span className="t-label mb-1.5 block">{t("att.format")}</span>
            <select value={format} onChange={(e) => setFormat(e.target.value as Fmt)} className={box}>
              <option value="xlsx">Excel (.xlsx)</option>
              <option value="pdf">PDF</option>
            </select>
          </label>
          <button onClick={doExport} disabled={busy} className="btn btn-primary"><Ic n="download" size={15} />{busy ? t("common.loading") : t("att.export")}</button>
        </div>
      </div>
    </div>
  );
}
