// Trips — the client of /trip-records (backend routers/trip_records.py).
//
// One trip = one permanent human number per organisation (TR-1042, migration
// 062) plus everything that happened on it. A scheduled run that never started
// has no trip yet; it is listed as a "plan" row (ref "plan:<assignment id>") so
// a missed trip can never hide. Numbers shown here are the same numbers the
// Alerts page, Reports and the driver evaluation use (one source each:
// trips.summary for distance / speed, alert_events for events).

import { managerFetch } from "@/lib/manager";

export type Severity = "green" | "yellow" | "red";
export type TripStatus = "live" | "completed" | "cancelled" | "upcoming" | "late_start" | "not_started";
export type EndedBy = "driver" | "auto" | "system" | "admin";
export type SevCounts = { red: number; yellow: number; green: number };

export interface StopsSummary {
  total: number;
  served: number;
  passed: number;
  judged: number;
  on_time: number;
  on_time_pct: number | null;
}

export interface TripRow {
  kind: "trip" | "plan";
  id: string | null;
  trip_no: number | null;
  code: string | null;
  ref: string;
  assignment_id: string | null;
  plan_date: string | null;
  status: TripStatus;
  driver_id: string | null;
  driver_name: string | null;
  vehicle_id: string | null;
  vehicle_bus_number: string | null;
  route_id: string | null;
  route_name: string | null;
  route_color: string | null;
  shift_label: string | null;
  sched_start: string | null;
  sched_end: string | null;
  started_at: string | null;
  ended_at: string | null;
  start_delay_s: number | null;
  duration_s: number | null;
  distance_km: number | null;
  top_speed_kmh: number | null;
  end_reason: string | null;
  ended_by: EndedBy | null;
  is_test: boolean;
  reviewed_at: string | null;
  live_state: string | null;
  events: SevCounts;
  problem: boolean;
  start_mode: string | null;
  stops: StopsSummary | null;
}

export type TripCounts = Record<
  "all" | "live" | "completed" | "cancelled" | "upcoming" | "late_start" | "not_started" | "problem" | "unreviewed_problem" | "red" | "yellow",
  number
>;

export interface TripList {
  period: { from: string; to: string; preset: string };
  searched_no: number | null;
  counts: TripCounts;
  total: number;
  page: number;
  page_size: number;
  module: "school" | "university";
  rows: TripRow[];
}

export interface TripQuery {
  preset?: string;
  date_from?: string;
  date_to?: string;
  status?: string;
  driver_id?: string;
  vehicle_id?: string;
  route_id?: string;
  problems?: boolean;
  q?: string;
  reviewed?: "yes" | "no";
  tests?: "include" | "exclude" | "only";
  sort?: string;
  page?: number;
  page_size?: number;
}

export interface TripEvent {
  id: string;
  trip_id: string | null;
  type: string;
  kind: string;
  status: "ongoing" | "ended";
  severity: Severity;
  started_at: string;
  ended_at: string | null;
  duration_s: number | null;
  lat: number | null;
  lng: number | null;
  end_lat: number | null;
  end_lng: number | null;
  peak_value: number | null;
  peak_at: string | null;
  peak_lat: number | null;
  peak_lng: number | null;
  value_unit: string | null;
  limit_value: number | null;
  limit_source: string | null;
  metrics: Record<string, unknown> | null;
  message_en: string | null;
  message_ar: string | null;
  is_read: boolean;
  type_label: string;
  type_label_ar: string;
}

/** Share of the trip's time with GPS points (trip_summary.coverage). */
export interface TripCoverage {
  pct: number | null;
  covered_s: number;
  missing_s: number;
  no_data_km: number;
  level: "full" | "partial" | "low" | null;
  gaps: number;
  points: number;
  trust?: Record<string, number>;
  unknown_speed?: number;
}

export type TimelineCat = "trip" | "stop" | "driving" | "tracking" | "admin";

export interface TimelineItem {
  at: string;
  cat: TimelineCat;
  sev: Severity | "info";
  type: string;
  title_en: string;
  title_ar: string;
  text_en: string;
  text_ar: string;
  end_at?: string | null;
  lat?: number | null;
  lng?: number | null;
  event_id?: string | null;
  stop_id?: string | null;
  note_id?: string | null;
  ongoing?: boolean;
  cause?: string | null;
}

export interface TripStop {
  stop_id: string;
  order: number | null;
  name: string | null;
  lat: number | null;
  lng: number | null;
  removed: boolean;
  first: boolean;
  last: boolean;
  status: "visited" | "passed" | "reached_end" | "skipped" | "upcoming" | "not_reached";
  planned_at: string | null;
  planned_dwell_s: number | null;
  arrival: string | null;
  departure: string | null;
  dwell_s: number | null;
  closest_m: number | null;
  arrival_delta_s: number | null;
  departure_delta_s: number | null;
  label: "early" | "on_time" | "late" | null;
  severity: Severity | null;
  event_id: string | null;
}

export interface TripNote {
  id: string;
  kind: "note" | "reviewed" | "unreviewed";
  body: string | null;
  author_id: string | null;
  author_name: string | null;
  created_at: string;
}

export interface TripGap {
  from: string;
  to: string;
  s: number;
  km: number;
  from_lat: number;
  from_lng: number;
  to_lat: number;
  to_lng: number;
}

export interface TripPhone {
  app_version: string | null;
  app_build: string | null;
  os: string | null;
  os_version: string | null;
  manufacturer: string | null;
  model: string | null;
  permission: string | null;
  location_on: boolean | null;
  pre_trip_check: { at: string; message: string; items: Record<string, string> } | null;
  restarts: number;
  gps_errors: { at: string; message: string }[];
  last_phone: Record<string, unknown> | null;
  last_phone_at: string | null;
  battery_start: number | null;
  battery_end: number | null;
  battery_min: number | null;
  net_states: Record<string, number>;
  readiness: { checked_at: string; ready: boolean; warning_count: number; blocking_count: number; items: { key: string; status: string; blocking: boolean }[] } | null;
  check_skipped: boolean | null;
  heartbeats: number;
  battery_series: [string, number][];
}

export interface Attendance {
  marked: number;
  boarded: number;
  absent: number;
  students: { student_id: string; name: string; grade: string | null; boarded: boolean; at: string | null; stop: string | null; session: string | null }[];
}

export interface TripDetail {
  kind: "trip";
  ref: string;
  id: string;
  trip_no: number | null;
  code: string | null;
  module: "school" | "university";
  status: "live" | "completed" | "cancelled";
  raw_status: string;
  live: { state?: string; last_fix_at?: string | null } | null;
  started_at: string | null;
  ended_at: string | null;
  start_mode: string | null;
  end_reason: string | null;
  ended_by: EndedBy | null;
  end_text: [string, string] | null;
  is_test: boolean;
  /** "auto" when the automatic check found it, "admin" when someone marked it. */
  test_source?: "auto" | "admin" | null;
  test_reasons?: { code: string; en: string; ar: string }[];
  reviewed_at: string | null;
  reviewed_by_name: string | null;
  assignment: { id: string; trip_date: string; start_time: string | null; end_time: string | null; shift_label: string | null } | null;
  sched_start: string | null;
  sched_end: string | null;
  start_delay_s: number | null;
  driver: { id: string; name?: string; phone?: string | null } | null;
  bus_driver: { id: string; name: string; phone: string | null } | null;
  vehicle: { id: string; bus_number?: string } | null;
  route: {
    id: string;
    name: string;
    color: string | null;
    total_km: number | null;
    est_minutes: number | null;
    start_time: string | null;
    geometry: { type: string; coordinates: [number, number][] } | null;
    speed_limit_kmh: number | null;
  } | null;
  summary: {
    distance_km: number | null;
    gap_km: number | null;
    moving_s: number | null;
    tracked_s: number | null;
    untracked_s: number | null;
    top_speed_kmh: number | null;
    top_speed_at: string | null;
    top_speed_lat: number | null;
    top_speed_lng: number | null;
    avg_moving_kmh: number | null;
    points: number | null;
    first_fix_at: string | null;
    last_fix_at: string | null;
    bbox: [number, number, number, number] | null;
    duration_s: number | null;
    events: SevCounts;
    stops: StopsSummary;
    over_limit_s: number;
    speeding_count: number;
    worst_speeding: { id: string; peak: number | null; limit: number | null; at: string | null; duration_s: number | null } | null;
    gaps: TripGap[];
    coverage?: TripCoverage | null;
  };
  stops: TripStop[];
  events: TripEvent[];
  events_enabled: boolean;
  notes: TripNote[];
  timeline: TimelineItem[];
  phone: TripPhone;
  attendance: Attendance | null;
  school_log: { session: "morning" | "afternoon"; pickup_time: string | null; school_arrival_time: string | null; home_arrival_time: string | null } | null;
  schedule_basis: string | null;
  log_retention_days: number;
}

export interface PlanDetail {
  kind: "plan";
  ref: string;
  status: "upcoming" | "late_start" | "not_started";
  module: "school" | "university";
  assignment: { id: string; trip_date: string; start_time: string | null; end_time: string | null; shift_label: string | null };
  sched_start: string | null;
  sched_end: string | null;
  driver: { id: string; name?: string; phone?: string | null } | null;
  vehicle: { id: string; bus_number?: string } | null;
  route: TripDetail["route"];
  stops: { stop_id: string; order: number | null; name: string | null; lat: number | null; lng: number | null }[];
  events: TripEvent[];
  readiness: TripPhone["readiness"];
  started_trip: { id: string; trip_no: number | null } | null;
  notes: TripNote[];
  events_enabled: boolean;
}

export interface TripTrack {
  trip_id: string;
  count: number;
  total_fixes: number;
  t: number[];
  lat: number[];
  lng: number[];
  kmh: (number | null)[];
  limit: (number | null)[];
  heading: (number | null)[];
  /** GPS trust per fix: 0 good, 1 medium, 2 poor, 3 stale (null when all good). */
  trust?: number[] | null;
  gap_ms: number;
  limit_basis: "caps" | "road";
  cap_kmh: number | null;
  cap_source: string | null;
}

export interface LogPage {
  kind: "gps" | "heartbeats" | "decisions";
  page: number;
  page_size: number;
  total: number;
  rows: Record<string, unknown>[];
  types?: [string, number][];
}

export interface CompareRun {
  id: string;
  code: string | null;
  trip_no: number | null;
  status: string;
  driver_name: string | null;
  vehicle_bus_number: string | null;
  started_at: string | null;
  ended_at: string | null;
  sched_start: string | null;
  start_delay_s: number | null;
  duration_s: number | null;
  distance_km: number | null;
  top_speed_kmh: number | null;
  events: SevCounts;
  stops: StopsSummary | null;
  is_test: boolean;
  cells: Record<string, { status: string; min_from_start: number | null; vs_schedule_min: number | null; dwell_s: number | null }>;
}

export interface CompareResult {
  route: { id: string; name: string; color: string | null; total_km: number | null; est_minutes: number | null };
  days: number;
  stops: { stop_id: string; order: number | null; name: string | null }[];
  runs: CompareRun[];
  median_duration_s: number | null;
  not_started: { assignment_id: string; plan_date: string; driver_name: string | null; ref: string }[];
}

async function err(res: Response, fallback: string): Promise<Error> {
  try {
    const d = await res.json();
    if (typeof d?.detail === "string") return new Error(d.detail);
  } catch {
    /* not JSON */
  }
  return new Error(fallback);
}

function qs(o: Record<string, string | number | boolean | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "" && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export async function listTrips(q: TripQuery): Promise<TripList> {
  const res = await managerFetch(`/trip-records${qs({ ...q })}`);
  if (!res.ok) throw await err(res, "Could not load the trips.");
  return (await res.json()) as TripList;
}

export async function getTrip(ref: string): Promise<TripDetail | PlanDetail> {
  const res = await managerFetch(`/trip-records/${encodeURIComponent(ref)}`);
  if (!res.ok) throw await err(res, "Could not load the trip.");
  return (await res.json()) as TripDetail | PlanDetail;
}

/** A trip number (TR-1042, 1042), a full trip id or its first 8+ characters. */
export async function findTrip(q: string): Promise<{ id: string; code: string | null } | null> {
  const res = await managerFetch(`/trip-records/find${qs({ q })}`);
  if (res.status === 404) return null;
  if (!res.ok) throw await err(res, "Could not search.");
  return (await res.json()) as { id: string; code: string | null };
}

export async function getTrack(tripId: string, maxPoints = 9000): Promise<TripTrack> {
  const res = await managerFetch(`/trip-records/${tripId}/track${qs({ max_points: maxPoints })}`);
  if (!res.ok) throw await err(res, "Could not load the path.");
  return (await res.json()) as TripTrack;
}

export async function getLogs(
  tripId: string,
  kind: LogPage["kind"],
  o: { page?: number; page_size?: number; verdict?: string; source?: string; q?: string } = {},
): Promise<LogPage> {
  const res = await managerFetch(`/trip-records/${tripId}/logs/${kind}${qs(o)}`);
  if (!res.ok) throw await err(res, "Could not load the log.");
  return (await res.json()) as LogPage;
}

export async function compareRuns(routeId: string, days = 30): Promise<CompareResult> {
  const res = await managerFetch(`/trip-records/compare${qs({ route_id: routeId, days })}`);
  if (!res.ok) throw await err(res, "Could not compare the runs.");
  return (await res.json()) as CompareResult;
}

export async function addNote(ref: string, body: string): Promise<TripNote> {
  const res = await managerFetch(`/trip-records/${encodeURIComponent(ref)}/notes`, { method: "POST", body: JSON.stringify({ body }) });
  if (!res.ok) throw await err(res, "Could not save the note.");
  return (await res.json()) as TripNote;
}

export async function deleteNote(noteId: string): Promise<void> {
  const res = await managerFetch(`/trip-records/notes/${noteId}`, { method: "DELETE" });
  if (!res.ok) throw await err(res, "Could not delete the note.");
}

export async function setReviewed(tripId: string, reviewed: boolean, note?: string): Promise<{ reviewed_at: string | null; reviewed_by_name: string | null }> {
  const res = await managerFetch(`/trip-records/${tripId}/review`, { method: "POST", body: JSON.stringify({ reviewed, note: note || null }) });
  if (!res.ok) throw await err(res, "Could not save.");
  return (await res.json()) as { reviewed_at: string | null; reviewed_by_name: string | null };
}

async function download(path: string, fallbackName: string): Promise<void> {
  const res = await managerFetch(path);
  if (!res.ok) throw await err(res, "Could not export.");
  const cd = res.headers.get("content-disposition") || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = m?.[1] || fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function exportTrips(q: TripQuery, format: "csv" | "xlsx", lang: string): Promise<void> {
  const { page: _p, page_size: _s, ...rest } = q;
  return download(`/trip-records/export${qs({ ...rest, format, lang })}`, `trips.${format}`);
}

export function exportLog(tripId: string, kind: LogPage["kind"], o: { verdict?: string; source?: string; q?: string } = {}): Promise<void> {
  return download(`/trip-records/${tripId}/logs/${kind}/export${qs(o)}`, `trip-${kind}.csv`);
}

/** "TR-1042" for a row or a detail (null when the run never started). */
export const tripCode = (x: { code?: string | null; trip_no?: number | null }) => x.code ?? (x.trip_no ? `TR-${x.trip_no}` : null);

/** Link to a trip page; `event` opens it at that event (map + scrubber + timeline). */
export const tripHref = (ref: string, event?: string | null) =>
  `/manager/trips/${encodeURIComponent(ref)}${event ? `?event=${encodeURIComponent(event)}` : ""}`;
