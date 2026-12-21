// Manager (org-user) API client.
//
// Kept SEPARATE from the super-admin client (lib/api.ts): its own token key, so
// the two login flows never clobber each other. Managers authenticate via the
// existing POST /auth/login with `username@org-slug`.

import {
  API_URL,
  IMPERSONATION_KEY,
  SESSION_KEYS,
  authFetch,
  clearSession,
  fetchMe,
  getSessionToken,
  readKey,
  storeSession,
  writeKey,
} from "./session";

export { SessionError, onSessionState } from "./session";

const SLUG_KEY = "fleet_manager_slug";
const IMP_KEY = IMPERSONATION_KEY;
// The last good /auth/me answer, so a network blip or a server restart never
// blanks the dashboard or bounces anyone to the login page.
const PROFILE_KEY = "fleet_manager_profile";

/** The current access token. Read from storage every time: another tab may
 *  have renewed it. */
export function managerGetToken(): string | null {
  return getSessionToken("manager");
}

export function managerSetToken(token: string): void {
  writeKey(SESSION_KEYS.manager.token, token);
}

/** Sign out (the Sign out button, or a deactivated account). Nothing else calls it. */
export function managerClearToken(): void {
  clearSession("manager");
  writeKey(SLUG_KEY, null);
  writeKey(IMP_KEY, null);
  writeKey(PROFILE_KEY, null);
}

export interface Impersonation {
  org_id: string;
  org_name: string;
  org_slug: string;
  owner_name: string;
  by: string;
}

/** Start an impersonated manager session from a super-admin-issued token. */
export function startImpersonation(token: string, info: Impersonation): void {
  // No refresh token: an impersonated view renews through the super admin's own
  // session (lib/session.ts). Drop any org user's refresh token left in this
  // browser, so it can never renew the wrong account.
  writeKey(SESSION_KEYS.manager.refresh, null);
  writeKey(PROFILE_KEY, null);
  storeSession("manager", token, null);
  writeKey(SLUG_KEY, info.org_slug);
  writeKey(IMP_KEY, JSON.stringify(info));
}

export function getImpersonation(): Impersonation | null {
  const raw = readKey(IMP_KEY);
  try {
    return raw ? (JSON.parse(raw) as Impersonation) : null;
  } catch {
    return null;
  }
}

export function managerLogout(): void {
  managerClearToken();
}

export function getManagerSlug(): string | null {
  return readKey(SLUG_KEY);
}

export type Permissions = Record<string, boolean>;

export interface ManagerProfile {
  id: string;
  name: string;
  username?: string;
  role: string;
  org_id: string;
  module?: string; // 'university' (default) | 'school' — drives feature relabels
  // The org's ENABLED feature keys (core + toggleable). undefined = treat as all-on
  // (backward compat before the flags backend is deployed). Gates nav + pages.
  enabled_features?: string[];
  permissions: Permissions | null;
  // Branding (newer backend): org display name, logo URL (null = initials), phone.
  org_name?: string | null;
  org_logo_url?: string | null;
  org_phone?: string | null;
  // A demo organisation (simulated buses): badge + the Demo page.
  is_demo?: boolean;
}

interface LoginResponse {
  access_token: string;
  refresh_token?: string;
  token_type: string;
  expires_in?: number;
  user: {
    id: string;
    name: string;
    role: string;
    org_id: string;
    permissions: Permissions;
  };
}

async function extractError(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") return data.detail;
  } catch {
    /* non-JSON body */
  }
  return fallback;
}

/** Authenticate an org user. Combines username + slug into `username@org-slug`. */
export async function managerLogin(username: string, slug: string, password: string) {
  const cleanSlug = slug.trim().toLowerCase();
  const login = `${username.trim()}@${cleanSlug}`;
  const res = await fetch(`${API_URL}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ login, password }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Login failed. Check your credentials."));
  const data = (await res.json()) as LoginResponse;
  writeKey(IMP_KEY, null); // a real sign-in ends any impersonated view
  // Another person's cached profile must never be shown for this account.
  if (cachedManagerProfile()?.id !== data.user?.id) writeKey(PROFILE_KEY, null);
  storeSession("manager", data.access_token, data.refresh_token);
  writeKey(SLUG_KEY, cleanSlug);
  return data.user;
}

/** fetch() with the MANAGER Bearer token. A 401 renews silently (shared with
 *  every other tab, see lib/session.ts) and retries once. Never signs out. */
export function managerFetch(path: string, options: RequestInit = {}): Promise<Response> {
  return authFetch("manager", path, options);
}

export interface OrgBranding {
  org_name: string | null;
  org_logo_url: string | null;
  org_phone: string | null;
}

/** Upload / replace the signed-in manager's org logo (base64 data URL). */
export async function uploadMyLogo(dataBase64: string, filename: string): Promise<OrgBranding> {
  const res = await managerFetch("/branding/logo", { method: "PUT", body: JSON.stringify({ data_base64: dataBase64, filename }) });
  if (!res.ok) throw new Error(await extractError(res, "Could not save the logo."));
  return (await res.json()) as OrgBranding;
}

export async function removeMyLogo(): Promise<OrgBranding> {
  const res = await managerFetch("/branding/logo", { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Could not remove the logo."));
  return (await res.json()) as OrgBranding;
}

/** GET /auth/me. Throws a SessionError whose `reason` says what to do:
 *  "forbidden" (deactivated) is the only one that may sign out; "auth" asks for
 *  the password again; "network" / "server" keep the cached profile and retry. */
export async function managerMe(): Promise<ManagerProfile> {
  const p = await fetchMe<ManagerProfile>("manager", "/auth/me");
  writeKey(PROFILE_KEY, JSON.stringify(p));
  return p;
}

/** The last profile /auth/me returned in this browser (null if none). */
export function cachedManagerProfile(): ManagerProfile | null {
  try {
    return JSON.parse(readKey(PROFILE_KEY) || "null") as ManagerProfile | null;
  } catch {
    return null;
  }
}

/**
 * Permission gate for the UI. Mirrors the backend's require_permission: an owner
 * always passes; otherwise the permissions map must have the flag set true.
 */
export function canAccess(
  profile: Pick<ManagerProfile, "role" | "permissions">,
  perm: string,
): boolean {
  return profile.role === "owner" || profile.permissions?.[perm] === true;
}

/** Public per-vehicle passenger tracking URL — the dashboard's own public map
 * page (app/track/[token]), which reads the backend's unauthenticated
 * GET /track/{token} JSON. The backend URL was previously handed out here, so
 * the "link" opened raw JSON instead of a map. */
export function trackingUrl(shareToken: string): string {
  const origin =
    process.env.NEXT_PUBLIC_DASHBOARD_URL ??
    (typeof window !== "undefined" ? window.location.origin : "");
  return `${origin}/track/${shareToken}`;
}

// --- Drivers -----------------------------------------------------------------

export interface ManagerDriver {
  id: string;
  name: string;
  username: string;
  phone?: string | null;
  is_active: boolean;
  created_at?: string;
  online: boolean;
  current_vehicle: string | null;
  license_number?: string | null;
  license_start_date?: string | null;
  license_expiry_date?: string | null;
  /** SCHOOL supervisors use this instead of a driving licence. */
  national_id?: string | null;
  /** Latest phone readiness check from the driver app (migration 051). */
  readiness?: ReadinessSummary;
}

export type ReadinessState = "ready" | "warnings" | "not_ready" | "stale" | "never";

export interface ReadinessSummary {
  state: ReadinessState;
  checked_at?: string | null;
  ready?: boolean;
  blocking_count?: number;
  warning_count?: number;
  app_version?: string | null;
  app_build?: number | null;
  outdated?: boolean;
  phone_model?: string | null;
}

export interface ReadinessItem {
  key: string;
  status: "ok" | "fix" | "warn" | "confirmed" | "unknown" | "skipped";
  blocking: boolean;
  detail?: string;
}

export interface DriverReadiness {
  driver_id: string;
  readiness: {
    checked_at: string;
    ready: boolean;
    blocking_count: number;
    warning_count: number;
    items: ReadinessItem[];
    context: "pre_trip" | "menu" | "trip" | "launch";
    manufacturer: string | null;
    phone_model: string | null;
    android_version: string | null;
    sdk_int: number | null;
    app_version: string | null;
    app_build: number | null;
  } | null;
  summary: ReadinessSummary;
  latest_release: { build_number: number; version: string } | null;
}

export async function getDriverReadiness(driverId: string): Promise<DriverReadiness> {
  const res = await managerFetch(`/drivers/${driverId}/readiness`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load the phone check."));
  return (await res.json()) as DriverReadiness;
}

export async function listDrivers(): Promise<ManagerDriver[]> {
  const res = await managerFetch("/drivers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load drivers."));
  return (await res.json()).drivers as ManagerDriver[];
}

export interface CreateDriverInput {
  name: string;
  username: string;
  password: string;
  phone?: string;
  email?: string;
  license_number?: string;
  license_start_date?: string;
  license_expiry_date?: string;
  national_id?: string;
}

export interface DriverCreateResult {
  id: string;
  name: string;
  username: string;
  login_email: string;
  role: string;
}

export async function createDriver(input: CreateDriverInput): Promise<DriverCreateResult> {
  const res = await managerFetch("/drivers", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create driver."));
  return (await res.json()) as DriverCreateResult;
}

export interface UpdateDriverInput {
  name?: string;
  phone?: string | null;
  is_active?: boolean;
  license_number?: string | null;
  license_start_date?: string | null;
  license_expiry_date?: string | null;
  national_id?: string | null;
}

export async function updateDriver(id: string, input: UpdateDriverInput): Promise<void> {
  const res = await managerFetch(`/drivers/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update driver."));
}

export async function deleteDriver(id: string): Promise<void> {
  const res = await managerFetch(`/drivers/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete driver."));
}

// --- Vehicles ----------------------------------------------------------------

export interface ManagerVehicle {
  id: string;
  bus_number: string;
  plate_number: string | null;
  capacity?: number | null;
  share_token: string;
  is_active: boolean;
  created_at?: string;
}

export async function listVehicles(): Promise<ManagerVehicle[]> {
  const res = await managerFetch("/vehicles");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load vehicles."));
  return (await res.json()).vehicles as ManagerVehicle[];
}

export interface CreateVehicleInput {
  bus_number: string;
  plate_number?: string;
  capacity?: number | null;
}

export async function createVehicle(input: CreateVehicleInput): Promise<ManagerVehicle> {
  const res = await managerFetch("/vehicles", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create vehicle."));
  return (await res.json()) as ManagerVehicle;
}

export interface UpdateVehicleInput {
  bus_number?: string;
  plate_number?: string | null;
  capacity?: number | null;
  is_active?: boolean;
}

export async function updateVehicle(id: string, input: UpdateVehicleInput): Promise<ManagerVehicle> {
  const res = await managerFetch(`/vehicles/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update vehicle."));
  return (await res.json()) as ManagerVehicle;
}

export async function deleteVehicle(id: string): Promise<void> {
  const res = await managerFetch(`/vehicles/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete vehicle."));
}

// --- Bus drivers (School module — data-only entities, no login) --------------

export interface BusDriver {
  id: string;
  name: string;
  phone: string | null;
  license_number: string | null;
  license_start_date: string | null;
  license_end_date: string | null;
  created_at?: string;
}

export interface BusDriverInput {
  name: string;
  phone?: string | null;
  license_number?: string | null;
  license_start_date?: string | null;
  license_end_date?: string | null;
}

export async function listBusDrivers(): Promise<BusDriver[]> {
  const res = await managerFetch("/bus-drivers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load bus drivers."));
  return (await res.json()).bus_drivers as BusDriver[];
}

export async function createBusDriver(input: BusDriverInput): Promise<BusDriver> {
  const res = await managerFetch("/bus-drivers", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create bus driver."));
  return (await res.json()) as BusDriver;
}

export async function updateBusDriver(id: string, input: BusDriverInput): Promise<BusDriver> {
  const res = await managerFetch(`/bus-drivers/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update bus driver."));
  return (await res.json()) as BusDriver;
}

export async function deleteBusDriver(id: string): Promise<void> {
  const res = await managerFetch(`/bus-drivers/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete bus driver."));
}

// --- Dashboard summary -------------------------------------------------------

export interface DriverCounts {
  total: number;
  online: number;
  offline: number;
  working_now: number;
}

export interface TopDriver {
  driver_id: string;
  name: string | null;
  actual_km: number;
  trips: number;
  score: number | null;
}

export interface AlertFeedItem {
  id: string;
  type: string;
  detail: string | null;
  detail_ar?: string | null; // Arabic message for trip-lifecycle log points
  occurred_at: string | null;
  is_read: boolean;
  driver_name: string | null;
}

export interface DashboardSummary {
  drivers: DriverCounts;
  top_driver: TopDriver | null;
  alerts: AlertFeedItem[];
}

export async function getDashboardSummary(): Promise<DashboardSummary> {
  const res = await managerFetch("/dashboard/summary");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load dashboard."));
  return (await res.json()) as DashboardSummary;
}

// --- Routes ------------------------------------------------------------------

export interface RouteStop {
  id?: string;
  name: string;
  lat: number;
  lng: number;
  stop_order: number;
  dwell_minutes: number;
  arrival_time?: string | null; // "HH:MM"
}

/** A pass-through point: only shapes the route line (never a stop). */
export interface RouteWaypoint {
  id: string;
  name?: string | null;
  lat: number;
  lng: number;
  after_stop_order: number;
  seq: number;
}

/** One point of a route in order — a stop or a pass-through point (Task 3). */
export interface RoutePoint {
  id?: string;
  kind: "stop" | "waypoint";
  name?: string | null;
  lat: number;
  lng: number;
  stop_order?: number;
  dwell_minutes?: number | null;
  arrival_time?: string | null;
  /** waypoint only: the stop data set aside, restored if it becomes a stop again */
  aside?: { dwell_minutes?: number | null; arrival_time?: string | null };
}

export interface RouteUsage {
  upcoming_runs: number;
  start_times: string[];
  active_trips: number;
}

export interface ManagerRoute {
  id: string;
  name: string;
  total_km: number | null;
  est_minutes: number | null;
  start_time?: string | null;
  color?: string | null;
  geometry?: { type: "LineString"; coordinates: [number, number][] } | null;
  is_active: boolean;
  created_at?: string;
  updated_at?: string | null;
  stops: RouteStop[];
  waypoints?: RouteWaypoint[];
  points?: RoutePoint[];
  usage?: RouteUsage | null;
}

export async function listRoutes(): Promise<ManagerRoute[]> {
  const res = await managerFetch("/routes");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load routes."));
  return (await res.json()).routes as ManagerRoute[];
}

export interface CreateRouteInput {
  name: string;
  total_km?: number;
  est_minutes?: number;
  start_time?: string; // "HH:MM" — departure of the first stop
  color?: string; // hex line color
  stops: RouteStop[];
  /** Ordered stops AND pass-through points (newer backend); `stops` is then ignored. */
  points?: RoutePoint[];
  // GeoJSON LineString of the road-following path (from Mapbox Directions).
  geometry?: { type: "LineString"; coordinates: [number, number][] };
}

/** What this route's real trips took between consecutive stops (trusted buckets). */
export interface LearnedTimes {
  route_id: string;
  trips_learned: number;
  stretches: { from_stop_id: string; to_stop_id: string; median_s: number; p75_s: number; n: number; trips?: number; level: string }[];
  dwell: { stop_id: string; median_s: number; n: number }[];
}

export async function getLearnedTimes(routeId: string, start?: string): Promise<LearnedTimes | null> {
  try {
    const q = start ? `?start=${encodeURIComponent(start)}` : "";
    const res = await managerFetch(`/routes/${routeId}/learned-times${q}`);
    if (!res.ok) return null;
    return (await res.json()) as LearnedTimes;
  } catch {
    return null;
  }
}

export interface OnTimeStop {
  stop_id: string;
  name: string;
  stop_order: number;
  first: boolean;
  scheduled: string | null;
  n: number;
  on_time: number;
  early: number;
  late: number;
  median_delta_min: number | null;
  suggest: string | null;
}

export interface OnTimeReport {
  route_id: string;
  days: number;
  trips: number;
  window: { early_min: number; late_min: number };
  on_time_pct: number | null;
  stops: OnTimeStop[];
}

export async function getRouteOnTime(routeId: string, days = 30): Promise<OnTimeReport | null> {
  try {
    const res = await managerFetch(`/routes/${routeId}/on-time?days=${days}`);
    if (!res.ok) return null;
    return (await res.json()) as OnTimeReport;
  } catch {
    return null;
  }
}

export async function createRoute(input: CreateRouteInput): Promise<ManagerRoute> {
  const res = await managerFetch("/routes", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create route."));
  return (await res.json()) as ManagerRoute;
}

export async function updateRoute(id: string, input: CreateRouteInput): Promise<ManagerRoute> {
  const res = await managerFetch(`/routes/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update route."));
  return (await res.json()) as ManagerRoute;
}

export async function deleteRoute(id: string): Promise<void> {
  const res = await managerFetch(`/routes/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete route."));
}

// --- Assignments -------------------------------------------------------------

export interface ManagerAssignment {
  id: string;
  trip_date: string;
  shift_label: string | null;
  start_time: string | null;
  end_time: string | null;
  driver_id: string;
  driver_name: string | null;
  route_id: string;
  route_name: string | null;
  vehicle_id: string;
  vehicle_bus_number: string | null;
  bus_driver_id?: string | null; // school module: linked bus_drivers row
  bus_driver_name?: string | null; // enriched from bus_drivers
  bus_driver_phone?: string | null;
  created_at?: string;
}

export async function listAssignments(date?: string): Promise<ManagerAssignment[]> {
  const q = date ? `?date=${encodeURIComponent(date)}` : "";
  const res = await managerFetch(`/assignments${q}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load assignments."));
  return (await res.json()).assignments as ManagerAssignment[];
}

export interface CreateAssignmentInput {
  driver_id: string;
  route_id: string;
  vehicle_id: string;
  trip_date: string;
  shift_label?: string;
  start_time?: string;
  end_time?: string;
  bus_driver_id?: string | null;
}

// Structured 409 payload from the backend when a driver/vehicle is double-booked.
export interface AssignmentConflict {
  code: "conflict";
  resource: "driver" | "vehicle";
  name: string | null;
  route_name: string | null;
  start: string;
  end: string;
}

export class AssignmentConflictError extends Error {
  conflict: AssignmentConflict;
  constructor(conflict: AssignmentConflict) {
    super("assignment conflict");
    this.name = "AssignmentConflictError";
    this.conflict = conflict;
  }
}

// Throw a structured conflict on 409, otherwise a plain Error.
async function throwAssignmentError(res: Response, fallback: string): Promise<never> {
  if (res.status === 409) {
    try {
      const data = await res.clone().json();
      const d = data?.detail;
      if (d && typeof d === "object" && d.code === "conflict") {
        throw new AssignmentConflictError(d as AssignmentConflict);
      }
    } catch (e) {
      if (e instanceof AssignmentConflictError) throw e;
    }
  }
  throw new Error(await extractError(res, fallback));
}

export async function createAssignment(input: CreateAssignmentInput): Promise<ManagerAssignment> {
  const res = await managerFetch("/assignments", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) await throwAssignmentError(res, "Failed to create assignment.");
  return (await res.json()) as ManagerAssignment;
}

export async function updateAssignment(
  id: string,
  input: CreateAssignmentInput,
): Promise<ManagerAssignment> {
  const res = await managerFetch(`/assignments/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) await throwAssignmentError(res, "Failed to update assignment.");
  return (await res.json()) as ManagerAssignment;
}

export async function deleteAssignment(id: string): Promise<void> {
  const res = await managerFetch(`/assignments/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete assignment."));
}

// --- Alerts ------------------------------------------------------------------

export interface ManagerAlert {
  id: string;
  type: string;
  type_label?: string | null; // human label from the backend catalog (every alert type)
  type_label_ar?: string | null;
  meta?: Record<string, unknown> | null; // episode / end reason / limit source
  detail: string | null;
  detail_ar?: string | null; // Arabic message for trip-lifecycle log points
  lat: number | null;
  lng: number | null;
  occurred_at: string | null;
  is_read: boolean;
  driver_name: string | null;
  route_name: string | null;
  vehicle_bus_number: string | null;
}

export interface AlertFilters {
  type?: string;
  is_read?: boolean;
  date?: string;
}

export async function listAlerts(filters: AlertFilters = {}): Promise<ManagerAlert[]> {
  const p = new URLSearchParams();
  if (filters.type) p.set("type", filters.type);
  if (filters.is_read !== undefined) p.set("is_read", String(filters.is_read));
  if (filters.date) p.set("date", filters.date);
  const qs = p.toString();
  const res = await managerFetch(`/alerts${qs ? `?${qs}` : ""}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load alerts."));
  return (await res.json()).alerts as ManagerAlert[];
}

/** Sidebar badge: events that need attention (yellow + red, unread). Green
 * events are recorded only and never counted. */
export async function getUnreadAlertCount(): Promise<number> {
  const p = await getEventPulse();
  return p ? p.unread : 0;
}

export async function markAlertRead(id: string, isRead = true): Promise<void> {
  const res = await managerFetch(`/alerts/${id}`, {
    method: "PATCH",
    body: JSON.stringify({ is_read: isRead }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update alert."));
}

/** Mark every unread alert in the org as read; returns how many were updated. */
export async function markAllAlertsRead(): Promise<number> {
  const res = await managerFetch("/alerts/mark-all-read", { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to mark all as read."));
  return (await res.json()).updated ?? 0;
}

// --- Events (alerts Task 2: one event per real occurrence, with a severity) ---

export type Severity = "green" | "yellow" | "red";

export interface AlertEvent {
  id: string;
  type: string;
  type_label?: string | null;
  type_label_ar?: string | null;
  kind: "episode" | "instant";
  severity: Severity;
  status: "ongoing" | "ended";
  started_at: string;
  ended_at: string | null;
  duration_s: number | null;
  peak_value: number | null;
  value_unit: string | null;
  limit_value: number | null;
  limit_source: string | null;
  message_en: string | null;
  message_ar: string | null;
  metrics?: Record<string, unknown> | null;
  is_read: boolean;
  notified_at: string | null;
  escalation_count?: number;
  trip_id: string | null;
  trip_no?: number | null;
  trip_code?: string | null;
  driver_name: string | null;
  route_name: string | null;
  vehicle_bus_number: string | null;
  lat: number | null;
  lng: number | null;
}

export interface EventFilters {
  type?: string;
  is_read?: boolean;
  date?: string;
  severity?: string;
  status?: string;
  sort?: "newest" | "oldest" | "severity" | "longest";
}

export async function listEvents(filters: EventFilters = {}): Promise<AlertEvent[]> {
  const p = new URLSearchParams();
  if (filters.type) p.set("type", filters.type);
  if (filters.is_read !== undefined) p.set("is_read", String(filters.is_read));
  if (filters.date) p.set("date", filters.date);
  if (filters.severity) p.set("severity", filters.severity);
  if (filters.status) p.set("status", filters.status);
  if (filters.sort) p.set("sort", filters.sort);
  p.set("limit", "300");
  const res = await managerFetch(`/events?${p.toString()}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load alerts."));
  return (await res.json()).events as AlertEvent[];
}

export interface PulseItem {
  id: string;
  type: string;
  type_label: string;
  type_label_ar: string;
  severity: Severity;
  status: "ongoing" | "ended";
  message_en: string | null;
  message_ar: string | null;
  notified_at: string;
  sound: boolean;
  trip_id?: string | null;
  trip_code?: string | null;
}

export interface EventPulse {
  policy: boolean;
  chime: boolean;
  unread: number;
  unread_red: number;
  unread_yellow: number;
  ongoing: number;
  ongoing_red: number;
  latest: PulseItem[];
  server_now: string;
}

/** Header pulse: unread counts by level + red events notified since `since`. */
export async function getEventPulse(since?: string): Promise<EventPulse | null> {
  const res = await managerFetch(`/events/pulse${since ? `?since=${encodeURIComponent(since)}` : ""}`);
  if (!res.ok) return null;
  return (await res.json()) as EventPulse;
}

export async function markEventRead(id: string, isRead = true): Promise<void> {
  const res = await managerFetch(`/events/${id}`, { method: "PATCH", body: JSON.stringify({ is_read: isRead }) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update alert."));
}

export async function markAllEventsRead(): Promise<number> {
  const res = await managerFetch("/events/mark-all-read", { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to mark all as read."));
  return (await res.json()).updated ?? 0;
}

// Importance levels (Edit Logs): when an event is yellow / red.
export interface SeverityLevel {
  value: number | null;
  minutes: number | null;
}

export interface SeverityMeasure {
  key: "value" | "minutes";
  label: string;
  label_ar: string;
  min: number;
  max: number;
}

export interface SeverityType {
  type: string;
  label: string;
  label_ar: string;
  measures: SeverityMeasure[];
  yellow: SeverityLevel;
  red: SeverityLevel;
  default_yellow: SeverityLevel;
  default_red: SeverityLevel;
  explicit: boolean;
  /** Speeding: the bus top speed and the stricter numbers on low-limit roads (newer backend). */
  extra?: SeverityExtra[];
  /** Recalibrated rules: duration lifts one level only (newer backend). */
  graded?: boolean;
}

export interface SeverityExtra {
  key: string;
  label: string;
  label_ar: string;
  min: number;
  max: number;
  value: number | null;
  default: number;
}

export interface ScheduleWindow {
  early_min: number;
  late_min: number;
  default_early_min: number;
  default_late_min: number;
  bounds: Record<string, [number, number]>;
}

export interface SeveritySettings {
  policy_enabled: boolean;
  types: SeverityType[];
  /** When a bus counts as early / on time / late (Task 3; newer backend). */
  schedule?: ScheduleWindow;
}

export async function getSeveritySettings(): Promise<SeveritySettings> {
  const res = await managerFetch("/log-settings/severity");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load settings."));
  return (await res.json()) as SeveritySettings;
}

export async function patchSeveritySettings(body: Record<string, unknown>): Promise<SeveritySettings> {
  const res = await managerFetch("/log-settings/severity", { method: "PATCH", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save."));
  return (await res.json()) as SeveritySettings;
}

// --- Alert rules -------------------------------------------------------------

export interface AlertRule {
  id: string;
  name: string;
  type: string;
  threshold: number | null;
  target_kind: "all" | "vehicles" | "drivers";
  target_ids: string[] | null;
  notify_panel: boolean;
  notify_email: boolean;
  notify_push: boolean;
  is_active: boolean;
  created_at?: string;
}

export async function listAlertRules(): Promise<AlertRule[]> {
  const res = await managerFetch("/alert-rules");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load alert rules."));
  return (await res.json()).alert_rules as AlertRule[];
}

export interface CreateAlertRuleInput {
  name: string;
  type: string;
  threshold?: number | null;
  target_kind: "all" | "vehicles" | "drivers";
  target_ids?: string[] | null;
  notify_panel: boolean;
  notify_email: boolean;
  notify_push: boolean;
  is_active: boolean;
}

export async function createAlertRule(input: CreateAlertRuleInput): Promise<AlertRule> {
  const res = await managerFetch("/alert-rules", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create alert rule."));
  return (await res.json()) as AlertRule;
}

export async function updateAlertRule(
  id: string,
  patch: Partial<CreateAlertRuleInput>,
): Promise<AlertRule> {
  const res = await managerFetch(`/alert-rules/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update alert rule."));
  return (await res.json()) as AlertRule;
}

export async function deleteAlertRule(id: string): Promise<void> {
  const res = await managerFetch(`/alert-rules/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete alert rule."));
}

// --- Reports -----------------------------------------------------------------

export interface ReportParams {
  types: string[];
  period?: string;
  date_from?: string;
  date_to?: string;
  vehicle_id?: string;
  driver_id?: string;
}

export interface ReportResponse {
  org: { id: string; name: string };
  period: { from: string; to: string; preset: string };
  sections: {
    drivers?: Array<{
      driver_id: string;
      driver_name: string | null;
      trips: number;
      actual_km: number;
      planned_km: number;
      difference_km: number;
      alerts: Record<string, number>;
    }>;
    trips?: Array<{
      trip_id: string;
      driver_name: string | null;
      route_name: string | null;
      vehicle_bus_number: string | null;
      started_at: string | null;
      ended_at: string | null;
      status: string;
      planned_km: number | null;
      actual_km: number;
      difference_km: number;
    }>;
    kilometers?: {
      by_vehicle: Array<{ vehicle_bus_number: string | null; planned_km: number; actual_km: number; difference_km: number }>;
      by_driver: Array<{ driver_name: string | null; planned_km: number; actual_km: number; difference_km: number }>;
    };
    speed?: Array<{
      driver_name: string | null;
      max_speed: number | null;
      avg_speed: number | null;
      speeding_alerts: number;
    }>;
  };
}

function reportQuery(params: ReportParams): string {
  const p = new URLSearchParams();
  p.set("types", params.types.join(","));
  if (params.period) p.set("period", params.period);
  if (params.date_from) p.set("date_from", params.date_from);
  if (params.date_to) p.set("date_to", params.date_to);
  if (params.vehicle_id) p.set("vehicle_id", params.vehicle_id);
  if (params.driver_id) p.set("driver_id", params.driver_id);
  return p.toString();
}

export async function getReport(params: ReportParams): Promise<ReportResponse> {
  const res = await managerFetch(`/reports?${reportQuery(params)}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to generate report."));
  return (await res.json()) as ReportResponse;
}

/** Fetch the PDF (with auth) and trigger a browser download. */
export async function downloadReportPdf(params: ReportParams): Promise<void> {
  const res = await managerFetch(`/reports/pdf?${reportQuery(params)}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to download PDF."));
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `report_${params.period ?? "custom"}.pdf`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// --- Report schedules (sent by the backend's report_mailer) -----------------

export interface ReportSchedule {
  id: string;
  name: string | null;
  frequency: "daily" | "weekly" | "monthly";
  subject_kind: "all" | "vehicle" | "driver";
  subject_id: string | null;
  types: string; // comma list
  period: string;
  email: string;
  is_active: boolean;
  created_at?: string;
  last_sent_at?: string | null;
  /** "sent" | "failed" | "pending" | "skipped" | "not_configured" … (report_deliveries) */
  last_status?: string | null;
}

/** Can scheduled reports go out? (EMAIL_API_KEY + EMAIL_FROM on the backend) */
export interface ReportEmailStatus {
  enabled: boolean;
  configured: boolean;
  provider: string | null;
}

export interface CreateScheduleInput {
  name?: string;
  frequency: "daily" | "weekly" | "monthly";
  subject_kind: "all" | "vehicle" | "driver";
  subject_id?: string | null;
  types: string[];
  period: string;
  email: string;
}

export async function listReportSchedules(): Promise<ReportSchedule[]> {
  const res = await managerFetch("/report-schedules");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load schedules."));
  return (await res.json()).schedules as ReportSchedule[];
}

export async function getReportSchedules(): Promise<{ schedules: ReportSchedule[]; email: ReportEmailStatus | null }> {
  const res = await managerFetch("/report-schedules");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load schedules."));
  const j = await res.json();
  return { schedules: j.schedules as ReportSchedule[], email: (j.email ?? null) as ReportEmailStatus | null };
}

export async function sendReportNow(id: string): Promise<{ status: string | null; error: string | null; sent_at: string | null }> {
  const res = await managerFetch(`/report-schedules/${id}/send-now`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to send the report."));
  return await res.json();
}

export async function createReportSchedule(input: CreateScheduleInput): Promise<ReportSchedule> {
  const res = await managerFetch("/report-schedules", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create schedule."));
  return (await res.json()) as ReportSchedule;
}

export async function deleteReportSchedule(id: string): Promise<void> {
  const res = await managerFetch(`/report-schedules/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete schedule."));
}

// --- Staff users (managers / dispatchers / viewers) --------------------------

// Org staff permission flags (mirrors the backend PERMISSION_KEYS).
export const MANAGER_PERMISSIONS = [
  "manage_users",
  "manage_drivers",
  "manage_vehicles",
  "manage_devices",
  "manage_routes",
  "manage_trips",
  "manage_passengers",
  "view_tracking",
  "view_reports",
] as const;

export type StaffRole = "manager" | "dispatcher" | "viewer";

export interface ManagerUser {
  id: string;
  name: string;
  username: string;
  role: StaffRole;
  permissions: Record<string, boolean> | null;
  is_active: boolean;
  created_at?: string;
}

export async function listUsers(): Promise<ManagerUser[]> {
  const res = await managerFetch("/users");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load users."));
  return (await res.json()).users as ManagerUser[];
}

export interface CreateUserInput {
  name: string;
  username: string;
  password: string;
  role: StaffRole;
  phone?: string;
  permissions?: Record<string, boolean>;
}

export async function createUser(input: CreateUserInput): Promise<ManagerUser> {
  const res = await managerFetch("/users", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create user."));
  return (await res.json()) as ManagerUser;
}

export interface UpdateUserInput {
  name?: string;
  role?: StaffRole;
  is_active?: boolean;
  permissions?: Record<string, boolean>;
}

export async function updateUser(id: string, input: UpdateUserInput): Promise<ManagerUser> {
  const res = await managerFetch(`/users/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update user."));
  return (await res.json()) as ManagerUser;
}

// --- Live tracking (Full View) ----------------------------------------------

export interface LiveDriver {
  driver_id: string;
  name: string | null;
  vehicle_bus_number: string | null;
  route_name: string | null;
  position: { lat: number; lng: number; recorded_at: string } | null;
  online: boolean;
}

export async function getLiveDrivers(): Promise<LiveDriver[]> {
  const res = await managerFetch("/live/drivers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load live drivers."));
  return (await res.json()).drivers as LiveDriver[];
}

// Last-known positions for ALL drivers with recent activity (online + dimmed).
export interface DriverPosition {
  driver_id: string;
  name: string | null;
  vehicle_bus_number: string | null;
  route_id: string | null;
  route_name: string | null;
  assignment_window: string | null; // "08:00–10:00" of the current assignment
  assignment_count: number; // assignments scheduled today
  position: { lat: number; lng: number; recorded_at: string } | null;
  /** App alive on an active trip (online OR online_no_gps). */
  online: boolean;
  /** online | online_no_gps | offline — backend live_status (absent on old backends). */
  live_state?: "online" | "online_no_gps" | "offline";
  gps_fresh?: boolean;
  live_reason?: string | null;
  on_trip: boolean;
  last_ended_at: string | null;
  // Trip-lifecycle signals (migration 046; null before it)
  connection_lost_at?: string | null;
  last_battery?: number | null;
  last_net_state?: string | null;
  end_reason?: string | null;
  // Motion and the trip behind the position (absent on an older backend).
  trip_id?: string | null;
  speed_kmh?: number | null;
  heading?: number | null;
}

export async function getDriverPositions(): Promise<DriverPosition[]> {
  const res = await managerFetch("/live/positions");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load driver positions."));
  return (await res.json()).drivers as DriverPosition[];
}

// --- Org centers (university / hubs) -----------------------------------------

export interface OrgCenter {
  id: string;
  name: string;
  lat: number;
  lng: number;
  is_primary: boolean;
  created_at?: string;
}

export interface CenterInput {
  name: string;
  lat: number;
  lng: number;
  is_primary?: boolean;
}

export async function listCenters(): Promise<OrgCenter[]> {
  const res = await managerFetch("/centers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load centers."));
  return (await res.json()).centers as OrgCenter[];
}

export async function createCenter(input: CenterInput): Promise<OrgCenter> {
  const res = await managerFetch("/centers", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create center."));
  return (await res.json()) as OrgCenter;
}

export async function updateCenter(id: string, input: Partial<CenterInput>): Promise<OrgCenter> {
  const res = await managerFetch(`/centers/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update center."));
  return (await res.json()) as OrgCenter;
}

export async function deleteCenter(id: string): Promise<void> {
  const res = await managerFetch(`/centers/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete center."));
}

// --- Passengers (students) ---------------------------------------------------

export interface ManagerPassenger {
  id: string;
  name: string | null;
  email: string | null;
  is_active: boolean;
  university_id: string | null;
  route_id: string | null;
  route_name: string | null;
  // School module (students):
  parent_phone?: string | null;
  parent_email?: string | null;
  student_phone?: string | null;
  grade?: string | null;
  class_name?: string | null;
  drop_off_stop?: string | null; // stop name on the assigned route
  // School: the trip home on another bus (riders app part 2; empty = same route both ways)
  return_route_id?: string | null;
  return_route_name?: string | null;
  return_stop?: string | null;
}

export interface CreatePassengerInput {
  name: string;
  email: string;
  university_id?: string;
  route_id?: string; // optional: omit/empty = no route yet ("Not defined")
  // School module (students):
  parent_phone?: string;
  parent_email?: string;
  student_phone?: string;
  grade?: string;
  class_name?: string;
  drop_off_stop?: string;
  return_route_id?: string;
  return_stop?: string;
}

export interface PassengerCreateResult {
  email: string;
  default_password: string;
  must_change_password: boolean;
  parent_created?: boolean; // school: false when an existing parent was reused (siblings)
}

export async function listPassengers(): Promise<ManagerPassenger[]> {
  const res = await managerFetch("/passengers");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load passengers."));
  return (await res.json()).passengers as ManagerPassenger[];
}

// --- Parents (School module — read-only view of parents + their children) -----

export interface ParentChild {
  id: string;
  name: string | null;
  grade: string | null;
  class_name: string | null;
  route_name: string | null;
  drop_off_stop: string | null;
}

export interface ManagerParent {
  id: string;
  name: string | null;
  email: string | null;
  phone: string | null;
  children: ParentChild[];
}

export async function listParents(): Promise<ManagerParent[]> {
  const res = await managerFetch("/passengers/parents");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load parents."));
  return (await res.json()).parents as ManagerParent[];
}

export async function createPassenger(input: CreatePassengerInput): Promise<PassengerCreateResult> {
  const res = await managerFetch("/passengers", { method: "POST", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create passenger."));
  return (await res.json()) as PassengerCreateResult;
}

export interface UpdatePassengerInput {
  name?: string;
  university_id?: string | null;
  route_id?: string | null; // null = clear the route
  is_active?: boolean;
  parent_phone?: string | null;
  parent_email?: string | null;
  student_phone?: string | null;
  grade?: string | null;
  class_name?: string | null;
  drop_off_stop?: string | null;
  return_route_id?: string | null; // null = same bus both ways
  return_stop?: string | null;
}

export async function updatePassenger(id: string, input: UpdatePassengerInput): Promise<void> {
  const res = await managerFetch(`/passengers/${id}`, { method: "PATCH", body: JSON.stringify(input) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update passenger."));
}

export async function deletePassenger(id: string): Promise<void> {
  const res = await managerFetch(`/passengers/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete passenger."));
}

export interface BulkPassengerRow {
  name: string;
  email: string;
  university_id?: string;
  route: string; // route id or name
}

export interface BulkResult {
  created: number;
  failed: number;
  errors: { row: number; error: string; label?: string }[];
}

export async function bulkCreatePassengers(rows: BulkPassengerRow[]): Promise<BulkResult> {
  const res = await managerFetch("/passengers/bulk", { method: "POST", body: JSON.stringify({ rows }) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to upload passengers."));
  return (await res.json()) as BulkResult;
}

/** Generic bulk import: POST { rows } to `path`, returns per-row results. */
export async function bulkImport(path: string, rows: Record<string, string>[]): Promise<BulkResult> {
  const res = await managerFetch(path, { method: "POST", body: JSON.stringify({ rows }) });
  if (!res.ok) throw new Error(await extractError(res, "Bulk upload failed."));
  return (await res.json()) as BulkResult;
}

// --- School settings (change-request cutoff time) ---------------------------

export async function getSchoolSettings(): Promise<{ change_cutoff_time: string }> {
  const res = await managerFetch("/school/settings");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load school settings."));
  return (await res.json()) as { change_cutoff_time: string };
}

export async function updateSchoolCutoff(change_cutoff_time: string): Promise<{ change_cutoff_time: string }> {
  const res = await managerFetch("/school/settings", { method: "PUT", body: JSON.stringify({ change_cutoff_time }) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save the cutoff time."));
  return (await res.json()) as { change_cutoff_time: string };
}

// --- Change requests (School module, manager approves parent bus-changes) ----

/** Capacity impact on ONE bus for a change request (before/after the child moves). */
export interface ChangeRequestBus {
  route_id: string;
  route_name: string | null;
  vehicle_bus_number: string | null;
  capacity: number | null;
  count_now: number;
  count_after: number;
  seats_free_after: number | null;
  would_exceed: boolean;
}

export interface ManagerChangeRequest {
  id: string;
  status: "pending" | "approved" | "rejected";
  request_date: string; // yyyy-MM-dd
  student_id: string;
  student_name: string | null;
  parent_email: string | null;
  requested_stop: string | null;
  current_bus: ChangeRequestBus | null; // the bus the child leaves
  requested_bus: ChangeRequestBus | null; // the bus the child joins
  created_at: string | null;
  decided_at: string | null;
}

/** Thrown when approving would exceed the requested bus's capacity (a soft 409).
 * The page catches this to offer the manager a force override. */
export class CapacityExceededError extends Error {
  capacity: number | null;
  countAfter: number | null;
  constructor(message: string, capacity: number | null, countAfter: number | null) {
    super(message);
    this.name = "CapacityExceededError";
    this.capacity = capacity;
    this.countAfter = countAfter;
  }
}

export async function listChangeRequests(status?: "pending" | "approved" | "rejected"): Promise<ManagerChangeRequest[]> {
  const q = status ? `?status=${status}` : "";
  const res = await managerFetch(`/change-requests${q}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load change requests."));
  return (await res.json()).change_requests as ManagerChangeRequest[];
}

/** Approve or reject a request. Approve is capacity-guarded server-side: without
 * `force`, a would-exceed approval throws CapacityExceededError so the UI can
 * confirm the override. */
export async function decideChangeRequest(
  id: string,
  action: "approve" | "reject",
  force = false,
): Promise<void> {
  const res = await managerFetch(`/change-requests/${id}/decision`, {
    method: "POST",
    body: JSON.stringify({ action, force }),
  });
  if (res.ok) return;
  // Read the body ONCE (extractError would re-read a consumed stream).
  let detail: unknown = null;
  try {
    detail = ((await res.json()) as { detail?: unknown })?.detail ?? null;
  } catch {
    /* non-JSON */
  }
  if (
    res.status === 409 &&
    detail &&
    typeof detail === "object" &&
    (detail as { code?: string }).code === "capacity_exceeded"
  ) {
    const d = detail as { message?: string; capacity?: number | null; count_after?: number | null };
    throw new CapacityExceededError(
      d.message ?? "The requested bus would exceed capacity.",
      d.capacity ?? null,
      d.count_after ?? null,
    );
  }
  const msg =
    typeof detail === "string"
      ? detail
      : (detail as { message?: string })?.message ?? "Could not update the request.";
  throw new Error(msg);
}

// --- School manager directory ------------------------------------------------

export interface DirectoryPerson {
  id: string; // driver_id (supervisor) or bus_driver id
  name: string | null;
  phone: string | null;
  route_name: string | null;
  vehicle_bus_number: string | null;
}

export async function getSchoolDirectory(): Promise<{ supervisors: DirectoryPerson[]; bus_drivers: DirectoryPerson[] }> {
  const res = await managerFetch("/school/directory");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load directory."));
  const d = (await res.json()) as {
    supervisors: (DirectoryPerson & { driver_id?: string })[];
    bus_drivers: DirectoryPerson[];
  };
  return {
    supervisors: (d.supervisors ?? []).map((s) => ({ ...s, id: s.driver_id ?? s.id })),
    bus_drivers: d.bus_drivers ?? [],
  };
}

// --- Buses Today (School module) ---------------------------------------------
// The effective roster per bus for today, reusing the SAME backend logic
// (capacity_logic.effective_roster) as the supervisor app + parent tracking.

export interface BusesTodayRider {
  student_id: string;
  name: string | null;
  class_name: string | null;
  grade: string | null;
  drop_off_stop: string | null;
  moved_in: boolean; // joined this bus today via an approved change
}

export interface BusesTodayMovedOut {
  student_id: string;
  name: string | null;
  class_name: string | null;
  grade: string | null;
  to_route_name: string | null; // the bus they ride instead today
}

export interface BusToday {
  route_id: string;
  route_name: string | null;
  vehicle_bus_number: string | null;
  supervisor_name: string | null;
  trip_status: "not_started" | "active" | "completed";
  onboard_count: number;
  moved_in_count: number;
  moved_out_count: number;
  riding: BusesTodayRider[];
  moved_out: BusesTodayMovedOut[];
}

export async function getBusesToday(date?: string): Promise<{ date: string; is_today: boolean; count: number; buses: BusToday[] }> {
  // `date` = YYYY-MM-DD (any day, incl. future). Omit for today.
  const q = date ? `?date=${encodeURIComponent(date)}` : "";
  const res = await managerFetch(`/school/buses-today${q}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load buses."));
  return (await res.json()) as { date: string; is_today: boolean; count: number; buses: BusToday[] };
}

// --- Notifications (School module) -------------------------------------------

export interface ManagerNotification {
  id: string;
  type: string;
  title: string;
  body: string | null;
  related_id: string | null;
  is_read: boolean;
  created_at: string;
}

export async function listNotifications(): Promise<{ notifications: ManagerNotification[]; unread: number }> {
  const res = await managerFetch("/notifications");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load notifications."));
  const d = (await res.json()) as { notifications?: ManagerNotification[]; unread?: number };
  return { notifications: d.notifications ?? [], unread: d.unread ?? 0 };
}

export async function getUnreadNotificationCount(): Promise<number> {
  const res = await managerFetch("/notifications/unread-count");
  if (!res.ok) return 0;
  return ((await res.json()) as { unread?: number }).unread ?? 0;
}

export async function markAllNotificationsRead(): Promise<void> {
  await managerFetch("/notifications/read-all", { method: "POST" });
}

// --- Profile-edit requests (School module) -----------------------------------

export interface ProfileFields {
  name: string | null;
  phone: string | null;
  email: string | null;
}

export interface ManagerProfileRequest {
  id: string;
  status: "pending" | "approved" | "rejected";
  parent_id: string;
  current: ProfileFields;
  proposed: ProfileFields;
  created_at: string | null;
  decided_at: string | null;
}

export async function listProfileRequests(status?: "pending" | "approved" | "rejected"): Promise<ManagerProfileRequest[]> {
  const q = status ? `?status=${status}` : "";
  const res = await managerFetch(`/profile-requests${q}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load profile requests."));
  return (await res.json()).profile_requests as ManagerProfileRequest[];
}

export async function decideProfileRequest(id: string, action: "approve" | "reject"): Promise<void> {
  const res = await managerFetch(`/profile-requests/${id}/decision`, { method: "POST", body: JSON.stringify({ action }) });
  if (!res.ok) throw new Error(await extractError(res, "Could not update the request."));
}

// --- Performance monitoring (School module) ----------------------------------

export interface PerfTrip {
  trip_id: string;
  trip_date: string | null;
  driver_name: string | null;
  route_name: string | null;
  speeding_count: number;
  off_route_count: number;
  stops_total: number;
  stops_on_time: number;
  stops_late: number;
  avg_delay_min: number | null;
  max_delay_min: number | null;
}

export interface PerfSupervisor {
  driver_id: string | null;
  name: string | null;
  trips: number;
  speeding: number;
  off_route: number;
  stops_total: number;
  stops_on_time: number;
  stops_late: number;
  on_time_pct: number | null;
}

export async function getPerformance(dateFrom?: string, dateTo?: string): Promise<{ from: string; to: string; trips: PerfTrip[]; supervisors: PerfSupervisor[] }> {
  const params = new URLSearchParams();
  if (dateFrom) params.set("date_from", dateFrom);
  if (dateTo) params.set("date_to", dateTo);
  const qs = params.toString();
  const res = await managerFetch(`/school/performance${qs ? "?" + qs : ""}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load performance."));
  return (await res.json()) as { from: string; to: string; trips: PerfTrip[]; supervisors: PerfSupervisor[] };
}

// --- Parent reports (School module) ------------------------------------------

export interface ManagerReport {
  id: string;
  status: "open" | "resolved";
  subject: string;
  message: string;
  parent_name: string | null;
  parent_email: string | null;
  parent_phone: string | null;
  student_name: string | null;
  student_route_name: string | null;
  created_at: string | null;
  resolved_at: string | null;
}

export async function listParentReports(status?: "open" | "resolved"): Promise<ManagerReport[]> {
  const q = status ? `?status=${status}` : "";
  const res = await managerFetch(`/parent-reports${q}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load reports."));
  return (await res.json()).reports as ManagerReport[];
}

export async function resolveParentReport(id: string): Promise<void> {
  const res = await managerFetch(`/parent-reports/${id}/resolve`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Could not resolve the report."));
}

// --- Logs / events (School module — reuses the alerts detection engine) -------

export interface LogEvent {
  id: string;
  type: string; // speeding | off_route | short_stop | offline | long_stop | trip_started | trip_ended | connection_lost | connection_restored
  label: string; // human label, e.g. "Exceeded speed limit"
  label_ar?: string | null; // Arabic label (backend)
  detail: string | null; // specifics, e.g. "Speed 78 km/h exceeded limit 60 km/h"
  detail_ar?: string | null; // Arabic message for trip-lifecycle log points (alerts.meta)
  end_reason?: string | null; // trip_ended only: normal | cancelled | app_closed | network_lost_resumed | device_power | uncertain
  meta?: Record<string, unknown> | null;
  lat?: number | null;
  lng?: number | null;
  occurred_at: string | null;
  driver_id: string | null;
  driver_name: string | null;
  route_name: string | null;
  vehicle_bus_number: string | null;
}

async function fetchEvents(path: string): Promise<LogEvent[]> {
  const res = await managerFetch(path);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load logs."));
  return (await res.json()).events as LogEvent[];
}

export const getTodayLogs = () => fetchEvents("/logs/today");
export const getAllLogs = (limit = 500) => fetchEvents(`/logs/all?limit=${limit}`);
export const getDriverLogs = (driverId: string) => fetchEvents(`/logs/driver/${driverId}`);

export const bulkCreateVehicles = (rows: Record<string, string>[]) => bulkImport("/vehicles/bulk", rows);
export const bulkCreateBusDrivers = (rows: Record<string, string>[]) => bulkImport("/bus-drivers/bulk", rows);
export const bulkCreateDrivers = (rows: Record<string, string>[]) => bulkImport("/drivers/bulk", rows);
export const bulkCreateStudents = (rows: Record<string, string>[]) => bulkImport("/passengers/bulk-students", rows);

// --- Attendance reports (School module, manager-only) ------------------------

export interface AttendanceColumn {
  key: string;
  label: string;
}

export async function getAttendanceColumns(): Promise<{ columns: AttendanceColumn[]; default: string[] }> {
  const res = await managerFetch("/attendance/columns");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load columns."));
  return (await res.json()) as { columns: AttendanceColumn[]; default: string[] };
}

/** Which records the sheet includes: boarded only, not-boarded only, or all. */
export type AttendanceStatusFilter = "present" | "absent" | "both";

export interface AttendanceExportParams {
  format: "xlsx" | "pdf";
  columns: string[];
  route_id?: string;
  student_id?: string;
  date_from?: string;
  date_to?: string;
  status?: AttendanceStatusFilter;
}

/** Fetch the export as a Blob and trigger a browser download. */
export async function exportAttendance(p: AttendanceExportParams): Promise<void> {
  const q = new URLSearchParams();
  q.set("format", p.format);
  if (p.columns.length) q.set("columns", p.columns.join(","));
  if (p.route_id) q.set("route_id", p.route_id);
  if (p.student_id) q.set("student_id", p.student_id);
  if (p.date_from) q.set("date_from", p.date_from);
  if (p.date_to) q.set("date_to", p.date_to);
  if (p.status && p.status !== "both") q.set("status", p.status);

  const res = await managerFetch(`/attendance/export?${q.toString()}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to export attendance."));
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `attendance.${p.format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// --- History (trips + pings over a range) ------------------------------------

export interface HistoryPing {
  lat: number;
  lng: number;
  recorded_at: string;
}

/** A trip-lifecycle LOG POINT (start / end / connection lost / restored). */
export interface HistoryEvent {
  id: string;
  type: "trip_started" | "trip_ended" | "connection_lost" | "connection_restored" | string;
  lat: number | null;
  lng: number | null;
  occurred_at: string | null;
  detail: string | null;
  detail_ar: string | null;
  reason: string | null;
  gap_min: number | null;
  buffered: number | null;
  place: string | null;
}

export interface HistoryStopVisit {
  stop_id: string | null;
  stop_name: string | null;
  stop_order: number | null;
  arrival_time: string | null;
  departure_time: string | null;
  planned_dwell_seconds: number | null;
  actual_dwell_seconds: number | null;
  status?: "visited" | "skipped"; // 'skipped' = passed without stopping (missed)
}

export interface HistoryTrip {
  trip_id: string;
  driver_id: string | null;
  driver_name: string | null;
  vehicle_id: string | null;
  vehicle_bus_number: string | null;
  route_id: string | null;
  route_name: string | null;
  route_geometry: { type: "LineString"; coordinates: [number, number][] } | null;
  route_color: string | null;
  status: string | null;
  started_at: string | null;
  ended_at: string | null;
  is_test?: boolean;
  pings: HistoryPing[];
  stop_visits: HistoryStopVisit[];
  events?: HistoryEvent[]; // trip-lifecycle log points → map markers
  end_reason?: string | null;
  // School trip log: pickup / school-arrival / home-arrival, derived server-side.
  school_log?: {
    session: "morning" | "afternoon";
    pickup_time: string | null;
    school_arrival_time: string | null;
    home_arrival_time: string | null;
  } | null;
}

export interface HistoryParams {
  kind: "drivers" | "vehicles";
  subject_id?: string;
  date_from?: string;
  date_to?: string;
}

export async function getHistory(params: HistoryParams): Promise<HistoryTrip[]> {
  const p = new URLSearchParams();
  p.set("kind", params.kind);
  if (params.subject_id) p.set("subject_id", params.subject_id);
  if (params.date_from) p.set("date_from", params.date_from);
  if (params.date_to) p.set("date_to", params.date_to);
  const res = await managerFetch(`/history?${p.toString()}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load history."));
  return (await res.json()).trips as HistoryTrip[];
}

// --- Driver groups (persistent, nestable) -----------------------------------

export interface GroupDriver {
  driver_id: string;
  name: string | null;
}

export interface DriverGroup {
  id: string;
  name: string;
  parent_group_id: string | null;
  drivers: GroupDriver[];
  children: DriverGroup[];
}

export async function listDriverGroups(): Promise<DriverGroup[]> {
  const res = await managerFetch("/driver-groups");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load groups."));
  return (await res.json()).groups as DriverGroup[];
}

export async function createDriverGroup(name: string, parentGroupId?: string | null): Promise<void> {
  const res = await managerFetch("/driver-groups", {
    method: "POST",
    body: JSON.stringify({ name, parent_group_id: parentGroupId ?? null }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to create group."));
}

export async function updateDriverGroup(
  id: string,
  patch: { name?: string; parent_group_id?: string | null },
): Promise<void> {
  const res = await managerFetch(`/driver-groups/${id}`, { method: "PATCH", body: JSON.stringify(patch) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to update group."));
}

export async function deleteDriverGroup(id: string): Promise<void> {
  const res = await managerFetch(`/driver-groups/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to delete group."));
}

export async function addDriverToGroup(groupId: string, driverId: string): Promise<void> {
  const res = await managerFetch(`/driver-groups/${groupId}/members`, {
    method: "POST",
    body: JSON.stringify({ driver_id: driverId }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to add driver to group."));
}

export async function removeDriverFromGroup(groupId: string, driverId: string): Promise<void> {
  const res = await managerFetch(`/driver-groups/${groupId}/members/${driverId}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to remove driver from group."));
}

// --- Settings: tracking hours ------------------------------------------------

export interface TrackingHours {
  tracking_start_time: string | null;
  tracking_end_time: string | null;
  mode: "always_on" | "windowed";
  /** Long-stop detection threshold in minutes (0 = off). */
  long_stop_minutes?: number;
  /** false until migration 040 adds the column — the field is then read-only. */
  long_stop_configurable?: boolean;
}

export async function getTrackingHours(): Promise<TrackingHours> {
  const res = await managerFetch("/organizations/tracking-hours");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load settings."));
  return (await res.json()) as TrackingHours;
}

export async function setTrackingHours(
  start: string | null,
  end: string | null,
  longStopMinutes?: number,
): Promise<TrackingHours> {
  const res = await managerFetch("/organizations/tracking-hours", {
    method: "PATCH",
    body: JSON.stringify({
      tracking_start_time: start,
      tracking_end_time: end,
      ...(longStopMinutes === undefined ? {} : { long_stop_minutes: longStopMinutes }),
    }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save settings."));
  return (await res.json()) as TrackingHours;
}

// --- Edit Logs (per-org event logging settings; shared by both modules) -------

export interface LogSettingEvent {
  type: string;
  label: string;
  label_ar?: string | null;
  help_ar?: string | null;
  unit: string | null;
  threshold_kind: "limit" | "distance" | "duration" | null;
  help: string;
  min: number | null;
  max: number | null;
  enabled: boolean;
  threshold: number | null;
  duration_s: number | null;
  has_duration: boolean;
  default_threshold: number | null;
  explicit: boolean;
  /** Admin notification (School managers) can be switched for this type. */
  notifiable?: boolean;
  notify?: boolean | null;
}

export interface LogSettings {
  module: "school" | "university";
  /** false until migration 043 adds organizations.log_settings */
  configurable: boolean;
  events: LogSettingEvent[];
}

export async function getLogSettings(): Promise<LogSettings> {
  const res = await managerFetch("/log-settings");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load log settings."));
  return (await res.json()) as LogSettings;
}

export async function patchLogSettings(
  body: Record<string, { enabled?: boolean; threshold?: number; duration_s?: number; notify?: boolean }>,
): Promise<LogSettings> {
  const res = await managerFetch("/log-settings", { method: "PATCH", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save log settings."));
  return (await res.json()) as LogSettings;
}

// --- Road speed limits (alerts Task 4; shared by both modules) ---------------
// Backend routers/speed_limits.py. The limit at a point = the LOWER of the road's
// limit there (your stretch > map data > the law for buses) and the caps (fleet
// maximum, route, bus, driver). Road limits off -> the caps only.

export interface SpeedPolicy {
  road_limits: boolean;
  driver_display: boolean;
  grace: boolean;
  /** Article 49 bus limit by road type; off = the posted road limit applies */
  bus_law?: boolean;
}

export interface SpeedSettings {
  policy: SpeedPolicy;
  engine: { enabled: boolean; mapbox: boolean };
  fleet: { enabled: boolean; kmh: number | null; source: string | null; explicit: boolean; fallback_only?: boolean };
  law: {
    ref_en: string;
    ref_ar: string;
    table: { road_en: string; road_ar: string; bus: number; car: number }[];
    posted_to_bus?: { posted: number; bus: number }[];
    bus_law?: Record<string, number>;
    sources?: string[];
    posted_limits?: boolean;
  };
  combine: { en: string; ar: string }[];
}

export interface SpeedPiece {
  a: number;
  b: number;
  kmh: number | null;
  src: string | null;
  road_kmh: number | null;
  road_src: string | null;
  conf: "high" | "medium" | "low" | "none" | null;
  det: string | null;
  name: string;
  name_en: string;
  cls: string | null;
  posted: number | null;
  map_kmh: number | null;
  zone_id: string | null;
  zone_name: string | null;
  note: string | null;
  struct: string | null;
  cap: number | null;
  cap_src: string | null;
  grace: boolean;
  grace_to: number | null;
  explain_en: string;
  explain_ar: string;
  coords: [number, number][];
}

export interface SpeedCoverage {
  length_m?: number;
  tagged_pct?: number;
  continued_pct?: number;
  inferred_pct?: number;
  admin_pct?: number;
  none_pct?: number;
  tagged_m?: number;
  inferred_m?: number;
  admin_m?: number;
  none_m?: number;
}

export interface SpeedZone {
  id: string;
  route_id: string | null;
  name: string | null;
  limit_kmh: number;
  coords: [number, number][];
  from_m: number | null;
  to_m: number | null;
  length_m: number | null;
  map_kmh: number | null;
  note: string | null;
  is_active: boolean;
  on_this_route?: boolean;
}

export interface RouteSpeedLimits {
  route_id: string;
  name: string;
  policy: SpeedPolicy;
  in_force: boolean;
  route_limit_kmh: number | null;
  route_limit_supported: boolean;
  fleet: SpeedSettings["fleet"];
  profile: { status: string; usable: boolean; queued: boolean; built_at?: string | null; sources?: Record<string, unknown> | null };
  length_m: number;
  segments: SpeedPiece[];
  coverage: SpeedCoverage;
  zones: SpeedZone[];
}

export async function getSpeedSettings(): Promise<SpeedSettings> {
  const res = await managerFetch("/speed-limits/settings");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load speed-limit settings."));
  return (await res.json()) as SpeedSettings;
}

export async function patchSpeedSettings(body: Partial<SpeedPolicy>): Promise<SpeedSettings> {
  const res = await managerFetch("/speed-limits/settings", { method: "PATCH", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save speed-limit settings."));
  return (await res.json()) as SpeedSettings;
}

export async function getRouteSpeedLimits(routeId: string): Promise<RouteSpeedLimits> {
  const res = await managerFetch(`/speed-limits/routes/${routeId}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load the route's speed limits."));
  return (await res.json()) as RouteSpeedLimits;
}

export async function setRouteSpeedLimit(routeId: string, kmh: number | null): Promise<RouteSpeedLimits> {
  const res = await managerFetch(`/speed-limits/routes/${routeId}`, { method: "PATCH", body: JSON.stringify({ speed_limit_kmh: kmh }) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save the route limit."));
  return (await res.json()) as RouteSpeedLimits;
}

export async function rebuildRouteSpeedLimits(routeId: string): Promise<{ queued: boolean; message_en: string; message_ar: string }> {
  const res = await managerFetch(`/speed-limits/routes/${routeId}/rebuild`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to refresh the map data."));
  return (await res.json()) as { queued: boolean; message_en: string; message_ar: string };
}

export async function createSpeedZone(body: {
  route_id: string;
  limit_kmh: number;
  from_m?: number;
  to_m?: number;
  from_point?: [number, number];
  to_point?: [number, number];
  name?: string;
  note?: string;
  all_routes?: boolean;
}): Promise<SpeedZone> {
  const res = await managerFetch("/speed-limits/zones", { method: "POST", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save the stretch."));
  return (await res.json()) as SpeedZone;
}

export async function updateSpeedZone(id: string, body: { limit_kmh?: number; name?: string; note?: string; is_active?: boolean }): Promise<SpeedZone> {
  const res = await managerFetch(`/speed-limits/zones/${id}`, { method: "PATCH", body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await extractError(res, "Failed to save the stretch."));
  return (await res.json()) as SpeedZone;
}

export async function deleteSpeedZone(id: string): Promise<void> {
  const res = await managerFetch(`/speed-limits/zones/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await extractError(res, "Failed to remove the stretch."));
}

// --- Trip debug (admin only: owner / manage_settings) ------------------------
// The trip decision log + every fix's verdict for ONE trip of the caller's own
// org (backend routers/trip_debug.py). Module-agnostic: the backend only ever
// returns the caller's org, so a University admin can never open a School trip.

export type LiveState = "online" | "online_no_gps" | "offline";

export interface TripDebugEvent {
  id: number;
  source: "app" | "server";
  type: string;
  occurred_at: string;
  message: string;
  payload: Record<string, unknown>;
}

export interface TripDebugFix {
  id: number;
  lat: number;
  lng: number;
  speed: number | null;
  accuracy?: number | null;
  recorded_at: string;
  created_at: string | null;
  accepted: boolean;
  reason: string | null;
  implied_kmh?: number | null;
  battery?: number | null;
  net_state?: string | null;
  lag_s: number | null;
}

export interface TripDebugStop {
  id: string;
  stop_order: number;
  name: string | null;
  lat: number;
  lng: number;
}

export interface TripDebugProgressStop {
  stop_id: string;
  stop_order: number;
  name: string | null;
  status: "visited" | "passed" | "skipped" | null;
  closest_m: number | null;
}

export interface TripDebug {
  trip: Record<string, string | number | null | Record<string, unknown>>;
  module: "school" | "university";
  route: { id: string; name: string; geometry?: unknown } | null;
  stops: TripDebugStop[];
  live: { state: LiveState; reason: string; signal_age_s: number | null; fix_age_s: number | null };
  progress: {
    next_stop: { name: string | null; stop_order: number; distance_m: number | null; eta_s: number | null; at_stop: boolean } | null;
    total: number;
    done: number;
    skipped: number;
    progress_pct: number;
    stops: TripDebugProgressStop[];
    arrive_radius_m: number;
  } | null;
  counts: {
    fixes: number;
    accepted: number;
    rejected_by_reason: Record<string, number>;
    events: number;
    events_by_type: Record<string, number>;
    events_by_source: Record<string, number>;
    heartbeats: number;
    stop_visits_by_status: Record<string, number>;
  };
  heartbeats: { count: number; first?: string; last?: string; gaps: { from: string; to: string; seconds: number }[]; median_lag_s?: number | null };
  diagnosis: string[];
  fixes: TripDebugFix[];
  events: TripDebugEvent[];
  alerts: { type: string; occurred_at: string; detail: string | null; lat: number | null; lng: number | null }[];
  stop_visits: { stop_id: string; stop_order: number; status: string; arrival_time: string; closest_m?: number | null; decided_by?: string | null }[];
  log_available: boolean;
  retention_days: number;
  eta?: TripEtaSection;
}

// --- Learning ETA (routers/eta.py) ------------------------------------------

export interface TripEtaPrediction {
  horizon_min: number;
  predicted_at: string;
  error_s: number;
  text_en: string;
  text_ar: string;
}

export interface TripEtaSection {
  available: boolean;
  is_test: boolean;
  learning: { eligible: boolean; reasons: string[]; samples: number; learned_at: string;
    reason_text: { code: string; en: string; ar: string }[] } | null;
  stops: { stop_id: string; name: string | null; stop_order: number; actual_at: string;
    predictions: TripEtaPrediction[]; sources_h10: Record<string, number> }[];
}

export interface EtaOrgLine {
  status: "collecting" | "ready";
  pct?: number;
  n: number;
  needed?: number;
  trend?: "up" | "down" | "flat";
  previous_pct?: number | null;
}

/** The one line on the Reports page (hidden while data is being collected). */
export async function getEtaOrgLine(): Promise<EtaOrgLine | null> {
  const res = await managerFetch("/eta/accuracy/org");
  if (!res.ok) return null;
  return (await res.json()) as EtaOrgLine;
}

export interface TripTestFlag {
  trip_id: string;
  is_test: boolean;
  learns: boolean;
  reasons: { code: string; en: string; ar: string }[];
}

/** Mark / unmark a trip as a test trip: it never teaches the ETA. */
export async function setTripTest(tripId: string, isTest: boolean): Promise<TripTestFlag> {
  const res = await managerFetch(`/eta/trips/${encodeURIComponent(tripId)}/test`, {
    method: "PATCH",
    body: JSON.stringify({ is_test: isTest }),
  });
  if (!res.ok) throw new Error(await extractError(res, "Could not update the trip."));
  return (await res.json()) as TripTestFlag;
}

export interface RouteQualityIssue {
  code: string;
  stop_id: string | null;
  stop_name: string | null;
  stop_order: number | null;
  offset_m: number | null;
  text_en: string;
  text_ar: string;
}

export interface RouteQuality {
  route_id: string;
  quality: "good" | "fair" | "poor" | "missing";
  usable: boolean;
  length_m: number;
  summary_en: string;
  summary_ar: string;
  issues: RouteQualityIssue[];
}

export async function getRouteQuality(routeId: string): Promise<RouteQuality | null> {
  const res = await managerFetch(`/eta/routes/${encodeURIComponent(routeId)}/quality`);
  if (!res.ok) return null;
  return (await res.json()) as RouteQuality;
}

export interface TripDebugListItem {
  id: string;
  driver_id: string;
  route_id: string | null;
  route_name: string | null;
  vehicle_bus_number: string | null;
  status: string;
  started_at: string;
  ended_at: string | null;
}

export async function listDebugTrips(dateFrom?: string, dateTo?: string): Promise<TripDebugListItem[]> {
  const p = new URLSearchParams();
  if (dateFrom) p.set("date_from", dateFrom);
  if (dateTo) p.set("date_to", dateTo);
  const res = await managerFetch(`/trip-debug/trips?${p.toString()}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load trips."));
  return (await res.json()).trips as TripDebugListItem[];
}

export async function getTripDebug(tripId: string): Promise<TripDebug> {
  const res = await managerFetch(`/trip-debug/${encodeURIComponent(tripId)}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to load the trip debug view."));
  return (await res.json()) as TripDebug;
}

/** Fetch the export (with auth) and trigger a browser download. */
export async function downloadTripDebug(tripId: string, format: "json" | "csv"): Promise<void> {
  const res = await managerFetch(`/trip-debug/${encodeURIComponent(tripId)}/export?format=${format}`);
  if (!res.ok) throw new Error(await extractError(res, "Failed to export."));
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `trip-debug-${tripId.slice(0, 8)}.${format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// --- Today screen (both modules) -----------------------------------------------

export type TodayGroup = "attention" | "running" | "scheduled" | "completed";

export interface TodayRow {
  group: TodayGroup;
  problem: string | null;
  tone: "red" | "amber" | null;
  sentence_en: string;
  sentence_ar: string;
  assignment_id: string;
  trip_id: string | null;
  route_name: string | null;
  shift_label: string | null;
  bus_number: string | null;
  driver_name: string | null;
  driver_phone: string | null;
  start_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  start_mode: string | null;
  next_stop: { name: string | null; eta_s: number | null; at_stop?: boolean } | null;
  progress_pct?: number;
  stops_done?: number;
  stops_total?: number;
  stops_served?: number;
  punctuality?: "on_time" | "late";
  auto_ended?: boolean;
  phone_not_ready?: boolean;
}

export interface TodayData {
  date: string;
  now: string;
  counts: Record<TodayGroup, number>;
  rows: TodayRow[];
}

export class ForbiddenError extends Error {}

export async function getToday(): Promise<TodayData> {
  const res = await managerFetch("/today");
  if (res.status === 403) throw new ForbiddenError("forbidden");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load today's trips."));
  return (await res.json()) as TodayData;
}

// --- Automatic trips (Settings) -------------------------------------------------

export interface AutoTripSettings {
  reminders: boolean;
  reminder_repeat_min: number;
  watch_before_min: number;
  watch_after_min: number;
  auto_start: boolean;
  leave_m: number;
  auto_end: boolean;
  end_wait_min: number;
  end_parked_min: number;
  parked_radius_m: number;
}

export interface AutoTripView {
  settings: AutoTripSettings;
  defaults: AutoTripSettings;
  bounds: Record<string, { min: number; max: number }>;
}

export async function getAutoTrip(): Promise<AutoTripView> {
  const res = await managerFetch("/log-settings/auto-trip");
  if (!res.ok) throw new Error(await extractError(res, "Failed to load the automatic trip settings."));
  return (await res.json()) as AutoTripView;
}

export async function saveAutoTrip(patch: Partial<AutoTripSettings>): Promise<AutoTripView> {
  const res = await managerFetch("/log-settings/auto-trip", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(await extractError(res, "Could not save the automatic trip settings."));
  return (await res.json()) as AutoTripView;
}

// --- Sign-in details + admin password reset ----------------------------------

/** What a person types on the sign-in screen (never the password).
 *  kind "username": organization code + username (drivers, supervisors, staff);
 *  kind "email": email (University students, School parents). */
export interface SignInDetails {
  id: string;
  name: string | null;
  role: string;
  audience: "driver" | "supervisor" | "student" | "parent" | "staff";
  kind: "username" | "email";
  module: string;
  org_name: string | null;
  org_code: string | null;
  username: string | null;
  email: string | null;
  phone: string | null;
  is_active: boolean;
  /** False for your own account and for the organization owner. */
  can_reset?: boolean;
}

/** A reset's answer: the details plus the NEW password (shown once, never stored). */
export interface ResetResult extends SignInDetails {
  password: string;
  signed_out: boolean;
}

export async function getSignInDetails(accountId: string): Promise<SignInDetails> {
  const res = await managerFetch(`/accounts/${accountId}/sign-in`);
  if (!res.ok) throw new Error(await extractError(res, "Could not load the sign-in details."));
  return (await res.json()) as SignInDetails;
}

export async function resetAccountPassword(accountId: string): Promise<ResetResult> {
  const res = await managerFetch(`/accounts/${accountId}/reset-password`, { method: "POST" });
  if (!res.ok) throw new Error(await extractError(res, "The password could not be reset."));
  return (await res.json()) as ResetResult;
}
