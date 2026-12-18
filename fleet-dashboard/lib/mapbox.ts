import { runtimeEnv } from "@/lib/runtimeEnv";
// Mapbox helpers. The public token is read ONLY from the env var — never hardcoded.
export const MAPBOX_TOKEN = runtimeEnv("NEXT_PUBLIC_MAPBOX_TOKEN") ?? "";
export const hasMapboxToken = (): boolean => MAPBOX_TOKEN.length > 0;

// Default map center: Cairo / Giza. Mapbox uses [lng, lat] order.
export const CAIRO: [number, number] = [31.2357, 30.0444];

// Per-route line color. Brand green is the default when a route has none.
export const DEFAULT_ROUTE_COLOR = "#3AA76D";

// A readable, well-separated palette for the color picker + the all-routes
// overview (used to give uncolored routes distinct fallback colors).
export const ROUTE_PALETTE = [
  "#3AA76D", // brand green
  "#2563EB", // blue
  "#F59E0B", // amber
  "#EF4444", // red
  "#8B5CF6", // violet
  "#EC4899", // pink
  "#14B8A6", // teal
  "#F97316", // orange
  "#0EA5E9", // sky
  "#A3A635", // olive
];

/** A route's draw color: its own color, else a stable palette slot by index. */
export function routeColor(color: string | null | undefined, index = 0): string {
  return color || ROUTE_PALETTE[index % ROUTE_PALETTE.length];
}

export type LngLat = [number, number];
export type LineStringGeometry = { type: "LineString"; coordinates: LngLat[] };

export interface GeocodeResult {
  name: string; // short name
  place: string; // full place label
  center: LngLat; // [lng, lat]
}

/** Forward geocoding biased to Egypt + Cairo. Returns up to 5 candidates. */
export async function geocodePlace(query: string): Promise<GeocodeResult[]> {
  const q = query.trim();
  if (!q || !hasMapboxToken()) return [];
  const url =
    `https://api.mapbox.com/geocoding/v5/mapbox.places/${encodeURIComponent(q)}.json` +
    `?access_token=${MAPBOX_TOKEN}&country=eg&proximity=${CAIRO[0]},${CAIRO[1]}&limit=5`;
  try {
    const res = await fetch(url);
    if (!res.ok) return [];
    const data = await res.json();
    return (data.features ?? []).map(
      (f: { text: string; place_name: string; center: LngLat }) => ({
        name: f.text,
        place: f.place_name,
        center: f.center,
      }),
    );
  } catch {
    return [];
  }
}

/** Reverse geocoding — best-effort short name for a dropped point. */
export async function reverseGeocode(lng: number, lat: number): Promise<string | null> {
  if (!hasMapboxToken()) return null;
  const url =
    `https://api.mapbox.com/geocoding/v5/mapbox.places/${lng},${lat}.json` +
    `?access_token=${MAPBOX_TOKEN}&types=poi,address,neighborhood,place&limit=1`;
  try {
    const res = await fetch(url);
    if (!res.ok) return null;
    const data = await res.json();
    return data.features?.[0]?.text ?? null;
  } catch {
    return null;
  }
}

// --- Geometry helpers (nearest-route, distances) ----------------------------

/** Great-circle distance in metres between two [lng, lat] points. */
export function haversineMeters(a: LngLat, b: LngLat): number {
  const R = 6371000;
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(b[1] - a[1]);
  const dLng = toRad(b[0] - a[0]);
  const la1 = toRad(a[1]);
  const la2 = toRad(b[1]);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

/** Distance in metres from point p to the segment a-b (local equirectangular
 * projection around p, accurate for the short spans we compare). */
export function pointToSegmentMeters(p: LngLat, a: LngLat, b: LngLat): number {
  const mPerDegLat = 111320;
  const mPerDegLng = 111320 * Math.cos((p[1] * Math.PI) / 180);
  const xy = (c: LngLat): [number, number] => [(c[0] - p[0]) * mPerDegLng, (c[1] - p[1]) * mPerDegLat];
  const A = xy(a);
  const B = xy(b);
  const dx = B[0] - A[0];
  const dy = B[1] - A[1];
  const len2 = dx * dx + dy * dy || 1e-9;
  let t = (-A[0] * dx - A[1] * dy) / len2; // project origin (=p) onto A-B
  t = Math.max(0, Math.min(1, t));
  const cx = A[0] + t * dx;
  const cy = A[1] + t * dy;
  return Math.hypot(cx, cy);
}

/** Nearest route to a point: min point-to-line-segment distance across each
 * route's polyline. Returns the winning route id + its distance in metres. */
export function nearestRoute(
  point: LngLat,
  routes: { id: string; coords: LngLat[] }[],
): { id: string; meters: number } | null {
  let best: { id: string; meters: number } | null = null;
  for (const r of routes) {
    const cs = r.coords;
    if (cs.length === 0) continue;
    let m = cs.length === 1 ? haversineMeters(point, cs[0]) : Infinity;
    for (let i = 0; i < cs.length - 1; i++) m = Math.min(m, pointToSegmentMeters(point, cs[i], cs[i + 1]));
    if (best === null || m < best.meters) best = { id: r.id, meters: m };
  }
  return best;
}

/* eslint-disable @typescript-eslint/no-explicit-any */
/** Add a small white direction-arrow icon to the map (once). */
export function ensureArrowImage(map: any): void {
  if (map.hasImage?.("dir-arrow")) return;
  const size = 24;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, size, size);
  ctx.beginPath();
  ctx.moveTo(7, 5);
  ctx.lineTo(18, 12);
  ctx.lineTo(7, 19);
  ctx.closePath();
  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "rgba(0,0,0,0.65)";
  ctx.lineWidth = 2;
  ctx.fill();
  ctx.stroke();
  const img = ctx.getImageData(0, 0, size, size);
  try {
    map.addImage("dir-arrow", { width: size, height: size, data: new Uint8Array(img.data.buffer) });
  } catch {
    /* already added */
  }
}

/** Draw direction arrows along a line source (start→end), sharing its source. */
export function addArrowLayer(map: any, layerId: string, sourceId: string): void {
  ensureArrowImage(map);
  if (map.getLayer(layerId)) return;
  map.addLayer({
    id: layerId,
    type: "symbol",
    source: sourceId,
    layout: {
      "symbol-placement": "line",
      "symbol-spacing": 110,
      "icon-image": "dir-arrow",
      "icon-size": 0.7,
      "icon-rotation-alignment": "map",
      "icon-allow-overlap": true,
      "icon-ignore-placement": true,
    },
  });
}
/* eslint-enable @typescript-eslint/no-explicit-any */

export interface RouteSpur {
  /** index (in the `stopIdx` list given to getDirections) of the stop the loop is at */
  stop: number;
  /** extra metres the line drives to reach the stop and come back */
  extra_m: number;
  lng: number;
  lat: number;
}

export interface DirectionsResult {
  geometry: LineStringGeometry;
  km: number;
  minutes: number;
  /** U-turn loops the line makes AT a stop (the stop is on the far side of a
   * divided road, or on a road the route does not otherwise use). */
  spurs?: RouteSpur[];
  /** metres of out-and-back loops removed at stops (see trimStopLoops) */
  loops_removed_m?: number;
  /** distance (m) / duration (s) of each consecutive pair of points */
  legs?: { distance: number; duration: number }[];
  /** points the line makes a LONG detour to reach (a pin on a side road next to
   * the main road): index in the points list + the extra metres */
  detours?: { point: number; extra_m: number }[];
}

/** A leg is a detour when the road distance is far beyond the straight line. */
function findDetours(pts: [number, number][], legs: { distance: number }[]): { point: number; extra_m: number }[] {
  if (legs.length !== pts.length - 1) return [];
  const bad = legs.map((l, i) => {
    const straight = hav(pts[i], pts[i + 1]);
    return l.distance > Math.max(straight * 2.5, straight + 3000) ? l.distance - straight * 1.4 : 0;
  });
  const out: { point: number; extra_m: number }[] = [];
  for (let j = 1; j < pts.length - 1; j++) {
    if (bad[j - 1] > 0 && bad[j] > 0) out.push({ point: j, extra_m: Math.round(bad[j - 1] + bad[j]) });
  }
  bad.forEach((b, i) => {
    if (b > 0 && !out.some((o) => o.point === i || o.point === i + 1)) out.push({ point: i + 1, extra_m: Math.round(b) });
  });
  return out;
}

function hav(a: [number, number], b: [number, number]): number {
  const R = 6371000;
  const toR = Math.PI / 180;
  const dLat = (b[1] - a[1]) * toR;
  const dLng = (b[0] - a[0]) * toR;
  const x = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * toR) * Math.cos(b[1] * toR) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(x)));
}

interface Loop { i: number; j: number; stop: number; extra_m: number }

/**
 * Loops the drawn line makes AT a stop: the line comes back within 40 m of
 * where it already was after more than 200 m of driving, and a stop sits on
 * that loop. (A motorway interchange loop has no stop on it and is not flagged.)
 * On 2026-12-01 such loops added 2.2 km at one stop and 5.4 km at another.
 */
function findLoops(coords: [number, number][], stops: [number, number][]): Loop[] {
  const n = coords.length;
  if (n < 3 || !stops.length) return [];
  const cum = [0];
  for (let i = 1; i < n; i++) cum.push(cum[i - 1] + hav(coords[i - 1], coords[i]));
  const out: Loop[] = [];
  let i = 0;
  while (i < n) {
    let found = -1;
    for (let j = i + 1; j < n; j++) {
      const along = cum[j] - cum[i];
      if (along > 6000) break;
      if (along > 200 && hav(coords[i], coords[j]) < 40) found = j;
    }
    if (found < 0) { i++; continue; }
    let best = -1;
    let bestD = 60;
    stops.forEach((st, si) => {
      for (let k = i; k <= found; k++) {
        const d = hav(st, coords[k]);
        if (d < bestD) { bestD = d; best = si; }
      }
    });
    if (best >= 0) out.push({ i, j: found, stop: best, extra_m: Math.round(cum[found] - cum[i]) });
    i = found + 1;
  }
  return out;
}

function nearestOnLine(p: [number, number], coords: [number, number][], from: number, to: number): number {
  let best = Infinity;
  const k = 111320;
  const c = Math.cos((p[1] * Math.PI) / 180);
  for (let i = Math.max(0, from); i < Math.min(coords.length - 1, to); i++) {
    const ax = coords[i][0] * k * c, ay = coords[i][1] * k;
    const bx = coords[i + 1][0] * k * c, by = coords[i + 1][1] * k;
    const px = p[0] * k * c, py = p[1] * k;
    const dx = bx - ax, dy = by - ay;
    const l2 = dx * dx + dy * dy;
    const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2));
    best = Math.min(best, Math.hypot(px - (ax + t * dx), py - (ay + t * dy)));
  }
  return best;
}

/**
 * Remove the out-and-back loops Mapbox draws to touch a stop pin that sits
 * between two carriageways (or on a parallel service road), when the through
 * line still passes the stop within 60 m once the loop is gone. A loop that is
 * the ONLY way the line reaches its stop (the route uses another road there) is
 * kept and returned as a warning: only the admin can say which road is right.
 */
export function trimStopLoops(coords: [number, number][], stops: [number, number][]): { coords: [number, number][]; removed_m: number; spurs: RouteSpur[] } {
  let cur = coords;
  let removed = 0;
  for (let guard = 0; guard < 20; guard++) {
    const loops = findLoops(cur, stops);
    const cut = loops.find((lp) => {
      const cand = cur.slice(0, lp.i + 1).concat(cur.slice(lp.j + 1));
      return nearestOnLine(stops[lp.stop], cand, lp.i - 80, lp.i + 400) <= 60;
    });
    if (!cut) {
      return { coords: cur, removed_m: removed, spurs: loops.map((lp) => ({ stop: lp.stop, extra_m: lp.extra_m, lng: stops[lp.stop][0], lat: stops[lp.stop][1] })) };
    }
    cur = cur.slice(0, cut.i + 1).concat(cur.slice(cut.j + 1));
    removed += cut.extra_m;
  }
  return { coords: cur, removed_m: removed, spurs: [] };
}

/** Mapbox Directions accepts at most 25 coordinates per request. */
const MAX_COORDS = 25;

/** Split a coordinate list into requests of <= 25 that share their boundary point. */
function chunks(pts: [number, number][]): [number, number][][] {
  if (pts.length <= MAX_COORDS) return [pts];
  const out: [number, number][][] = [];
  let i = 0;
  while (i < pts.length - 1) {
    const part = pts.slice(i, i + MAX_COORDS);
    out.push(part);
    i += part.length - 1;
  }
  return out;
}

interface RawRoute {
  coords: [number, number][];
  distance: number;
  duration: number;
  legs: { distance: number; duration: number }[];
}

async function directionsRaw(pts: [number, number][], profile: "driving" | "driving-traffic", extra = "", overview = true): Promise<RawRoute | null> {
  const parts = chunks(pts);
  const out: RawRoute = { coords: [], distance: 0, duration: 0, legs: [] };
  for (const part of parts) {
    const path = part.map((c) => `${c[0]},${c[1]}`).join(";");
    const url =
      `https://api.mapbox.com/directions/v5/mapbox/${profile}/${path}` +
      `?geometries=geojson&overview=${overview ? "full" : "false"}${extra}&access_token=${MAPBOX_TOKEN}`;
    const res = await fetch(url);
    if (!res.ok) return null;
    const data = await res.json();
    const route = data.routes?.[0];
    if (!route) return null;
    if (overview) {
      const line = route.geometry.coordinates as [number, number][];
      out.coords = out.coords.length ? out.coords.concat(line.slice(1)) : line;
    }
    out.distance += route.distance;
    out.duration += route.duration;
    for (const l of route.legs ?? []) out.legs.push({ distance: l.distance, duration: l.duration });
  }
  return out;
}

/**
 * Driving directions through ALL the route's points in order (stops and
 * pass-through points), following streets; more than 25 points are routed in
 * several requests. Loops the line makes to touch a point are removed when the
 * through line still passes it (trimStopLoops); the ones that cannot be removed
 * come back as `spurs` (index = position in `coords`) so the editor can tell
 * the admin exactly which point to fix. `legs` = one per consecutive pair.
 */
export async function getDirections(coords: LngLat[], _stopIdx?: number[]): Promise<DirectionsResult | null> {
  if (coords.length < 2 || !hasMapboxToken()) return null;
  const pts = coords.map((c) => [c[0], c[1]] as [number, number]);
  try {
    const raw = await directionsRaw(pts, "driving");
    if (!raw) return null;
    const trimmed = trimStopLoops(raw.coords, pts);
    const km = Math.max(0, raw.distance - trimmed.removed_m) / 1000;
    const minutes = raw.distance > 0 ? (raw.duration / 60) * (km * 1000 / raw.distance) : raw.duration / 60;
    return {
      geometry: { type: "LineString", coordinates: trimmed.coords },
      km: Math.round(km * 100) / 100,
      minutes: Math.round(minutes),
      spurs: trimmed.spurs,
      loops_removed_m: trimmed.removed_m,
      legs: raw.legs,
      detours: findDetours(pts, raw.legs),
    };
  } catch {
    return null;
  }
}

/** Next working-day date (Egypt: Friday and Saturday are the weekend) as YYYY-MM-DD, Cairo. */
function nextWorkday(): string {
  const now = new Date();
  for (let add = 1; add <= 7; add++) {
    const d = new Date(now.getTime() + add * 86400000);
    const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit", weekday: "short" }).formatToParts(d);
    const wd = parts.find((p) => p.type === "weekday")?.value;
    if (wd === "Fri" || wd === "Sat") continue;
    const y = parts.find((p) => p.type === "year")?.value;
    const m = parts.find((p) => p.type === "month")?.value;
    const day = parts.find((p) => p.type === "day")?.value;
    return `${y}-${m}-${day}`;
  }
  return new Date().toISOString().slice(0, 10);
}

/**
 * Travel time of every consecutive pair of points, traffic-aware: Mapbox
 * driving-traffic with the typical traffic of a working day at `startHM`
 * (Cairo). Falls back to plain driving times when traffic is unavailable.
 */
export async function getLegTimes(coords: LngLat[], startHM?: string): Promise<{ legs: { distance: number; duration: number }[]; traffic: boolean } | null> {
  if (coords.length < 2 || !hasMapboxToken()) return null;
  const pts = coords.map((c) => [c[0], c[1]] as [number, number]);
  try {
    if (startHM && /^\d{2}:\d{2}$/.test(startHM)) {
      const t = await directionsRaw(pts, "driving-traffic", `&depart_at=${nextWorkday()}T${startHM}`, false);
      if (t && t.legs.length === pts.length - 1) return { legs: t.legs, traffic: true };
    }
    const t = await directionsRaw(pts, "driving-traffic", "", false);
    if (t && t.legs.length === pts.length - 1) return { legs: t.legs, traffic: true };
    const d = await directionsRaw(pts, "driving", "", false);
    if (d && d.legs.length === pts.length - 1) return { legs: d.legs, traffic: false };
  } catch {
    /* fall through */
  }
  return null;
}
