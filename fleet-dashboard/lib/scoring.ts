// Driver evaluation API client (backend: routers/scoring.py).
import { managerFetch } from "./manager";

export type Kind = "driver" | "bus_driver" | "supervisor";
export type Bi = { ar: string; en: string };

export interface RankRow {
  kind: Kind;
  id: string;
  name: string;
  status: "rated" | "pending";
  score: number | null;
  stars: number | null;
  rank: number | null;
  rank_of: number | null;
  trend: "up" | "down" | "steady" | null;
  trend_delta: number | null;
  trips: number;
  days: number;
  min_trips: number | null;
  headline: Bi | null;
  cap: { severe: number; days: number; score: number } | null;
  computed_at: string | null;
}

export interface Overview {
  module: "university" | "school";
  kind: Kind;
  kinds: Kind[];
  week: string;
  week_end: string;
  weeks: string[];
  rows: RankRow[];
  computed_at: string | null;
  min_trips: number;
  preset: string;
}

export interface Factor extends Bi {
  crit: string;
  impact: number;
}

export interface Fact extends Bi {
  code: string;
  crit: string;
  impact: number;
  [k: string]: unknown;
}

export interface Decision extends Bi {
  code: string;
  [k: string]: unknown;
}

export interface TripRow {
  trip_id: string;
  date: string | null;
  started_at: string | null;
  route: string | null;
  status: "scored" | "excluded" | "measured";
  excluded: string[];
  total: number | null;
  criteria: Record<string, number>;
  facts: Fact[];
  decisions: Decision[];
}

export interface CriterionRow {
  key: string;
  name: Bi;
  score: number | null;
  raw: number | null;
  weight: number;
  impact: number;
  trips: number;
}

export interface Exclusion {
  id: string;
  trip_id: string | null;
  assignment_id: string | null;
  reason: string;
  created_by: string | null;
  created_at: string;
  restored_at: string | null;
  restored_by: string | null;
  restore_note: string | null;
}

export interface SubjectDetail {
  kind: Kind;
  id: string;
  name: string;
  module: string;
  week: string;
  current: RankRow | null;
  criteria: CriterionRow[];
  positive: Factor[];
  negative: Factor[];
  tips: Bi[];
  best: string[];
  worst: string[];
  missed: { assignment_id: string; date: string; start_time: string; route: string | null }[];
  series: { week: string; status: string; score: number | null; stars: number | null; rank: number | null; rank_of: number | null; trips: number }[];
  trips: TripRow[];
  exclusions: Exclusion[];
  window_weeks: number;
  prior: number;
  strictness: number;
}

export interface TripScoring {
  trip_id: string;
  measured: boolean;
  status?: string;
  module?: string;
  excluded?: ({ code: string } & Bi)[];
  totals?: Record<string, number | null>;
  criteria?: { key: string; name: Bi; score: number }[];
  facts?: Fact[];
  decisions?: Decision[];
  exclusions: Exclusion[];
  subjects?: { kind: Kind; id: string }[];
}

export interface Report {
  org: { name: string; module: string; logo_url: string | null };
  kind: Kind;
  kinds: Kind[];
  week: string;
  week_end: string;
  is_complete: boolean;
  weeks: string[];
  summary: {
    trips: number;
    excluded: number;
    people: number;
    rated: number;
    average: number | null;
    average_prev: number | null;
    on_time_start_pct: number | null;
    on_time_start_n: number;
    on_time_arrival_pct: number | null;
    arrivals_n: number;
    speeding: number;
    stops_missed: number;
  };
  eta: { status?: "ready" | "collecting"; pct?: number | null; n?: number; trend?: string | null; previous_pct?: number | null; [k: string]: unknown };
  ranking: RankRow[];
  pending: RankRow[];
  improved: RankRow[];
  attention: RankRow[];
  email: boolean;
  generated_at: string;
}

export interface Highlight {
  ready: boolean;
  kind?: Kind;
  week?: string;
  best?: RankRow | null;
  attention?: RankRow[];
  rated?: number;
  pending?: number;
}

export interface ScoringSettings {
  effective: Record<string, unknown> & { weights: Record<string, number>; preset: string };
  saved: Record<string, unknown>;
  presets: Record<string, Record<string, number>>;
  bounds: Record<string, [number, number]>;
  weight_bounds: [number, number];
  criteria: { key: string; group: string; name: Bi }[];
  owners: Record<string, string[]>;
  defaults: Record<string, unknown>;
  available: boolean;
}

async function err(res: Response, fallback: string): Promise<string> {
  try {
    const j = await res.json();
    if (typeof j?.detail === "string") return j.detail;
  } catch {
    /* ignore */
  }
  return fallback;
}

async function get<T>(path: string, fallback: string): Promise<T> {
  const res = await managerFetch(path);
  if (!res.ok) throw new Error(await err(res, fallback));
  return (await res.json()) as T;
}

export const getOverview = (kind?: Kind, week?: string) => {
  const q = new URLSearchParams();
  if (kind) q.set("kind", kind);
  if (week) q.set("week", week);
  return get<Overview>(`/scoring/overview?${q}`, "Could not load the evaluation.");
};

export const getSubject = (kind: Kind, id: string, week?: string) =>
  get<SubjectDetail>(`/scoring/subjects/${kind}/${id}${week ? `?week=${week}` : ""}`, "Could not load this evaluation.");

export const getTripScoring = (tripId: string) => get<TripScoring>(`/scoring/trips/${tripId}`, "Could not load the trip evaluation.");

export const getReport = (week?: string, kind?: Kind) => {
  const q = new URLSearchParams();
  if (week) q.set("week", week);
  if (kind) q.set("kind", kind);
  return get<Report>(`/scoring/report?${q}`, "Could not load the weekly report.");
};

export const getHighlight = () => get<Highlight>("/scoring/highlight", "Could not load the evaluation highlight.");

export const getScoringSettings = () => get<ScoringSettings>("/scoring/settings", "Could not load the evaluation settings.");

export async function saveScoringSettings(body: Record<string, unknown>): Promise<{ effective: ScoringSettings["effective"] }> {
  const res = await managerFetch("/scoring/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await err(res, "Could not save the evaluation settings."));
  return res.json();
}

export async function excludeFromScoring(body: { trip_id?: string; assignment_id?: string; reason: string }): Promise<void> {
  const res = await managerFetch("/scoring/exclusions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) throw new Error(await err(res, "Could not exclude it from the evaluation."));
}

export async function restoreExclusion(id: string, note?: string): Promise<void> {
  const res = await managerFetch(`/scoring/exclusions/${id}/restore`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note }) });
  if (!res.ok) throw new Error(await err(res, "Could not restore it."));
}

export async function recomputeScoring(): Promise<void> {
  const res = await managerFetch("/scoring/recompute", { method: "POST" });
  if (!res.ok) throw new Error(await err(res, "Could not recompute the evaluation."));
}

// ── formatting shared by the evaluation pages ──────────────────────────────

export function nf(lang: string, digits = 0): Intl.NumberFormat {
  return new Intl.NumberFormat(lang === "ar" ? "ar-EG" : "en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

export function bi(x: Bi | null | undefined, lang: string): string {
  if (!x) return "";
  return lang === "ar" ? x.ar : x.en;
}

export function weekRange(ws: string, lang: string): string {
  const a = new Date(`${ws}T12:00:00Z`);
  const b = new Date(a.getTime() + 6 * 86400000);
  const f = new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", { day: "numeric", month: "long", timeZone: "UTC" });
  return `${f.format(a)} – ${f.format(b)}`;
}

export function dayLabel(d: string | null, lang: string): string {
  if (!d) return "—";
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-EG" : "en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(
    new Date(`${d.slice(0, 10)}T12:00:00Z`),
  );
}
