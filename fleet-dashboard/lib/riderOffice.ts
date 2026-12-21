// The office side of the riders app (part 2): "won't ride" notices sent by
// parents (School) and students (University), and the family members a parent
// shared a child with (School). Backend: /rider/admin/absences, /rider/admin/guardians.

import { managerFetch } from "@/lib/manager";

export type AbsenceReason = "sick" | "family" | "travel" | "other";
export type AbsenceSession = "morning" | "afternoon" | "all";

export type OfficeAbsence = {
  id: string;
  student_id: string;
  student: string | null;
  grade: string | null;
  class_name: string | null;
  date: string; // YYYY-MM-DD
  session: AbsenceSession;
  reason: AbsenceReason;
  note: string | null;
  late: boolean;
  by: "parent" | "guardian" | "student" | "office" | null;
  by_name: string | null;
  reporter: string | null;
  stop: string | null;
  route_id: string | null;
  route: string | null;
  route_color: string | null;
  status: "active" | "cancelled";
  created_at: string | null;
  cancelled_at: string | null;
};

export type OfficeAbsences = { from: string; to: string; module: "school" | "university"; ready: boolean; items: OfficeAbsence[] };

export type GuardianPermissions = { absences: boolean; requests: boolean };

export type OfficeGuardian = {
  id: string;
  student_id: string;
  student: string | null;
  grade: string | null;
  class_name: string | null;
  guardian: string | null;
  guardian_email: string | null;
  invited_by: string | null;
  relation: string | null;
  permissions: GuardianPermissions;
  since: string | null;
};

async function fail(res: Response, fallback: string): Promise<Error> {
  try {
    const body = await res.json();
    const d = body?.detail;
    if (typeof d === "string") return new Error(d);
    if (d && typeof d.message === "string") return new Error(d.message);
  } catch {
    /* not JSON */
  }
  return new Error(fallback);
}

export async function listAbsences(from: string, to: string): Promise<OfficeAbsences> {
  const res = await managerFetch(`/rider/admin/absences?from=${from}&to=${to}`);
  if (!res.ok) throw await fail(res, "Failed to load the notices.");
  return (await res.json()) as OfficeAbsences;
}

export async function listGuardians(): Promise<{ ready: boolean; links: OfficeGuardian[] }> {
  const res = await managerFetch("/rider/admin/guardians");
  if (!res.ok) throw await fail(res, "Failed to load family sharing.");
  return (await res.json()) as { ready: boolean; links: OfficeGuardian[] };
}

export async function removeGuardian(id: string): Promise<void> {
  const res = await managerFetch(`/rider/admin/guardians/${id}/remove`, { method: "POST" });
  if (!res.ok) throw await fail(res, "Could not remove the access.");
}

/** Local calendar day as YYYY-MM-DD (the office works in its own time zone). */
export function isoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
