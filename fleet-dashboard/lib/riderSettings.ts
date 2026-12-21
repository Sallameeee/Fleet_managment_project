// Riders app settings (parents in School, students in University): what an
// organisation lets its riders see and receive. Backend: /rider/admin/settings.

import { managerFetch } from "@/lib/manager";

/** Feature flag (default ON): NEXT_PUBLIC_RIDER_SETTINGS=0 hides the tab. */
export const RIDER_SETTINGS_ON = process.env.NEXT_PUBLIC_RIDER_SETTINGS !== "0";

export type RiderVisibility = "own" | "nearby" | "all";
export type RiderLang = "auto" | "ar" | "en";
export type StudentChoice = "none" | "stop" | "route_and_stop";
export type RiderNotifyKind = "started" | "approaching" | "arrived" | "late" | "attendance" | "cancelled" | "office";

export type RiderSettings = {
  visibility: RiderVisibility;
  show_other_stops: boolean;
  show_supervisor_phone: boolean;
  show_driver_name: boolean;
  show_driver_phone: boolean;
  default_lang: RiderLang;
  student_choice: StudentChoice;
  notify: Record<RiderNotifyKind, boolean>;
  // riders app part 2 (an older server leaves them out)
  absences?: boolean;
  absence_days_ahead?: number;
  absence_late?: boolean;
  sharing?: boolean;
  sharing_max?: number;
};

export type RiderSettingsView = {
  module: "school" | "university";
  settings: RiderSettings;
  defaults: RiderSettings;
  options: {
    visibility: RiderVisibility[];
    default_lang: RiderLang[];
    student_choice: StudentChoice[];
    notify: RiderNotifyKind[];
    nearby_km: number;
    absence_days_ahead?: number[];
    sharing_max?: number[];
  };
  part2_ready?: boolean;
  updated_at: string | null;
  updated_by_name: string | null;
  ready: boolean;
};

async function fail(res: Response, fallback: string): Promise<Error> {
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") return new Error(body.detail);
  } catch {
    /* not JSON */
  }
  return new Error(fallback);
}

export async function getRiderSettings(): Promise<RiderSettingsView> {
  const res = await managerFetch("/rider/admin/settings");
  if (!res.ok) throw await fail(res, "Failed to load the riders app settings.");
  return (await res.json()) as RiderSettingsView;
}

export async function saveRiderSettings(settings: RiderSettings): Promise<RiderSettingsView> {
  const res = await managerFetch("/rider/admin/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(settings),
  });
  if (!res.ok) throw await fail(res, "Could not save the riders app settings.");
  return (await res.json()) as RiderSettingsView;
}
