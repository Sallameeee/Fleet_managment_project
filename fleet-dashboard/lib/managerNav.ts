// The manager menu (one definition shared by the layout and the redirects of
// retired pages).

import { DEMO_ON } from "@/lib/demo";
import { canAccess, type ManagerProfile } from "@/lib/manager";

// Each nav item: href, translation key, required permission(s), and — for
// TOGGLEABLE features — a `feature` key (or `features`: any one of them).
// Items with no feature are CORE. `schoolOnly` is kept as belt-and-suspenders
// alongside the feature gate (a school feature never surfaces for a university).
//
// Information architecture (Trips programme): five groups in the order a
// manager's day goes — what is happening now, what happened on the trips, the
// fleet itself, the riders, and the settings. Old pages that were merged keep
// working by redirect: Overview → the first page here, History → Trips,
// Logs → Alerts; the trip decision log lives inside each trip (Logs tab).
export type NavDef = { href: string; key: string; perm?: string; anyPerm?: string[]; group: string; schoolOnly?: boolean; demoOnly?: boolean; feature?: string; features?: string[] };
export const TRIPS_ON = process.env.NEXT_PUBLIC_TRIPS !== "0";

export const MANAGER_NAV: NavDef[] = [
  // Today's operations — Today is the managers' landing page.
  { href: "/manager/today", key: "nav.today", perm: "view_tracking", group: "nav.grpToday" },
  { href: "/manager/full-view", key: "nav.liveMap", perm: "view_tracking", group: "nav.grpToday" },
  { href: "/manager/buses-today", key: "nav.busesToday", perm: "view_tracking", group: "nav.grpToday", schoolOnly: true, feature: "buses_today" },
  // Trips & safety
  ...(TRIPS_ON
    ? [{ href: "/manager/trips", key: "nav.trips", perm: "view_tracking", group: "nav.grpTrips" }]
    : [{ href: "/manager/history", key: "nav.history", perm: "view_tracking", group: "nav.grpTrips" }]),
  { href: "/manager/alerts", key: "nav.alerts", anyPerm: ["manage_trips", "view_tracking"], group: "nav.grpTrips", features: ["alerts", "logs"] },
  { href: "/manager/evaluation", key: "nav.evaluation", perm: "view_reports", group: "nav.grpTrips" },
  { href: "/manager/reports", key: "nav.reports", perm: "view_reports", group: "nav.grpTrips" },
  // Fleet
  { href: "/manager/drivers", key: "nav.drivers", perm: "manage_drivers", group: "nav.grpFleet" },
  { href: "/manager/bus-drivers", key: "nav.busDrivers", perm: "manage_drivers", group: "nav.grpFleet", schoolOnly: true, feature: "bus_drivers" },
  { href: "/manager/vehicles", key: "nav.vehicles", perm: "manage_vehicles", group: "nav.grpFleet" },
  { href: "/manager/routes", key: "nav.routes", perm: "manage_routes", group: "nav.grpFleet" },
  { href: "/manager/assignments", key: "nav.schedule", perm: "manage_trips", group: "nav.grpFleet" },
  { href: "/manager/directory", key: "nav.directory", perm: "manage_drivers", group: "nav.grpFleet", schoolOnly: true, feature: "directory" },
  // Riders (School: students & parents)
  { href: "/manager/passengers", key: "nav.passengers", perm: "manage_passengers", group: "nav.grpRiders", feature: "passengers" },
  { href: "/manager/parents", key: "nav.parents", perm: "manage_passengers", group: "nav.grpRiders", schoolOnly: true, feature: "parents_page" },
  { href: "/manager/attendance", key: "nav.attendance", perm: "manage_passengers", group: "nav.grpRiders", schoolOnly: true, feature: "attendance" },
  // Riders app part 2: "won't ride" notices (both modules) and family sharing (School)
  { href: "/manager/absences", key: "nav.absences", perm: "manage_passengers", group: "nav.grpRiders" },
  { href: "/manager/guardians", key: "nav.guardians", perm: "manage_passengers", group: "nav.grpRiders", schoolOnly: true },
  { href: "/manager/change-requests", key: "nav.changeRequests", perm: "manage_passengers", group: "nav.grpRiders", schoolOnly: true, feature: "change_requests" },
  { href: "/manager/profile-requests", key: "nav.profileRequests", perm: "manage_passengers", group: "nav.grpRiders", schoolOnly: true, feature: "profile_requests" },
  { href: "/manager/parent-reports", key: "nav.parentReports", perm: "manage_passengers", group: "nav.grpRiders", feature: "reports" },
  // Settings
  { href: "/manager/notifications", key: "nav.notifications", anyPerm: ["manage_trips", "view_tracking"], group: "nav.grpSettings", feature: "alerts" },
  { href: "/manager/logs/settings", key: "nav.alertSettings", perm: "manage_settings", group: "nav.grpSettings", feature: "alerts" },
  { href: "/manager/settings", key: "nav.settings", perm: "manage_settings", group: "nav.grpSettings" },
  // Demo organisations only (simulated buses)
  ...(DEMO_ON ? [{ href: "/manager/demo", key: "nav.demo", perm: "manage_trips", group: "nav.grpDemo", demoOnly: true }] : []),
];

/** The first menu page this profile may open — where /manager and retired pages land. */
export function firstManagerPage(p: ManagerProfile): string {
  const school = (p.module ?? "university") === "school";
  const en = p.enabled_features;
  const on = (f?: string) => !f || !en || en.includes(f);
  const hit = MANAGER_NAV.find(
    (n) =>
      (!n.perm || canAccess(p, n.perm)) &&
      (!n.anyPerm || n.anyPerm.some((x) => canAccess(p, x))) &&
      (!n.schoolOnly || school) &&
      (!n.demoOnly || !!p.is_demo) &&
      on(n.feature) &&
      (!n.features || n.features.some((f) => on(f))),
  );
  return hit?.href ?? "/manager/settings";
}

