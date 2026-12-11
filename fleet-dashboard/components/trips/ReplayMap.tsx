"use client";

// Trip replay map — the planned route (dashed), the path really driven (brand
// green, red where it was above the limit in force), stretches without signal
// (grey dotted straight line: the bus was somewhere between those two points),
// the stops coloured by what happened there, every event pinned by severity,
// and the bus at the replay moment. Shared by the trip page and (next) the
// Alerts page's event-on-map.

import { useCallback, useEffect, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import MapView, { type MapboxMap } from "@/components/MapView";
import type { TripTrack } from "@/lib/trips";

export interface MapPin {
  id: string;
  lat: number;
  lng: number;
  color: string;
  title: string;
  /** Information-level events are drawn as small dots so warnings stand out. */
  minor?: boolean;
}
export interface MapStop {
  id: string;
  lat: number;
  lng: number;
  order: number | null;
  name: string | null;
  tone: "served" | "missed" | "pending" | "removed";
}

export const PATH = "#257c50";
export const OVER = "#cb3a2d";
export const PLAN = "#4a7eb0";
export const GAP = "#8a968f";
const LAYERS = ["rp-hl", "rp-hl-case", "rp-plan", "rp-path", "rp-over", "rp-gap", "rp-weak"];

/** Position of the bus at `ms`: interpolated between fixes, held at the last fix inside a gap. */
export function positionAt(track: TripTrack, ms: number): { lng: number; lat: number; i: number } | null {
  const n = track.t.length;
  if (!n) return null;
  if (ms <= track.t[0]) return { lng: track.lng[0], lat: track.lat[0], i: 0 };
  if (ms >= track.t[n - 1]) return { lng: track.lng[n - 1], lat: track.lat[n - 1], i: n - 1 };
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (track.t[mid] <= ms) lo = mid;
    else hi = mid;
  }
  if (track.t[hi] - track.t[lo] > track.gap_ms) return { lng: track.lng[lo], lat: track.lat[lo], i: lo };
  const f = (ms - track.t[lo]) / Math.max(1, track.t[hi] - track.t[lo]);
  return { lng: track.lng[lo] + (track.lng[hi] - track.lng[lo]) * f, lat: track.lat[lo] + (track.lat[hi] - track.lat[lo]) * f, i: lo };
}

export default function ReplayMap({
  track,
  geometry,
  stops = [],
  pins = [],
  cursor,
  focus,
  follow = false,
  onPinClick,
  onPathClick,
  className = "h-[460px]",
  interactive = true,
  fitTo,
  highlight,
}: {
  track: TripTrack | null;
  geometry?: { coordinates: [number, number][] } | null;
  stops?: MapStop[];
  pins?: MapPin[];
  cursor?: number | null;
  focus?: { lat: number; lng: number; key: string } | null;
  follow?: boolean;
  onPinClick?: (id: string) => void;
  onPathClick?: (ms: number) => void;
  className?: string;
  interactive?: boolean;
  /** frame these points instead of the whole trip (the Alerts page frames one event) */
  fitTo?: [number, number][] | null;
  /** One stretch of the drive (an event's start to end): drawn strong, the rest faded. */
  highlight?: { from: number; to: number } | null;
}) {
  const mapRef = useRef<MapboxMap | null>(null);
  const [ready, setReady] = useState(false);
  const busRef = useRef<mapboxgl.Marker | null>(null);
  const markersRef = useRef<mapboxgl.Marker[]>([]);
  const fitted = useRef(false);
  const data = useRef({ track, geometry, stops, pins, fitTo, cursor });
  data.current = { track, geometry, stops, pins, fitTo, cursor };
  const cb = useRef({ onPinClick, onPathClick });
  cb.current = { onPinClick, onPathClick };

  const draw = useCallback((map: MapboxMap) => {
    const { track, geometry, stops, pins, fitTo } = data.current;
    for (const id of LAYERS) {
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    }
    markersRef.current.forEach((m) => m.remove());
    markersRef.current = [];
    const bounds = new mapboxgl.LngLatBounds();

    if (geometry?.coordinates?.length && geometry.coordinates.length > 1) {
      map.addSource("rp-plan", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: geometry.coordinates } } });
      map.addLayer({ id: "rp-plan", type: "line", source: "rp-plan", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": PLAN, "line-width": 4, "line-opacity": 0.55, "line-dasharray": [1.5, 1.2] } });
      geometry.coordinates.forEach((c) => bounds.extend(c));
    }

    if (track && track.t.length > 1) {
      const segs: [number, number][][] = [];
      const over: [number, number][][] = [];
      const gaps: [number, number][][] = [];
      // Poor / stale fixes (low GPS accuracy) are drawn faintly: shown, never trusted.
      const weak: [number, number][][] = [];
      const tr = track.trust;
      let seg: [number, number][] = [[track.lng[0], track.lat[0]]];
      for (let i = 1; i < track.t.length; i++) {
        const a: [number, number] = [track.lng[i - 1], track.lat[i - 1]];
        const b: [number, number] = [track.lng[i], track.lat[i]];
        if (track.t[i] - track.t[i - 1] > track.gap_ms) {
          if (seg.length > 1) segs.push(seg);
          gaps.push([a, b]);
          seg = [b];
          continue;
        }
        if (tr && ((tr[i] ?? 0) >= 2 || (tr[i - 1] ?? 0) >= 2)) {
          if (seg.length > 1) segs.push(seg);
          weak.push([a, b]);
          seg = [b];
          continue;
        }
        seg.push(b);
        const va = track.kmh[i - 1], vb = track.kmh[i], la = track.limit[i - 1], lb = track.limit[i];
        if ((va != null && la != null && va > la) || (vb != null && lb != null && vb > lb)) over.push([a, b]);
      }
      if (seg.length > 1) segs.push(seg);
      map.addSource("rp-gap", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: gaps } } });
      map.addLayer({ id: "rp-gap", type: "line", source: "rp-gap", layout: { "line-cap": "round" }, paint: { "line-color": GAP, "line-width": 2.5, "line-dasharray": [0.2, 2] } });
      map.addSource("rp-weak", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: weak } } });
      map.addLayer({ id: "rp-weak", type: "line", source: "rp-weak", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": PATH, "line-width": 3, "line-opacity": 0.3 } });
      map.addSource("rp-path", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: segs } } });
      map.addLayer({ id: "rp-path", type: "line", source: "rp-path", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": PATH, "line-width": 4.5, "line-opacity": 0.95 } });
      map.addSource("rp-over", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: over } } });
      map.addLayer({ id: "rp-over", type: "line", source: "rp-over", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": OVER, "line-width": 5 } });
      for (let i = 0; i < track.t.length; i++) bounds.extend([track.lng[i], track.lat[i]]);
    }

    for (const s of stops) {
      if (s.lat == null || s.lng == null) continue;
      const el = document.createElement("div");
      const bg = s.tone === "served" ? PATH : s.tone === "missed" ? "#d68e1b" : s.tone === "removed" ? GAP : "#ffffff";
      const fg = s.tone === "pending" ? "#13251d" : "#fff";
      el.style.cssText = `min-width:20px;height:20px;padding:0 4px;border-radius:99px;background:${bg};border:2px solid #fff;color:${fg};font:600 11px/16px var(--font-ui),sans-serif;text-align:center;box-shadow:0 0 0 1px rgba(19,30,24,.25),0 1px 3px rgba(10,18,14,.3);font-variant-numeric:tabular-nums`;
      el.textContent = s.order != null ? String(s.order) : "•";
      el.title = s.name ?? "";
      markersRef.current.push(new mapboxgl.Marker({ element: el }).setLngLat([s.lng, s.lat]).setPopup(new mapboxgl.Popup({ offset: 12, closeButton: false }).setText(s.name ?? "")).addTo(map));
      bounds.extend([s.lng, s.lat]);
    }

    // Minor pins first, so warnings and serious events sit on top of them.
    for (const p of [...pins].sort((a, b) => Number(!!b.minor) - Number(!!a.minor))) {
      const el = document.createElement("button");
      el.type = "button";
      el.style.cssText = p.minor
        ? `width:8px;height:8px;border-radius:99px;background:${p.color};border:1.5px solid #fff;opacity:.9;cursor:pointer`
        : `width:14px;height:14px;border-radius:4px;transform:rotate(45deg);background:${p.color};border:2px solid #fff;box-shadow:0 0 0 1px rgba(19,30,24,.25),0 1px 4px rgba(10,18,14,.35);cursor:pointer`;
      el.title = p.title;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        cb.current.onPinClick?.(p.id);
      });
      markersRef.current.push(new mapboxgl.Marker({ element: el }).setLngLat([p.lng, p.lat]).addTo(map));
    }

    if (!busRef.current) {
      const el = document.createElement("div");
      el.style.cssText = "width:18px;height:18px;border-radius:99px;background:#13251d;border:3px solid #fff;box-shadow:0 0 0 1px rgba(19,30,24,.3),0 0 0 6px rgba(37,124,80,.22),0 2px 6px rgba(10,18,14,.4)";
      busRef.current = new mapboxgl.Marker({ element: el });
    }
    if (track && track.t.length) {
      // a redraw keeps the bus at the replay moment, not back at the start
      const at = data.current.cursor != null ? positionAt(track, data.current.cursor) : null;
      busRef.current.setLngLat(at ? [at.lng, at.lat] : [track.lng[0], track.lat[0]]).addTo(map);
    }

    const frame = fitTo && fitTo.length ? fitTo.reduce((b, c) => b.extend(c), new mapboxgl.LngLatBounds()) : bounds;
    if (!fitted.current && !frame.isEmpty()) {
      map.fitBounds(frame, { padding: 48, maxZoom: fitTo && fitTo.length ? 16 : 15, duration: 0 });
      fitted.current = true;
    }
  }, []);

  // draw when the data changes
  useEffect(() => {
    const map = mapRef.current;
    if (map && ready) draw(map);
  }, [ready, track, geometry, stops, pins, draw]);

  // one stretch strong, the rest of the drive faded
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const fade = (on: boolean) => {
      for (const [l, v] of [["rp-path", 0.95], ["rp-over", 1], ["rp-weak", 0.3], ["rp-plan", 0.55]] as const)
        if (map.getLayer(l)) map.setPaintProperty(l, "line-opacity", on ? v * 0.3 : v);
    };
    for (const id of ["rp-hl", "rp-hl-case"]) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource("rp-hl")) map.removeSource("rp-hl");
    const tr = data.current.track;
    if (!highlight || !tr || tr.t.length < 2) {
      fade(false);
      return;
    }
    const pts: [number, number][] = [];
    for (let i = 0; i < tr.t.length; i++) if (tr.t[i] >= highlight.from - 5000 && tr.t[i] <= highlight.to + 5000) pts.push([tr.lng[i], tr.lat[i]]);
    if (pts.length < 2) {
      fade(false);
      return;
    }
    fade(true);
    map.addSource("rp-hl", { type: "geojson", data: { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: pts } } });
    map.addLayer({ id: "rp-hl-case", type: "line", source: "rp-hl", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#ffffff", "line-width": 10 } });
    map.addLayer({ id: "rp-hl", type: "line", source: "rp-hl", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": OVER, "line-width": 6 } });
    map.fitBounds(pts.reduce((b, c) => b.extend(c), new mapboxgl.LngLatBounds()), { padding: 90, maxZoom: 16, duration: 600 });
  }, [highlight, ready, track]);

  // path click → seek to the nearest fix
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const h = (e: mapboxgl.MapMouseEvent) => {
      const tr = data.current.track;
      if (!tr || !cb.current.onPathClick) return;
      const f = map.queryRenderedFeatures(e.point, { layers: ["rp-path", "rp-over"].filter((l) => map.getLayer(l)) });
      if (!f.length) return;
      let best = -1, bd = Infinity;
      for (let i = 0; i < tr.t.length; i++) {
        const d = (tr.lng[i] - e.lngLat.lng) ** 2 + (tr.lat[i] - e.lngLat.lat) ** 2;
        if (d < bd) { bd = d; best = i; }
      }
      if (best >= 0) cb.current.onPathClick(tr.t[best]);
    };
    map.on("click", h);
    const enter = () => (map.getCanvas().style.cursor = "pointer");
    const leave = () => (map.getCanvas().style.cursor = "");
    for (const l of ["rp-path", "rp-over"]) {
      map.on("mouseenter", l, enter);
      map.on("mouseleave", l, leave);
    }
    return () => {
      map.off("click", h);
      for (const l of ["rp-path", "rp-over"]) {
        map.off("mouseenter", l, enter);
        map.off("mouseleave", l, leave);
      }
    };
  }, [ready]);

  // move the bus with the replay
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !track || cursor == null || !busRef.current) return;
    const p = positionAt(track, cursor);
    if (!p) return;
    busRef.current.setLngLat([p.lng, p.lat]);
    if (follow) map.easeTo({ center: [p.lng, p.lat], duration: 250 });
  }, [cursor, track, ready, follow]);

  // fly to a focused place (an event or a stop picked elsewhere)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !focus || highlight) return;
    map.flyTo({ center: [focus.lng, focus.lat], zoom: Math.max(map.getZoom(), 14), duration: 700 });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus, ready]);

  return (
    <MapView
      className={className}
      styleSwitcher
      interactive={interactive}
      onReady={(m) => {
        mapRef.current = m;
        setReady(true);
      }}
      onStyleChange={(m) => {
        if (ready) draw(m);
      }}
    />
  );
}
