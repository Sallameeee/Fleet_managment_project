"use client";

// The module's map. Everything on it is drawn by the map itself (no page
// elements), so 200 buses stay smooth: a dot where each bus is, an arrow for
// where it is heading, and its number on a plate that hides politely when the
// map is crowded. Buses glide between two positions instead of jumping.

import { Component, useCallback, useEffect, useRef, type ReactNode } from "react";
import type mapboxgl from "mapbox-gl";
import MapView from "@/components/MapView";
import { hasMapboxToken } from "@/lib/mapbox";
import { useT } from "@/lib/i18n";

export type BusTone = "ok" | "late" | "bad" | "idle" | "best" | "stop";
export type MapBus = { id: string; no: string; lat: number; lng: number; hd?: number | null; tone: BusTone; on?: boolean; dim?: boolean };
export type MapLine = { id: string; coords: [number, number][]; tone?: "main" | "soft" | "add" | "bad" | "old"; width?: number };
export type MapStop = { id: string; lat: number; lng: number; label?: string; tone?: "main" | "done" | "add" | "bad" | "soft" | "late"; big?: boolean };
export type Fit = { key: string; pts: [number, number][]; pad?: number | { top: number; bottom: number; left: number; right: number }; max?: number };

const C = {
  light: { ok: "#2b8f5a", late: "#b9770e", bad: "#c93f30", idle: "#8a978f", stop: "#3f74ad", best: "#2b8f5a", main: "#2b8f5a", soft: "#8fb8a1", add: "#2f6fb5", old: "#9aa69f", done: "#2b8f5a", plate: "#ffffff", ink: "#13251d", on: "#13251d", onInk: "#ffffff", halo: "#ffffff", text: "#24352c" },
  dark: { ok: "#4fc088", late: "#e2a53f", bad: "#ec6b5b", idle: "#75837b", stop: "#7fb0e6", best: "#4fc088", main: "#4fc088", soft: "#2f5e47", add: "#6aa5e8", old: "#5b6760", done: "#4fc088", plate: "#26302a", ink: "#eef4f0", on: "#eef4f0", onInk: "#13251d", halo: "#141a16", text: "#d8e2dc" },
};
const isLight = () => typeof document === "undefined" || document.documentElement.classList.contains("light");

/** A small rounded plate the map stretches around the number. */
function plate(fill: string, edge: string): { data: ImageData; opts: object } {
  const w = 44, h = 44, r = 10, c = document.createElement("canvas");
  c.width = w; c.height = h + 8;
  const g = c.getContext("2d")!;
  g.shadowColor = "rgba(10,18,14,.35)"; g.shadowBlur = 5; g.shadowOffsetY = 2;
  g.beginPath(); g.roundRect(4, 3, w - 8, h - 8, r); g.fillStyle = fill; g.fill();
  g.beginPath(); g.moveTo(w / 2 - 5, h - 6); g.lineTo(w / 2, h + 1); g.lineTo(w / 2 + 5, h - 6); g.closePath(); g.fill();
  g.shadowColor = "transparent"; g.lineWidth = 1.5; g.strokeStyle = edge; g.beginPath(); g.roundRect(4, 3, w - 8, h - 8, r); g.stroke();
  g.fillStyle = fill; g.fillRect(w / 2 - 4, h - 8, 8, 5);
  return { data: g.getImageData(0, 0, w, h + 8), opts: { pixelRatio: 2, stretchX: [[14, 15], [29, 30]], stretchY: [[14, 26]], content: [12, 8, 32, 34] } };
}
function arrow(fill: string, halo: string): ImageData {
  const s = 40, c = document.createElement("canvas");
  c.width = c.height = s;
  const g = c.getContext("2d")!;
  g.beginPath(); g.moveTo(20, 3); g.lineTo(28, 15); g.quadraticCurveTo(20, 10.5, 12, 15); g.closePath();
  g.lineJoin = "round"; g.lineWidth = 4; g.strokeStyle = halo; g.stroke(); g.fillStyle = fill; g.fill();
  return g.getImageData(0, 0, s, s);
}

const box = (pts: [number, number][]): [[number, number], [number, number]] => { const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]); return [[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]]; };

export default function FleetMap({ buses, lines = [], stops = [], fit, onPick, glide = 5200, className = "h-full w-full", switcher = false, onReady, plates = true, onMapClick, onStopMove }: {
  buses: MapBus[]; lines?: MapLine[]; stops?: MapStop[]; fit?: Fit | null; onPick?: (id: string | null) => void; glide?: number; className?: string; switcher?: boolean; onReady?: (m: mapboxgl.Map) => void; plates?: boolean; onMapClick?: (lng: number, lat: number) => void; onStopMove?: (id: string, lng: number, lat: number) => void;
}) {
  const { tx } = useT();
  const map = useRef<mapboxgl.Map | null>(null);
  const now = useRef({ buses, lines, stops, onPick, fit, glide, plates, onMapClick, onStopMove });
  now.current = { buses, lines, stops, onPick, fit, glide, plates, onMapClick, onStopMove };
  const pos = useRef(new Map<string, { fx: number; fy: number; tx: number; ty: number; t0: number; hd: number | null }>());
  const raf = useRef(0), last = useRef(0), fitted = useRef("");
  const open = useRef(fit?.pts.length ? box(fit.pts) : null);          // the first view, when it is known from the start

  const src = (id: string) => map.current?.getSource(id) as mapboxgl.GeoJSONSource | undefined;
  const drawBuses = useCallback((t: number): boolean => {
    let moving = false;
    const feats = now.current.buses.map((b) => {
      const p = pos.current.get(b.id) ?? { fx: b.lng, fy: b.lat, tx: b.lng, ty: b.lat, t0: t, hd: b.hd ?? null }; // just arrived, not placed yet
      const k = Math.min(1, (t - p.t0) / now.current.glide);
      if (k < 1 && (p.fx !== p.tx || p.fy !== p.ty)) moving = true;
      return { type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [p.fx + (p.tx - p.fx) * k, p.fy + (p.ty - p.fy) * k] }, properties: { id: b.id, no: b.no, tone: b.tone, hd: p.hd ?? 0, go: p.hd === null ? 0 : 1, on: b.on ? 1 : 0, dim: b.dim ? 1 : 0, rank: b.on ? 0 : { bad: 1, late: 2, best: 1, ok: 3, stop: 4, idle: 5 }[b.tone] } };
    });
    src("tr-buses")?.setData({ type: "FeatureCollection", features: feats });
    return moving;
  }, []);
  const loop = useCallback((t: number) => {
    raf.current = 0;
    if (t - last.current > 60) { last.current = t; if (!drawBuses(t)) return; }
    raf.current = requestAnimationFrame(loop);
  }, [drawBuses]);
  const kick = useCallback(() => { if (!raf.current) { last.current = 0; raf.current = requestAnimationFrame(loop); } }, [loop]);

  const drawRest = useCallback(() => {
    src("tr-lines")?.setData({ type: "FeatureCollection", features: now.current.lines.filter((l) => l.coords.length > 1).map((l) => ({ type: "Feature", geometry: { type: "LineString", coordinates: l.coords }, properties: { tone: l.tone ?? "main", w: l.width ?? 4 } })) });
    src("tr-stops")?.setData({ type: "FeatureCollection", features: now.current.stops.map((s) => ({ type: "Feature", geometry: { type: "Point", coordinates: [s.lng, s.lat] }, properties: { tone: s.tone ?? "main", label: s.label ?? "", big: s.big ? 1 : 0 } })) });
  }, []);
  const doFit = useCallback(() => {
    const f = now.current.fit, m = map.current;
    if (!f || !m || f.key === fitted.current || !f.pts.length) return;
    const first = !fitted.current;
    fitted.current = f.key;
    m.fitBounds(box(f.pts), { padding: f.pad ?? 60, maxZoom: f.max ?? 14, duration: first ? 0 : 900 });
  }, []);

  const setup = useCallback((m: mapboxgl.Map) => {
    map.current = m;
    const c = isLight() ? C.light : C.dark;
    if (m.getSource("tr-buses")) return;
    const img = (id: string, fill: string, edge: string) => { const p = plate(fill, edge); if (!m.hasImage(id)) m.addImage(id, p.data, p.opts as never); };
    img("pl-ok", c.plate, "rgba(120,140,130,.45)"); img("pl-idle", c.plate, "rgba(120,140,130,.3)"); img("pl-stop", c.plate, "rgba(120,140,130,.45)"); img("pl-late", isLight() ? "#a86a08" : "#d9992f", "rgba(0,0,0,.1)"); img("pl-bad", isLight() ? "#c23a2b" : "#e05f4e", "rgba(0,0,0,.1)"); img("pl-best", isLight() ? "#23804f" : "#46b67e", "rgba(0,0,0,.1)"); img("pl-on", c.on, "rgba(0,0,0,.1)");
    for (const k of ["ok", "late", "bad", "idle", "best", "stop"] as const) if (!m.hasImage(`ar-${k}`)) m.addImage(`ar-${k}`, arrow(c[k], c.halo), { pixelRatio: 2 });
    const empty = { type: "FeatureCollection" as const, features: [] };
    for (const s of ["tr-lines", "tr-stops", "tr-buses"]) m.addSource(s, { type: "geojson", data: empty });
    const tone = (keys: (keyof typeof c)[]) => ["match", ["get", "tone"], ...keys.flatMap((k) => [k, c[k]]), c.main] as never;
    m.addLayer({ id: "tr-line-case", type: "line", source: "tr-lines", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": c.halo, "line-width": ["+", ["get", "w"], 3.5], "line-opacity": 0.85 } });
    m.addLayer({ id: "tr-line", type: "line", source: "tr-lines", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": tone(["soft", "add", "bad", "old"]), "line-width": ["get", "w"] } });
    m.addLayer({ id: "tr-stop", type: "circle", source: "tr-stops", paint: { "circle-radius": ["case", ["==", ["get", "big"], 1], 6.5, 4.5], "circle-color": ["case", ["==", ["get", "tone"], "done"], c.main, c.halo], "circle-stroke-width": 2.5, "circle-stroke-color": tone(["soft", "add", "bad", "late"]) } });
    m.addLayer({ id: "tr-stop-label", type: "symbol", source: "tr-stops", minzoom: 9.5, layout: { "text-field": ["get", "label"], "text-size": 13, "text-font": ["DIN Pro Medium", "Arial Unicode MS Regular"], "text-anchor": "top", "text-offset": [0, 0.8], "text-optional": true, "text-max-width": 11 }, paint: { "text-color": c.text, "text-halo-color": c.halo, "text-halo-width": 1.6 } });
    const fade = ["case", ["==", ["get", "dim"], 1], 0.28, 1] as never;
    m.addLayer({ id: "tr-bus-arrow", type: "symbol", source: "tr-buses", filter: ["==", ["get", "go"], 1], layout: { "icon-image": ["concat", "ar-", ["get", "tone"]], "icon-rotate": ["get", "hd"], "icon-rotation-alignment": "map", "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": ["interpolate", ["linear"], ["zoom"], 9, ["case", ["==", ["get", "on"], 1], 1.5, 1], 13, ["case", ["==", ["get", "on"], 1], 1.9, 1.5]] }, paint: { "icon-opacity": fade } });
    m.addLayer({ id: "tr-bus-dot", type: "circle", source: "tr-buses", paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, ["case", ["==", ["get", "on"], 1], 6, 3.6], 13, ["case", ["==", ["get", "on"], 1], 8, 6]], "circle-color": tone(["ok", "late", "bad", "idle", "best", "stop"]), "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 9, 1.2, 13, 2], "circle-stroke-color": c.halo, "circle-opacity": fade, "circle-stroke-opacity": fade } });
    m.addLayer({ id: "tr-bus-plate", type: "symbol", source: "tr-buses", layout: { visibility: now.current.plates ? "visible" : "none", "icon-image": ["case", ["==", ["get", "on"], 1], "pl-on", ["concat", "pl-", ["get", "tone"]]], "icon-text-fit": "both", "icon-text-fit-padding": [2, 3, 2, 3], "text-field": ["get", "no"], "text-font": ["DIN Pro Bold", "Arial Unicode MS Bold"], "text-size": ["case", ["==", ["get", "on"], 1], 13.5, 12], "text-anchor": "bottom", "text-offset": [0, -1.15], "icon-allow-overlap": ["step", ["zoom"], false, 12.5, true] as never, "text-allow-overlap": ["step", ["zoom"], false, 12.5, true] as never, "symbol-sort-key": ["get", "rank"], "text-padding": 0, "icon-padding": 1 }, paint: { "text-color": ["case", ["==", ["get", "on"], 1], c.onInk, ["match", ["get", "tone"], "ok", c.ink, "stop", c.ink, "idle", c.idle, "#ffffff"]], "icon-opacity": fade, "text-opacity": fade } });
    drawRest();
    drawBuses(performance.now());
    doFit();
    kick();
  }, [drawBuses, drawRest, doFit, kick]);

  // new positions: glide from where each bus is drawn now
  useEffect(() => {
    const t = performance.now();
    const keep = new Set<string>();
    for (const b of buses) {
      keep.add(b.id);
      const p = pos.current.get(b.id);
      if (!p) pos.current.set(b.id, { fx: b.lng, fy: b.lat, tx: b.lng, ty: b.lat, t0: t, hd: b.hd ?? null });
      else {
        if (p.tx !== b.lng || p.ty !== b.lat) {
          const k = Math.min(1, (t - p.t0) / glide), x = p.fx + (p.tx - p.fx) * k, y = p.fy + (p.ty - p.fy) * k;
          const far = Math.abs(b.lng - x) + Math.abs(b.lat - y) > 0.03;
          Object.assign(p, { fx: far ? b.lng : x, fy: far ? b.lat : y, tx: b.lng, ty: b.lat, t0: t });
        }
        p.hd = b.hd ?? null;
      }
    }
    for (const id of [...pos.current.keys()]) if (!keep.has(id)) pos.current.delete(id);
    if (map.current?.getSource("tr-buses")) { drawBuses(t); kick(); }
  }, [buses, glide, drawBuses, kick]);
  useEffect(() => { if (map.current?.getSource("tr-lines")) drawRest(); }, [lines, stops, drawRest]);
  useEffect(() => { if (map.current?.getSource("tr-buses")) doFit(); }, [fit, doFit]);
  useEffect(() => { const m = map.current; if (m?.getLayer("tr-bus-plate")) m.setLayoutProperty("tr-bus-plate", "visibility", plates ? "visible" : "none"); }, [plates]);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  const ready = (m: mapboxgl.Map) => {
    setup(m);
    const hit = (e: mapboxgl.MapMouseEvent) => m.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ["tr-bus-plate", "tr-bus-dot"].filter((l) => m.getLayer(l)) })[0]?.properties?.id as string | undefined;
    const stopAt = (e: mapboxgl.MapMouseEvent) => m.queryRenderedFeatures([[e.point.x - 8, e.point.y - 8], [e.point.x + 8, e.point.y + 8]], { layers: ["tr-stop"].filter((l) => m.getLayer(l)) })[0]?.properties?.id as string | undefined;
    let moved = false;
    m.on("click", (e) => { if (moved) { moved = false; return; } now.current.onPick?.(hit(e) ?? null); if (now.current.onMapClick && !stopAt(e)) now.current.onMapClick(e.lngLat.lng, e.lngLat.lat); });
    // drag a stop to its right place
    m.on("mousedown", (e) => {
      const id = now.current.onStopMove && stopAt(e);
      if (!id) return;
      e.preventDefault();
      const drag = (ev: mapboxgl.MapMouseEvent) => {
        moved = true;
        now.current.stops = now.current.stops.map((s) => (s.id === id ? { ...s, lng: ev.lngLat.lng, lat: ev.lngLat.lat } : s));
        drawRest();
      };
      m.on("mousemove", drag);
      m.once("mouseup", (ev) => { m.off("mousemove", drag); if (moved) now.current.onStopMove?.(id, ev.lngLat.lng, ev.lngLat.lat); setTimeout(() => { moved = false; }, 0); });
    });
    m.on("mousemove", (e) => { m.getCanvas().style.cursor = now.current.onStopMove && stopAt(e) ? "grab" : now.current.onMapClick ? "crosshair" : now.current.onPick && hit(e) ? "pointer" : ""; });
    onReady?.(m);
  };
  const off = <div className={`grid place-items-center bg-sunken px-6 text-center text-muted ${className}`}>{tx("The map is not available on this device right now. Everything else works.", "الخريطة غير متاحة على هذا الجهاز الآن. باقي الصفحة يعمل كالمعتاد.")}</div>;
  if (!hasMapboxToken()) return off;
  return <MapGuard off={off}><MapView className={className} zoom={9.4} center={[31.32, 30.03]} styleSwitcher={switcher} early bounds={open.current} onReady={ready} onStyleChange={(m) => { if (map.current) setup(m); }} /></MapGuard>;
}

/** A computer that cannot draw a map (no graphics, no memory left) loses the map, never the page. */
class MapGuard extends Component<{ off: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? this.props.off : this.props.children; }
}
