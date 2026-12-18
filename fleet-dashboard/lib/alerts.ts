// Alerts page (Task 5): the list with every filter, one alert's context, the
// actions that close the loop, the daily / weekly summary and the export.
// The list rows are the same AlertEvent the rest of the dashboard knows, with
// the outcome (handled / false alarm / test) and the trip-end summary added.

import { managerFetch, type AlertEvent, type Severity } from "@/lib/manager";
import { runtimeEnv } from "@/lib/runtimeEnv";

/** Feature flag (default ON): NEXT_PUBLIC_ALERTS_V2=0 brings the old list back. */
export const ALERTS_V2 = runtimeEnv("NEXT_PUBLIC_ALERTS_V2") !== "0";

export type Resolution = "handled" | "false_alarm" | "test";

export interface TripEndSummary {
  red: number;
  yellow: number;
  green: number;
  open: number;
  top: { type: string; label: string; label_ar: string; count: number }[];
}

export interface Alert extends AlertEvent {
  driver_id?: string | null;
  vehicle_id?: string | null;
  route_id?: string | null;
  peak_at?: string | null;
  peak_lat?: number | null;
  peak_lng?: number | null;
  end_lat?: number | null;
  end_lng?: number | null;
  last_seen_at?: string | null;
  updated_at?: string | null;
  levels?: Partial<Record<Severity, { at: string; by?: string; value?: number; lat?: number; lng?: number }>> | null;
  escalations?: { at: string; from?: Severity; to?: Severity; severity?: Severity }[] | null;
  resolution?: Resolution | null;
  resolved_at?: string | null;
  resolved_by_name?: string | null;
  resolution_note?: string | null;
  cause_label?: string | null;
  cause_label_ar?: string | null;
  trip_summary?: TripEndSummary | null;
}

export interface AlertQuery {
  severity?: string; // comma list
  type?: string; // comma list
  status?: "ongoing" | "ended" | "";
  resolution?: "open" | "closed" | "dismissed" | Resolution | "";
  driver_id?: string;
  vehicle_id?: string;
  route_id?: string;
  date_from?: string;
  date_to?: string;
  q?: string;
  sort?: "newest" | "oldest" | "severity" | "longest";
  is_read?: boolean;
}

export interface AlertAction {
  id: string;
  kind: string; // handled | false_alarm | test | reopened | note | read | called_driver | riders_notified | useful | not_useful
  note: string | null;
  actor_name: string | null;
  meta: Record<string, unknown> | null;
  created_at: string;
}

export interface StopAt {
  stop_id: string;
  order: number | null;
  name: string | null;
  planned_at: string | null;
  arrival?: string | null;
  delta_s: number | null;
  lat: number | null;
  lng: number | null;
}

export interface AlertContext {
  event_id: string;
  trip: null | {
    trip: { id: string; trip_no: number | null; code: string | null; status: string; started_at: string | null; ended_at: string | null };
    at: string;
    last_stop: StopAt | null;
    next_stop: StopAt | null;
    before_first_stop: boolean;
    stops_total: number;
    stops_served_by_then: number;
    running_late: null | { minutes: number | null; stop: string | null; event_id: string; severity?: Severity };
    riders: null | { module: "school" | "university"; boarded_by_then?: number; marked?: number; on_route: number };
    people: { driver?: { id: string; name: string | null; phone: string | null } | null; bus_driver?: { name: string | null; phone: string | null } | null };
    route: null | { id: string; name: string; color: string | null; geometry: { coordinates: [number, number][] } | null; speed_limit_kmh: number | null };
    stops: { stop_id: string; order: number | null; name: string | null; lat: number; lng: number; served: boolean; removed: boolean }[];
  };
  driver_history: null | {
    same_type_week: number;
    same_type_30d: number;
    this_in_week: number;
    ordinal_en: string;
    ordinal_ar: string;
    serious: boolean;
    red_30d: number;
    yellow_30d: number;
    week_start: string;
  };
  hotspot: null | {
    count: number;
    others: number;
    drivers: number;
    days: number;
    radius_m: number;
    window_days: number;
    is_hotspot: boolean;
    red: number;
    first: string | null;
  };
  actions: AlertAction[];
  /** Who was told about it, how and when (alert delivery). null on an older backend. */
  delivery?: import("./push").EventDelivery | null;
  cause: null | {
    code: string;
    basis: string | null;
    evidence: Record<string, unknown> | null;
    label_en: string;
    label_ar: string;
    text_en: string | null;
    text_ar: string | null;
  };
  ongoing: boolean;
  server_now: string;
}

export interface DigestData {
  kind: "day" | "week";
  from: string;
  to: string;
  counts: { red: number; yellow: number; green: number };
  previous: { red: number; yellow: number };
  by_type: { type: string; label: string; label_ar: string; count: number; red: number }[];
  open: number;
  open_red: number;
  handled: number;
  median_handle_s: number | null;
  ongoing: number;
  ongoing_red: number;
  trips: number;
  km: number;
  per_100km: number | null;
  drivers: { driver_id: string; name: string | null; trips: number; km: number; red: number; yellow: number; speeding: number; open: number; score: number; per_100km: number | null }[];
  places: { lat: number; lng: number; count: number; red: number; drivers: number; type: string; type_label: string; type_label_ar: string; event_id: string }[];
}

export interface TuningSuggestion {
  type: string;
  severity: Severity;
  label: string;
  label_ar: string;
  marked: number;
  not_useful: number;
  false_alarm: number;
  current: { value?: number | null; minutes?: number | null } | null;
  suggested: { value?: number | null; minutes?: number | null };
  patch: Record<string, unknown>;
  last_days: number;
  alerts_at_level: number;
  would_be_quieter: number;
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

function qs(o: object): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export async function listAlerts(q: AlertQuery, o: { limit?: number; offset?: number; updated_since?: string } = {}): Promise<{ events: Alert[]; has_more: boolean }> {
  const res = await managerFetch(`/events${qs({ ...q, limit: o.limit ?? 200, offset: o.offset ?? 0, updated_since: o.updated_since })}`);
  if (!res.ok) throw await err(res, "Could not load the alerts.");
  const d = await res.json();
  return { events: d.events as Alert[], has_more: !!d.has_more };
}

export async function getAlert(id: string): Promise<Alert> {
  const res = await managerFetch(`/events/${id}`);
  if (!res.ok) throw await err(res, "Could not load the alert.");
  return (await res.json()) as Alert;
}

export async function getAlertContext(id: string): Promise<AlertContext> {
  const res = await managerFetch(`/events/${id}/context`);
  if (!res.ok) throw await err(res, "Could not load the details.");
  return (await res.json()) as AlertContext;
}

async function post<T>(path: string, body: unknown, fallback: string): Promise<T> {
  const res = await managerFetch(path, { method: "POST", body: JSON.stringify(body) });
  if (!res.ok) throw await err(res, fallback);
  return (await res.json()) as T;
}

export const resolveAlert = (id: string, resolution: Resolution | "reopen", note?: string) =>
  post<Partial<Alert>>(`/events/${id}/resolve`, { resolution, note: note || null }, "Could not save.");

export const bulkAlerts = (ids: string[], action: "read" | Resolution | "reopen", note?: string) =>
  post<{ updated: number }>(`/events/bulk`, { ids, action, note: note || null }, "Could not save.");

export const noteAlert = (id: string, note: string) => post<AlertAction>(`/events/${id}/note`, { note }, "Could not save the note.");

export const feedbackAlert = (id: string, useful: boolean, note?: string) =>
  post<{ action: AlertAction; suggestion: TuningSuggestion | null }>(`/events/${id}/feedback`, { useful, note: note || null }, "Could not save.");

export const calledDriver = (id: string, who: "driver" | "bus_driver" = "driver") =>
  post<AlertAction>(`/events/${id}/called`, { who }, "Could not save.");

export const notifyRiders = (id: string, o: { message_en?: string; message_ar?: string; again?: boolean } = {}) =>
  post<{ channel: "parents" | "riders_app"; recipients: number; message_en: string; message_ar: string }>(
    `/events/${id}/notify-riders`,
    o,
    "Could not tell the riders.",
  );

export async function getDigest(period: "day" | "week", date?: string): Promise<DigestData> {
  const res = await managerFetch(`/events/digest${qs({ period, date })}`);
  if (!res.ok) throw await err(res, "Could not load the summary.");
  return (await res.json()) as DigestData;
}

export async function getTuning(): Promise<TuningSuggestion[]> {
  const res = await managerFetch(`/events/tuning`);
  if (!res.ok) return [];
  return ((await res.json()).suggestions ?? []) as TuningSuggestion[];
}

export const applyTuning = (type: string, severity: Severity) =>
  post<{ applied: TuningSuggestion }>(`/events/tuning/apply`, { type, severity }, "Could not change the setting.");

export async function exportAlerts(q: AlertQuery, format: "csv" | "xlsx", lang: string): Promise<void> {
  const res = await managerFetch(`/events/export${qs({ ...q, format, lang })}`);
  if (!res.ok) throw await err(res, "Could not export.");
  const cd = res.headers.get("content-disposition") || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = m?.[1] || `alerts.${format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
