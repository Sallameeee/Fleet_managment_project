// The transport module's data layer: types, calls, the shared day store and the
// timing rules the picker uses (the same rules as transport_rules.py, so what
// the screen says before a change is what the server says after it).

import { authFetch } from "@/lib/session";
import { localeFor, TZ } from "@/lib/time";

/* ---------------------------------------------------------------- types --- */
export type Off = { why: string; until?: string | null; from_min?: number | null; reason?: string | null; note?: string | null } | null;
export type Pt = { name: string; lat: number; lng: number; area?: boolean };   // area: the middle of a zone, not a stop on a street
export type Client = { id: string; name: string; contact_name?: string | null; contact_phone?: string | null; allow_mixing: boolean; notes?: string | null; active: boolean; archived?: boolean };
export type Shift = { id: string; name: string; start_min: number | null; end_min: number | null };
export type Line = { id: string; client_id: string | null; shift_id: string | null; code: string; name: string; days: number[]; min_seats: number | null; expected: number | null; price?: number | null; active: boolean; default_driver_id: string | null; default_vehicle_id: string | null; notes?: string | null };
export type Run = { id: string; line_id: string; direction: Dir; route_id: string | null; depart_min: number; duration_min: number; first: Pt | null; last: Pt | null; stops_n: number };
export type Dir = "in" | "out";
export type Driver = { id: string; name: string; phone: string | null; phone_norm?: string | null; status: "active" | "suspended" | "removed"; status_note?: string | null; employment: "employee" | "subcontractor" | null; contractor?: string | null; licence_type?: string | null; licence_expiry?: string | null; usual_vehicle_id?: string | null; home_name?: string | null; home_lat?: number | null; home_lng?: number | null; home_approx?: boolean | null; notes?: string | null; has_code?: boolean; code_set_at?: string | null; last_login_at?: string | null; app_seen_at?: string | null; off: Off;
  work_start_min?: number | null; work_start_max?: number | null; work_end_min?: number | null; work_end_max?: number | null; work_text?: string | null; name_aliases?: string[] | null; private_car?: boolean;
  areas?: Record<string, "own" | "never"> | null; hours_guess?: boolean | null };
/** A work site that sends a daily sheet, and the zones its people come from. */
export type Site = { id: string; name: string; words: string[]; lat: number | null; lng: number | null; address?: string | null; archived_at?: string | null };
export type Zone = { id: string; site_id: string; name: string; aliases: string[]; lat: number | null; lng: number | null; approx: boolean; always_with: string[]; fits_with: string[]; reserved?: boolean; reserved_name?: string | null; archived_at?: string | null };
export type SheetRules = { seats: number; bus_from: number; before_min: number; leave_within_min: number; cutoff_min: number; stop_min: number };
export type Bus = { id: string; no: string; plate: string | null; seats: number | null; model?: string | null; ownership?: string | null; contractor?: string | null; status: "active" | "maintenance" | "out" | "removed"; status_note?: string | null; licence_expiry?: string | null; off: Off };
export type Absence = { id: string; kind: "driver" | "vehicle"; subject_id: string; from_date: string; to_date: string | null; from_min?: number | null; reason: string | null; note: string | null; created_at?: string };
/** Who works in a driver's place on one day. */
export type StandIn = { driver_id: string; day: string; name: string; created_at: string };
export type Holiday = { id: string; day: string; name: string; client_id: string | null };
export type Pref = { id: string; kind: "prefer" | "avoid" | "never" | "note"; driver_id: string | null; vehicle_id: string | null; client_id: string | null; line_id: string | null; note: string | null; created_by_name?: string | null; created_at?: string };
export type DispatchRules = { soft_hours: number; hard_hours: number; handover_min: number; margin_min: number; drive_pct: number; car_riders?: number; hard_gap_min?: number; sites?: string[] };
export type Settings = { turnaround_min: number; rest_hours: number; day_hours: number; late_min: number; unconfirmed_min: number; prepare_hour: number; confirm_required: boolean; whatsapp: { on_publish: boolean; only_unconfirmed: boolean; remind_min: number }; device_silent_min: number; office_phone: string | null; currency: string; sheet: SheetRules; dispatch?: DispatchRules };
export type RefsRaw = { version: string | number; org: { name: string; is_demo: boolean }; settings: Settings; clients: Client[]; shifts: Shift[]; lines: Line[]; runs: Run[]; drivers: Driver[]; vehicles: Bus[]; absences: Absence[]; stand_ins?: StandIn[]; holidays: Holiday[]; prefs: Pref[]; sites?: Site[]; zones?: Zone[] };

export type Issue = { code: string; sev: "stop" | "empty" | "warn"; ok?: boolean; other?: string; gap?: number; need?: number; known?: boolean; usual?: string | null; why?: string; until?: string | null; reason?: string | null; note?: string | null; seats?: number; want?: number; expected?: number | null; type?: string; on?: string; hours?: number; side?: string };
export type Cover = { kind: "driver" | "swap" | "merged" | "helper"; from_driver_id?: string | null; reason?: string; by?: string; at?: string; ready_at?: string; merge_id?: string; for_line_id?: string; for_name?: string; late_min?: number };
export type Problem = { kind: string; note?: string | null; at: string; driver_id: string; resolved_at?: string | null };
export type Row = {
  id: string; line_id: string | null; run_id: string | null; client_id: string | null; direction: Dir; route_id: string | null; name: string | null; depart_min: number; duration_min: number; expected: number | null; min_seats: number | null;
  driver_id: string | null; vehicle_id: string | null; status: "planned" | "cancelled" | "merged"; cancel_reason?: string | null; source: string; locked: boolean; outside?: boolean; note: string | null; base: Partial<Row> | null; pub: Partial<Row> | null;
  published_at: string | null; sent_at: string | null; seen_at: string | null; confirmed_at: string | null; problem: Problem | null; cover: Cover | null; merge_id: string | null; outcome: "done" | "late" | "missed" | null; started_at: string | null; ended_at: string | null;
  trip_id: string | null; rev: number; ack: string[] | null; keep: Partial<Row> | null; sim?: boolean; facts?: Record<string, unknown> | null;
  site_id?: string | null; zone_ids?: string[] | null; import_id?: string | null; shift_min?: number | null; vehicle_kind?: "car" | "bus" | null; points?: { name: string; n: number }[] | null; duration_est?: boolean; sheet?: { date: string } | null;
};
/** Enough of a trip to say what it is called. */
export type Named = { name?: string | null; line_id?: string | null; site_id?: string | null; zone_ids?: string[] | null; client_id?: string | null } | null | undefined;
export type Counts = { total: number; ready: number; need: number; empty: number; impossible: number; cancelled: number };
export type DayOut = { date: string; revision: number; published_at: string | null; source_date: string | null; chosen: boolean; sim: boolean; refs: string | number; now: string; rows: Row[]; issues: Record<string, Issue[]>; counts: Counts; same?: boolean; ids?: string[]; batch?: string | null; removed?: string[]; result?: PublishResult };
export type PublishResult = { published: number; cancelled: number; left: { id: string; why: string[] }[]; drivers: number; whatsapp: { active: boolean; sent: number; failed: number; not_sent: number; off: boolean }; first: boolean };
export type Insights = { fam: Record<string, Record<string, number>>; load: Record<string, number>; rating: Record<string, number>; prev_last: Record<string, number>; next_first: Record<string, number> };
export type Change = { id?: string; set?: Partial<Row>; was?: Partial<Row>; new?: Partial<Row> & { line_id?: string } };
export type Scope = "on" | "day" | "until";
export type Why = { code: string; [k: string]: unknown };
export type Suggest = Record<string, { ids: string[]; driver?: { driver_id: string; vehicle_id: string | null; bus: string; fit: string; score: number; why: Why[] }[]; bus?: { vehicle_id: string; fit: string; spare: number; used: number }[] }>;

export type GpsState = "moving" | "stopped" | "offline";
/** A bus of the company's tracking account that is not on a trip now. `row` = the trip that says who drives it today. */
export type GpsBus = { v: string; state: GpsState; lat?: number; lng?: number; at?: string; ago_s?: number; kmh?: number | null; heading?: number | null; driver_id: string | null; row: string | null };
export type LiveState = {
  s: "upcoming" | "running" | "done" | "done_late" | "missed" | "cancelled" | "merged"; need?: string; open?: boolean; red?: boolean; late?: boolean; ok?: "sent" | "seen" | "confirmed";
  trip_id?: string; lat?: number | null; lng?: number | null; kmh?: number | null; heading?: number | null; at?: string | null; ago_s?: number | null; source?: "device" | "phone" | "itrack";
  /** What the vehicle's own tracking device says; `by_gps` = only the device is heard, the driver's app is silent. */
  gps?: GpsState; by_gps?: boolean;
  next?: { id: string; name: string; k: number; eta: string | null; planned: string | null; at_stop: boolean } | null; stops_n?: number; done_n?: number; delay_s?: number | null; pct?: number; end_eta?: string | null;
  lost?: boolean; not_moving?: boolean; still_s?: number; off_route?: boolean;
};
export type Attention = { id: string; kind: string; red: boolean; in_min: number; late_min?: number; problem?: string; note?: string; since?: string; why?: string; was?: string; other?: string; eta?: string; seen?: boolean };
export type Tally = { lines: number; open?: number; covered: number; uncovered: number; need: number; trips: number; done: number; late: number; running: number; upcoming: number; missed: number; confirmed: number; to_confirm: number };
export type TodayOut = { day: string; now: string; minute: number; revision: number; published_at: string | null; states: Record<string, LiveState>; attention: Attention[]; sum: Tally; parked: { v: string; lat: number; lng: number; at: string; kmh: number; heading: number | null; src: string }[]; gps?: GpsBus[]; extra: Row[] };

/* ---------------------------------------------------------------- calls --- */
export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}
const uiLang = () => (typeof document !== "undefined" && document.documentElement.lang === "ar" ? "ar" : "en");

export async function api<T>(path: string, opts: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  let res: Response;
  try {
    res = await authFetch("manager", `/transport${path}`, { method: opts.method ?? "GET", headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined, body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined, signal: opts.signal });
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw e;
    throw new ApiError(uiLang() === "ar" ? "لا يوجد اتصال بالخادم. حاول مرة أخرى." : "No connection to the server. Try again.", 0);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const d = (data as { detail?: unknown })?.detail;
    const l = uiLang();
    const msg = d && typeof d === "object" && !Array.isArray(d) && (d as Record<string, string>)[l] ? (d as Record<string, string>)[l] : typeof d === "string" ? d : l === "ar" ? "تعذر تنفيذ الطلب." : "The request failed.";
    throw new ApiError(msg, res.status, d);
  }
  return data as T;
}

export async function download(path: string, fallback: string): Promise<void> {
  const res = await authFetch("manager", `/transport${path}`);
  if (!res.ok) throw new ApiError(uiLang() === "ar" ? "تعذر تنزيل الملف." : "The file could not be downloaded.", res.status);
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? fallback;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

export const act = (path: string, body: unknown = {}, method = "POST") => api<Record<string, unknown>>(path, { method, body });

/* ------------------------------------------------------- reference data --- */
export class Refs {
  raw: RefsRaw;
  client: Map<string, Client>;
  line: Map<string, Line>;
  run: Map<string, Run>;
  driver: Map<string, Driver>;
  bus: Map<string, Bus>;
  shift: Map<string, Shift>;
  site: Map<string, Site>;
  zone: Map<string, Zone>;
  runsOf: Map<string, Run[]>;
  byRoute: Map<string, Run>;
  private withBus: Map<string, string>;
  constructor(raw: RefsRaw) {
    this.raw = raw;
    const m = <T extends { id: string }>(a: T[]) => new Map(a.map((x) => [x.id, x]));
    this.client = m(raw.clients);
    this.line = m(raw.lines);
    this.run = m(raw.runs);
    this.driver = m(raw.drivers);
    this.bus = m(raw.vehicles);
    this.shift = m(raw.shifts);
    this.site = m(raw.sites ?? []);
    this.zone = m(raw.zones ?? []);
    this.runsOf = new Map();
    this.byRoute = new Map();
    this.withBus = new Map(raw.lines.filter((l) => l.active && l.default_driver_id && l.default_vehicle_id).map((l) => [l.default_driver_id!, l.default_vehicle_id!]));
    for (const d of raw.drivers) if (d.usual_vehicle_id) this.withBus.set(d.id, d.usual_vehicle_id);
    for (const r of raw.runs) {
      this.runsOf.set(r.line_id, [...(this.runsOf.get(r.line_id) ?? []), r]);
      if (r.route_id) this.byRoute.set(r.route_id, r);
    }
  }
  /** The bus that goes with a driver: the one on their page, or the bus of the line they usually drive. */
  own(driverId: string | null | undefined): string | null { return driverId ? this.withBus.get(driverId) ?? null : null; }
  get drivers() { return this.raw.drivers.filter((d) => d.status !== "removed"); }
  get buses() { return this.raw.vehicles.filter((b) => b.status !== "removed"); }
  get sites() { return (this.raw.sites ?? []).filter((s) => !s.archived_at); }
  /** The work sites whose trips the system hands out to the drivers: the company's choice, or all of them. */
  get shared(): Site[] { const want = this.raw.settings.dispatch?.sites ?? [], got = this.sites.filter((s) => want.includes(s.id)); return got.length ? got : this.sites; }
  zonesOf(site: string) { return (this.raw.zones ?? []).filter((z) => z.site_id === site && !z.archived_at); }
  /** What to call a trip on every screen: its own name, its line's, its zones', its site's. */
  nameOf(r: Named): string {
    if (!r) return "";
    return r.name || this.line.get(r.line_id ?? "")?.name || this.zoneNames(r.zone_ids) || this.site.get(r.site_id ?? "")?.name || "";
  }
  zoneNames(ids: string[] | null | undefined): string { return (ids ?? []).map((i) => this.zone.get(i)?.name).filter(Boolean).join("، "); }
  /** Who a trip is for: the client, or the work site. */
  forOf(r: Named): string { return (r && (this.client.get(r.client_id ?? "")?.name || this.site.get(r.site_id ?? "")?.name)) || ""; }
  /** Everyone who usually drives this bus: two drivers may share one. */
  driversOf(busId: string | null | undefined): Driver[] { return busId ? this.drivers.filter((d) => d.usual_vehicle_id === busId) : []; }
  /** Where a trip begins and ends: its road's stops, or its zone's centre and its site. */
  endsOf(r: Row): { first: Pt | null; last: Pt | null } | undefined {
    if (r.route_id) return this.byRoute.get(r.route_id);
    const pt = (x?: Site | Zone): Pt | null => (x && x.lat != null && x.lng != null ? { name: x.name, lat: x.lat, lng: x.lng } : null);
    const site = pt(this.site.get(r.site_id ?? "")), zones = (r.zone_ids ?? []).map((i) => pt(this.zone.get(i))).filter((x): x is Pt => !!x);
    if (!this.site.has(r.site_id ?? "")) return undefined;
    const far = !zones.length ? null : !site ? zones[0] : zones.reduce((a, b) => ((b.lat - site.lat) ** 2 + (b.lng - site.lng) ** 2 > (a.lat - site.lat) ** 2 + (a.lng - site.lng) ** 2 ? b : a));
    const zone = far && { ...far, area: true };
    return r.direction === "in" ? { first: zone, last: site } : { first: site, last: zone };
  }
  get lines() { return this.raw.lines.filter((l) => l.active); }
  get clients() { return this.raw.clients.filter((c) => c.active && !c.archived); }
  /** The absence that covers the whole of that day; with a minute, also one that has begun by then. */
  absence(kind: "driver" | "vehicle", id: string, day: string, minute = 0, after?: string): Absence | undefined {
    return this.raw.absences.find((a) => (!after || (a.created_at ?? "") > after) && a.kind === kind && a.subject_id === id && a.from_date <= day && (!a.to_date || a.to_date >= day) && (a.from_min == null || a.from_date < day || minute > a.from_min));
  }
  standIn(id: string | null | undefined, day: string): StandIn | undefined { return (this.raw.stand_ins ?? []).find((s) => s.driver_id === id && s.day === day); }
  /** The same names as they are on one day: a driver whose place somebody took is called by both names. */
  on(day: string, name: (who: string, place: string) => string): Refs {
    const by = new Map((this.raw.stand_ins ?? []).filter((s) => s.day === day).map((s) => [s.driver_id, s.name]));
    return by.size ? new Refs({ ...this.raw, drivers: this.raw.drivers.map((d) => (by.has(d.id) ? { ...d, name: name(by.get(d.id)!, d.name) } : d)) }) : this;
  }
  driverOff(id: string | null | undefined, day: string, minute?: number): Off {
    const d = id ? this.driver.get(id) : undefined;
    if (!d || d.status === "removed") return { why: "left" };
    if (d.status === "suspended") return { why: "suspended", note: d.status_note };
    const s = this.standIn(d.id, day), a = this.absence("driver", d.id, day, minute, s?.created_at);       // somebody in his place makes up for what was written before
    return a ? { why: "leave", until: a.to_date, from_min: a.from_date === day ? a.from_min : null, reason: a.reason, note: a.note } : null;
  }
  busOff(id: string | null | undefined, day: string, minute?: number): Off {
    const b = id ? this.bus.get(id) : undefined;
    if (!b || b.status === "removed") return { why: "removed" };
    if (b.status === "maintenance" || b.status === "out") return { why: b.status, note: b.status_note };
    const a = this.absence("vehicle", b.id, day, minute);
    return a ? { why: "maintenance", until: a.to_date, from_min: a.from_date === day ? a.from_min : null, note: a.note ?? a.reason } : null;
  }
  pref(driver: string | null, line: string | null, client: string | null): Pref | null {
    if (!driver) return null;
    const rank = { never: 3, avoid: 2, prefer: 1, note: 0 };
    let best: Pref | null = null, key = -1;
    for (const p of this.raw.prefs) {
      if (p.driver_id !== driver || p.kind === "note") continue;
      const onLine = !!p.line_id && p.line_id === line, onClient = !!p.client_id && p.client_id === client && !p.line_id;
      if (!onLine && !onClient) continue;
      const k = rank[p.kind] * 2 + (onLine ? 1 : 0);
      if (k > key) { best = p; key = k; }
    }
    return best;
  }
  notes(line: string | null, client: string | null): Pref[] {
    return this.raw.prefs.filter((p) => p.kind === "note" && !p.driver_id && !p.vehicle_id && ((p.line_id && p.line_id === line) || (p.client_id && !p.line_id && p.client_id === client)));
  }
}

/* --------------------------------------------------------- timing rules --- */
export const LICENCE_SEATS: Record<string, number> = { third: 17, second: 26, first: 200, private: 9 };
export const endMin = (r: Pick<Row, "depart_min" | "duration_min">) => r.depart_min + r.duration_min;
export const alive = (r: Row) => r.status === "planned";
const rad = (d: number) => (d * Math.PI) / 180;
export function kmBetween(a?: { lat: number; lng: number } | null, b?: { lat: number; lng: number } | null): number | null {
  if (!a || !b) return null;
  const h = Math.sin(rad(b.lat - a.lat) / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lng - a.lng) / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(h));
}
export function driveMin(a?: Pt | null, b?: Pt | null, minute = 600): number | null {
  const km = kmBetween(a, b);
  if (km === null) return null;
  const road = km * 1.35, h = (minute % 1440) / 60;
  // to or from a work site's zone: the same estimate the plan was made with
  if (a?.area || b?.area) return road > 0.25 ? (road / ((h >= 7.5 && h < 10.5) || (h >= 14.5 && h < 19.5) ? 36 : h >= 6 && h < 23 ? 46 : 58)) * 60 : 0;
  const rush = (h >= 6.5 && h <= 9.5) || (h >= 15 && h <= 19);
  const v = (road < 6 ? 22 : road < 20 ? 30 : 46) * (rush ? 0.85 : 1.15);
  return road > 0.25 ? Math.max(2, (road / v) * 60) : 0;
}
export type Fit = { fit: "free" | "tight" | "busy"; other?: Row; gap?: number; need?: number };
/** Can someone whose day is `mine` also do `take`? */
export function fitOf(mine: Row[], take: Row[], refs: Refs, turn: number): Fit {
  let out: Fit = { fit: "free" };
  const place = (r: Row) => refs.endsOf(r);
  for (const t of take) {
    const clash = mine.find((m) => m.depart_min < endMin(t) && t.depart_min < endMin(m));
    if (clash) return { fit: "busy", other: clash };
    const before = mine.filter((m) => endMin(m) <= t.depart_min).sort((a, b) => endMin(b) - endMin(a))[0];
    const after = mine.filter((m) => m.depart_min >= endMin(t)).sort((a, b) => a.depart_min - b.depart_min)[0];
    for (const [a, b] of [before && ([before, t] as const), after && ([t, after] as const)].filter(Boolean) as (readonly [Row, Row])[]) {
      const off = a.site_id ? 1 : 0;                       // the length of a work site's trip is written in whole minutes, rounded up
      const need = (driveMin(place(a)?.last, place(b)?.first, endMin(a) - off) ?? 0) + turn;
      const gap = b.depart_min - endMin(a);
      if (gap + off < need - off / 2) out = { fit: "tight", other: b === t ? a : b, gap: Math.round(gap), need: Math.round(need) };
    }
  }
  return out;
}

/* ---------------------------------------------------------------- words --- */
export const fold = (s: string | null | undefined) =>
  (s ?? "").toLowerCase().replace(/[ً-ْـ]/g, "").replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").replace(/[٠-٩]/g, (c) => String("٠١٢٣٤٥٦٧٨٩".indexOf(c))).replace(/\s+/g, " ").trim();
/** Every typed word must be found (the start of a word counts more; used for ranking). */
export function match(hay: string, q: string): number {
  if (!q) return 1;
  let score = 0;
  for (const w of q.split(" ")) {
    const i = hay.indexOf(w);
    if (i < 0) return 0;
    score += i === 0 ? 3 : hay[i - 1] === " " ? 2 : 1;
  }
  return score;
}

/** Minute of the working day → "6:20 AM" / "٦:٢٠ ص"; after midnight it says so. */
/** Making a formatter is slow and the plan writes hundreds of times: each kind is made once. */
const made = new Map<string, Intl.DateTimeFormat>();
function df(locale: string, o: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const k = locale + JSON.stringify(o);
  let f = made.get(k);
  if (!f) made.set(k, (f = new Intl.DateTimeFormat(locale, o)));
  return f;
}
export function clock(min: number | null | undefined, lang: string): string {
  if (min === null || min === undefined || Number.isNaN(min)) return "–";
  const m = ((Math.round(min) % 1440) + 1440) % 1440;
  const d = new Date(Date.UTC(2026, 0, 1, Math.floor(m / 60), m % 60));
  return df(localeFor(lang), { hour: "numeric", minute: "2-digit", hour12: true, timeZone: "UTC" }).format(d);
}
export const toInput = (min: number) => `${String(Math.floor((min % 1440) / 60)).padStart(2, "0")}:${String(Math.round(min) % 60).padStart(2, "0")}`;
export function fromInput(v: string, near?: number): number | null {
  const m = /^(\d{1,2}):(\d{2})/.exec(v);
  if (!m) return null;
  const x = Number(m[1]) * 60 + Number(m[2]);
  return near !== undefined && near >= 1440 && x < 360 ? x + 1440 : x;
}
export function today(offset = 0): string {
  const d = new Date(Date.now() + offset * 86400000);
  return df("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}
/** The plan day it is now. Where the company works from sheets a day goes on until 3 AM: at 1 AM the night of the day before is still running, and "tomorrow" is the day that begins in two hours. */
export function workday(refs: Refs, offset = 0): string {
  return today(offset - (refs.sites.length ? (refs.raw.settings.sheet?.cutoff_min ?? 180) / 1440 : 0));
}
export function addDays(day: string, n: number): string {
  const d = new Date(day + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}
export function dayName(day: string, lang: string, opts: Intl.DateTimeFormatOptions = { weekday: "long", day: "numeric", month: "long" }): string {
  return df(localeFor(lang), { ...opts, timeZone: "UTC" }).format(new Date(day + "T12:00:00Z"));
}
/** 0 = Sunday … 6 = Saturday, as stored on a line. */
export const DAY_ORDER = [6, 0, 1, 2, 3, 4, 5];
export const dow = (day: string) => new Date(day + "T12:00:00Z").getUTCDay();
export function weekday(i: number, lang: string, style: "long" | "short" | "narrow" = "long"): string {
  return df(localeFor(lang), { weekday: style, timeZone: "UTC" }).format(new Date(Date.UTC(2026, 0, 4 + i, 12)));
}
export const shortName = (n?: string | null) => {
  const w = (n ?? "").trim().split(/\s+/);
  if (w.length <= 2) return w.join(" ");
  const a = /^(عبد|أبو|ابو)$/.test(w[0]) ? `${w[0]} ${w[1]}` : w[0];
  return `${a} ${w[w.length - 1]}`;
};
export const phoneShow = (p?: string | null) => (p ? p.replace(/^(\+?20|0020)?0?(1\d{9})$/, "0$2").replace(/^(\d{4})(\d{3})(\d{4})$/, "$1 $2 $3") : "");
