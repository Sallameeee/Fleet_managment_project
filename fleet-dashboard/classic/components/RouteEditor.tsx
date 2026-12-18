"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import { createRoute, getLearnedTimes, updateRoute, type ManagerRoute, type RoutePoint } from "@/lib/manager";
import {
  reverseGeocode,
  getDirections,
  getLegTimes,
  type DirectionsResult,
  DEFAULT_ROUTE_COLOR,
  ROUTE_PALETTE,
} from "@/lib/mapbox";
import { parseHM } from "@/lib/routeTime";
import { localizeDigits } from "@/lib/time";
import {
  googleAutocomplete,
  googlePlaceDetails,
  hasGoogleKey,
  type Suggestion,
  type GoogleErrorCode,
} from "@/lib/google";
import { useT } from "@/lib/i18n";
import MapView, { type MapboxMap } from "@/classic/components/MapView";
import Button from "@/classic/components/Button";
import { runtimeEnv } from "@/lib/runtimeEnv";

/** Feature flags (ON unless set to "0"). */
const WAYPOINTS_ON = runtimeEnv("NEXT_PUBLIC_ROUTE_WAYPOINTS") !== "0";
const AUTOFILL_ON = runtimeEnv("NEXT_PUBLIC_SCHEDULE_AUTOFILL") !== "0";

/**
 * One point of the route, in order.
 *  stop      numbered; has a waiting time and a scheduled arrival time
 *  waypoint  "pass-through point (no stop)": only makes the line follow a road.
 *            Its stop data (name, arrival, waiting) is kept aside, so switching
 *            it back to a stop restores everything.
 */
interface EPoint {
  id: string; // local id
  sid?: string; // server id: keeps the point's identity (and its history) across saves and switches
  kind: "stop" | "waypoint";
  name: string;
  lng: number;
  lat: number;
  arrival: string; // "HH:MM"
  dwell: number;
  suggested?: boolean; // arrival filled with a suggestion the admin has not touched yet
}

type Menu = { id: string; lng: number; lat: number } | null;
type LineAdd = { lng: number; lat: number; insertAfter: number } | null;
type PendingAdd = { lng: number; lat: number } | null;
type Sugg = { hm: string; source: "traffic" | "road" | "history" };
type AutofillState = { status: "idle" | "working" | "ready" | "error" | "needStart"; traffic?: boolean; learned?: number };

let seedCounter = 0;
const seedId = () => `seed-${++seedCounter}`;

function hm(min: number): string {
  const m = ((Math.round(min) % 1440) + 1440) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
}

function fmtDurL(min: number, lang: string): string {
  const m = Math.max(0, Math.round(min));
  const h = Math.floor(m / 60);
  const r = m % 60;
  const txt = lang === "ar" ? (h > 0 ? `${h} س ${r} د` : `${r} د`) : h > 0 ? `${h}h ${r}m` : `${r}m`;
  return localizeDigits(txt, lang);
}

/** Index of the point a dragged / clicked line position belongs AFTER (the leg it is on). */
function legIndexAt(line: [number, number][], pts: EPoint[], lng: number, lat: number): number {
  if (pts.length < 2) return 0;
  if (line.length < 2) return 0;
  const k = Math.cos((lat * Math.PI) / 180);
  const d2 = (a: [number, number], x: number, y: number) => ((a[0] - x) * k) ** 2 + (a[1] - y) ** 2;
  let v = 0;
  let best = Infinity;
  line.forEach((c, i) => {
    const d = d2(c, lng, lat);
    if (d < best) { best = d; v = i; }
  });
  const marks: number[] = [];
  let from = 0;
  for (const p of pts) {
    let bi = from;
    let bd = Infinity;
    for (let i = from; i < line.length; i++) {
      const d = d2(line[i], p.lng, p.lat);
      if (d < bd) { bd = d; bi = i; }
    }
    marks.push(bi);
    from = bi;
  }
  let after = 0;
  for (let i = 0; i < marks.length - 1; i++) if (marks[i] <= v) after = i;
  return Math.max(0, Math.min(pts.length - 2, after));
}

function fromRoute(route?: ManagerRoute): EPoint[] {
  if (!route) return [];
  const pts: RoutePoint[] =
    route.points && route.points.length
      ? route.points
      : [...route.stops].sort((a, b) => a.stop_order - b.stop_order).map((s) => ({ ...s, kind: "stop" as const }));
  return pts.map((p) => {
    const aside = p.kind === "waypoint" ? p.aside ?? {} : {};
    return {
      id: seedId(),
      sid: p.id,
      kind: p.kind,
      name: p.name ?? "",
      lng: p.lng,
      lat: p.lat,
      arrival: ((p.kind === "waypoint" ? aside.arrival_time : p.arrival_time) ?? "").slice(0, 5),
      dwell: (p.kind === "waypoint" ? aside.dwell_minutes : p.dwell_minutes) ?? 4,
    };
  });
}

export default function RouteEditor({
  onClose,
  onSaved,
  route,
}: {
  onClose: () => void;
  /** Called with the created/updated route (so callers can pre-select it). */
  onSaved: (saved: ManagerRoute) => void;
  route?: ManagerRoute;
}) {
  const { t, lang } = useT();
  const editing = !!route;
  const L = (s: string) => localizeDigits(s, lang);

  const [name, setName] = useState(route?.name ?? "");
  const [startTime, setStartTime] = useState((route?.start_time ?? "").slice(0, 5));
  const [color, setColor] = useState(route?.color ?? DEFAULT_ROUTE_COLOR);
  const [points, setPoints] = useState<EPoint[]>(() => fromRoute(route));
  const [dir, setDir] = useState<DirectionsResult | null>(null);
  const [routing, setRouting] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [moveId, setMoveId] = useState<string | null>(null);
  const [openGroups, setOpenGroups] = useState<Set<string>>(new Set());

  const [menu, setMenu] = useState<Menu>(null);
  const [lineAdd, setLineAdd] = useState<LineAdd>(null);
  const [pendingAdd, setPendingAdd] = useState<PendingAdd>(null);
  const [overlayTick, setOverlayTick] = useState(0);
  const [endsHint, setEndsHint] = useState(false);

  const [addOpen, setAddOpen] = useState(!route || route.stops.length === 0);
  const [pickMode, setPickMode] = useState(false);
  const pickModeRef = useRef(false);
  pickModeRef.current = pickMode;

  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [searchErr, setSearchErr] = useState<GoogleErrorCode | null>(null);
  const [searching, setSearching] = useState(false);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [undo, setUndo] = useState<{ point: EPoint; index: number } | null>(null);

  const [sugg, setSugg] = useState<Record<string, Sugg>>({});
  const [autofill, setAutofill] = useState<AutofillState>({ status: "idle" });

  const mapRef = useRef<MapboxMap | null>(null);
  const [mapReady, setMapReady] = useState(false);
  const [styleVersion, setStyleVersion] = useState(0);
  const markersRef = useRef<Map<string, mapboxgl.Marker>>(new Map());
  const listRefs = useRef<Map<string, HTMLElement | null>>(new Map());
  const idRef = useRef(0);
  const pointsRef = useRef<EPoint[]>(points);
  pointsRef.current = points;
  const dirRef = useRef<DirectionsResult | null>(dir);
  dirRef.current = dir;
  const menuRef = useRef<Menu>(menu);
  menuRef.current = menu;
  const lineAddRef = useRef<LineAdd>(lineAdd);
  lineAddRef.current = lineAdd;
  const pendingAddRef = useRef<PendingAdd>(pendingAdd);
  pendingAddRef.current = pendingAdd;
  const colorRef = useRef(color);
  colorRef.current = color;
  const interactingRef = useRef(false);
  const dragSuppressRef = useRef(false);
  const lineDragRef = useRef<{ x: number; y: number; lng: number; lat: number; moved: boolean; marker?: mapboxgl.Marker } | null>(null);
  const newId = () => `p${++idRef.current}`;

  // Stop numbers (waypoints are not counted) and role labels by order of STOPS.
  const stopNo = useMemo(() => {
    const m = new Map<string, number>();
    let n = 0;
    points.forEach((p) => p.kind === "stop" && m.set(p.id, ++n));
    return m;
  }, [points]);
  const stopCount = stopNo.size;
  function roleLabel(p: EPoint): string | null {
    const n = stopNo.get(p.id);
    if (!n) return null;
    if (n === 1) return t("routes.startPoint");
    if (n === stopCount && stopCount > 1) return t("routes.endPoint");
    return null;
  }
  const isEnd = (idx: number) => idx === 0 || idx === points.length - 1;

  const closeOverlays = useCallback(() => {
    setMenu(null);
    setLineAdd(null);
    setPendingAdd(null);
    setPickMode(false);
  }, []);

  // ---- add / mutate points --------------------------------------------------
  const addStop = useCallback(
    async (lng: number, lat: number, presetName?: string) => {
      const id = newId();
      const fallback = `${t("routes.stop")} ${pointsRef.current.filter((p) => p.kind === "stop").length + 1}`;
      setPoints((s) => [...s, { id, kind: "stop", name: presetName || fallback, lng, lat, arrival: "", dwell: 4 }]);
      setSelectedId(id);
      if (!presetName) {
        const rn = await reverseGeocode(lng, lat);
        if (rn) setPoints((s) => s.map((st) => (st.id === id ? { ...st, name: rn } : st)));
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [t],
  );

  function updatePoint(id: string, patch: Partial<EPoint>) {
    setPoints((s) => s.map((st) => (st.id === id ? { ...st, ...patch } : st)));
  }
  function removePoint(id: string) {
    setPoints((s) => {
      const idx = s.findIndex((x) => x.id === id);
      if (idx >= 0) setUndo({ point: s[idx], index: idx });
      return s.filter((x) => x.id !== id);
    });
    if (selectedId === id) setSelectedId(null);
    setSugg((m) => {
      const c = { ...m };
      delete c[id];
      return c;
    });
  }
  function doUndo() {
    if (!undo) return;
    setPoints((s) => {
      const c = [...s];
      c.splice(Math.min(undo.index, c.length), 0, undo.point);
      return c;
    });
    setUndo(null);
  }

  /** A suggested arrival for the point at `idx` (it is becoming a stop): the
   * previous scheduled stop's departure + the drive time of the legs between. */
  function suggestArrival(idx: number, pts: EPoint[]): string {
    const legs = dirRef.current?.legs;
    if (!legs || legs.length !== pts.length - 1) return "";
    for (let j = idx - 1; j >= 0; j--) {
      const p = pts[j];
      if (p.kind !== "stop") continue;
      let base: number | null;
      if (j === 0) base = parseHM(startTime) ?? parseHM(p.arrival);
      else {
        const a = parseHM(p.arrival);
        base = a === null ? null : a + (p.dwell || 0);
      }
      if (base === null) return "";
      let secs = 0;
      for (let k = j; k < idx; k++) secs += legs[k]?.duration ?? 0;
      return hm(base + secs / 60);
    }
    return "";
  }

  /** ONE action, both directions, no dialog: the point keeps its place. */
  function toggleKind(id: string) {
    const cur = pointsRef.current;
    const idx = cur.findIndex((p) => p.id === id);
    if (idx < 0) return;
    if (isEndIdx(idx, cur.length)) {
      setEndsHint(true);
      window.setTimeout(() => setEndsHint(false), 3500);
      return;
    }
    const p = cur[idx];
    if (p.kind === "stop") {
      updatePoint(id, { kind: "waypoint", suggested: false }); // name / arrival / waiting stay aside
      setSugg((m) => {
        const c = { ...m };
        delete c[id];
        return c;
      });
      return;
    }
    const patch: Partial<EPoint> = { kind: "stop", dwell: p.dwell > 0 ? p.dwell : 4 };
    if (!p.arrival) {
      const s = suggestArrival(idx, cur);
      if (s) {
        patch.arrival = s;
        patch.suggested = true;
      }
    }
    if (!p.name.trim() || p.name === "…") {
      patch.name = "…";
      reverseGeocode(p.lng, p.lat).then((n) =>
        setPoints((s) => s.map((st) => (st.id === id ? { ...st, name: n || `${t("routes.stop")}` } : st))),
      );
    }
    updatePoint(id, patch);
    setSelectedId(id);
  }
  function isEndIdx(idx: number, n: number) {
    return idx === 0 || idx === n - 1;
  }

  // ---- marker context-menu actions -----------------------------------------
  function startMove(id: string) {
    setMenu(null);
    setSelectedId(id);
    setMoveId(id);
  }
  function duplicateAt(id: string) {
    const cur = pointsRef.current;
    const idx = cur.findIndex((x) => x.id === id);
    if (idx < 0) return;
    const orig = cur[idx];
    let { lng, lat } = orig;
    const map = mapRef.current;
    if (map) {
      const p = map.project([orig.lng, orig.lat]);
      const np = map.unproject([p.x + 30, p.y + 30]);
      lng = np.lng;
      lat = np.lat;
    }
    const cid = newId();
    const copy: EPoint = { id: cid, kind: orig.kind, name: orig.name, lng, lat, arrival: orig.arrival, dwell: orig.dwell };
    setPoints((s) => {
      const i = s.findIndex((x) => x.id === id);
      const c = [...s];
      c.splice(i < 0 ? c.length : i + 1, 0, copy);
      return c;
    });
    setSelectedId(cid);
    setMenu({ id: cid, lng, lat });
  }
  function removeFromMenu(id: string) {
    setMenu(null);
    removePoint(id);
  }

  // ---- line: "+" stop / pass-through point, or drag the line ----------------
  function insertAt(after: number, lng: number, lat: number, kind: "stop" | "waypoint") {
    const id = newId();
    setPoints((s) => {
      const c = [...s];
      c.splice(after + 1, 0, { id, kind, name: kind === "stop" ? "…" : "", lng, lat, arrival: "", dwell: 4 });
      return c;
    });
    setSelectedId(id);
    reverseGeocode(lng, lat).then((n) => n && setPoints((s) => s.map((st) => (st.id === id ? { ...st, name: n } : st))));
  }
  function confirmLineInsert(kind: "stop" | "waypoint") {
    const la = lineAddRef.current;
    if (!la) return;
    insertAt(la.insertAfter, la.lng, la.lat, kind);
    setLineAdd(null);
  }
  function confirmPendingAdd() {
    const pa = pendingAddRef.current;
    if (!pa) return;
    setPendingAdd(null);
    void addStop(pa.lng, pa.lat);
  }

  // ---- map ----------------------------------------------------------------
  const drawRoute = useCallback((map: MapboxMap, geometry: DirectionsResult["geometry"], lineColor: string) => {
    const data = { type: "Feature" as const, geometry, properties: {} };
    const src = map.getSource("route") as mapboxgl.GeoJSONSource | undefined;
    if (src) {
      src.setData(data as GeoJSON.Feature);
      if (map.getLayer("route-line")) map.setPaintProperty("route-line", "line-color", lineColor);
    } else {
      map.addSource("route", { type: "geojson", data: data as GeoJSON.Feature });
      map.addLayer({
        id: "route-line",
        type: "line",
        source: "route",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": lineColor, "line-width": 5, "line-opacity": 0.85 },
      });
      // A wide invisible layer makes the line easy to grab.
      map.addLayer({
        id: "route-hit",
        type: "line",
        source: "route",
        paint: { "line-color": "#000", "line-width": 18, "line-opacity": 0 },
      });
      map.on("mouseenter", "route-hit", () => (map.getCanvas().style.cursor = WAYPOINTS_ON ? "grab" : "copy"));
      map.on("mouseleave", "route-hit", () => (map.getCanvas().style.cursor = ""));
    }
  }, []);
  const clearRoute = useCallback((map: MapboxMap) => {
    if (map.getLayer("route-hit")) map.removeLayer("route-hit");
    if (map.getLayer("route-line")) map.removeLayer("route-line");
    if (map.getSource("route")) map.removeSource("route");
  }, []);

  function handleMapReady(map: MapboxMap) {
    mapRef.current = map;

    map.on("click", (e) => {
      if (interactingRef.current) return;
      if (pickModeRef.current) {
        setPickMode(false);
        void addStop(e.lngLat.lng, e.lngLat.lat);
        return;
      }
      if (menuRef.current || lineAddRef.current || pendingAddRef.current) {
        closeOverlays();
        return;
      }
      const onLine =
        map.getLayer("route-hit") && map.queryRenderedFeatures(e.point, { layers: ["route-hit"] }).length > 0;
      if (onLine) return;
      setPendingAdd({ lng: e.lngLat.lng, lat: e.lngLat.lat });
    });

    // Quick click on the line → "+ stop" / "+ pass-through point" for that stretch.
    map.on("click", "route-hit", (e) => {
      if (interactingRef.current) return;
      const base = pointsRef.current;
      if (base.length < 2) return;
      const line = (dirRef.current?.geometry.coordinates ?? []) as [number, number][];
      const insertAfter = legIndexAt(line, base, e.lngLat.lng, e.lngLat.lat);
      setMenu(null);
      setPendingAdd(null);
      setLineAdd({ lng: e.lngLat.lng, lat: e.lngLat.lat, insertAfter });
    });

    // Press and drag the line onto another road → a pass-through point is
    // created where you drop it (like dragging a route in Google Maps).
    if (WAYPOINTS_ON) {
      map.on("mousedown", "route-hit", (e) => {
        if (e.originalEvent.button !== 0 || pointsRef.current.length < 2) return;
        e.preventDefault(); // this press drags the line, not the map
        lineDragRef.current = { x: e.point.x, y: e.point.y, lng: e.lngLat.lng, lat: e.lngLat.lat, moved: false };
        const onMove = (ev: mapboxgl.MapMouseEvent) => {
          const d = lineDragRef.current;
          if (!d) return;
          if (!d.moved && Math.hypot(ev.point.x - d.x, ev.point.y - d.y) < 6) return;
          d.moved = true;
          interactingRef.current = true;
          map.getCanvas().style.cursor = "grabbing";
          if (!d.marker) {
            const el = document.createElement("div");
            el.style.cssText = `width:14px;height:14px;border-radius:9999px;background:#fff;border:3px solid ${colorRef.current};box-shadow:0 1px 4px rgba(0,0,0,.5)`;
            d.marker = new mapboxgl.Marker({ element: el }).setLngLat(ev.lngLat).addTo(map);
          } else d.marker.setLngLat(ev.lngLat);
        };
        const onUp = (ev: mapboxgl.MapMouseEvent) => {
          map.off("mousemove", onMove);
          map.off("mouseup", onUp);
          const d = lineDragRef.current;
          lineDragRef.current = null;
          map.getCanvas().style.cursor = "";
          if (!d) return;
          d.marker?.remove();
          if (!d.moved) return; // a plain click: the click handler offers "+"
          const line = (dirRef.current?.geometry.coordinates ?? []) as [number, number][];
          const after = legIndexAt(line, pointsRef.current, d.lng, d.lat);
          insertAt(after, ev.lngLat.lng, ev.lngLat.lat, "waypoint");
          window.setTimeout(() => (interactingRef.current = false), 80);
        };
        map.on("mousemove", onMove);
        map.on("mouseup", onUp);
      });
    }

    setMapReady(true);
  }

  function handleStyleChange(map: MapboxMap) {
    if (dir) drawRoute(map, dir.geometry, colorRef.current);
    setStyleVersion((n) => n + 1);
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeOverlays();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closeOverlays]);

  const coordKey = points.map((s) => `${s.id}:${s.lng.toFixed(5)},${s.lat.toFixed(5)}`).join(";");
  const markerKey = coordKey + "|" + points.map((p) => p.kind[0]).join("");

  // markers: numbered stops, small pass-through dots
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    markersRef.current.forEach((m) => m.remove());
    markersRef.current = new Map();
    points.forEach((s) => {
      const selected = s.id === selectedId;
      const el = document.createElement("div");
      let marker: mapboxgl.Marker;
      if (s.kind === "waypoint") {
        el.title = `${t("routes.kindWaypoint")}${s.name ? " · " + s.name : ""}`;
        el.style.cssText =
          `width:12px;height:12px;border-radius:9999px;background:#fff;border:3px solid ${color};` +
          `cursor:grab;box-shadow:${selected ? "0 0 0 3px rgba(253,230,138,.7)," : ""}0 1px 3px rgba(0,0,0,.45)`;
        marker = new mapboxgl.Marker({ element: el, draggable: true }).setLngLat([s.lng, s.lat]).addTo(map);
      } else {
        const moving = s.id === moveId;
        const ring = moving ? "#f59e0b" : selected ? "#fde68a" : "#fff";
        const glow = moving ? "0 0 0 4px rgba(245,158,11,.45)" : selected ? "0 0 0 3px rgba(253,230,138,.5)" : "0 0 0 0";
        el.textContent = L(String(stopNo.get(s.id) ?? ""));
        const role = roleLabel(s);
        el.title = role ? `${role} · ${s.name}` : s.name;
        el.style.cssText =
          `width:26px;height:26px;border-radius:9999px;background:${color};color:#fff;` +
          `display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;` +
          `cursor:${moving ? "grab" : "pointer"};border:2px solid ${ring};` +
          `box-shadow:${glow},0 1px 4px rgba(0,0,0,.4)`;
        marker = new mapboxgl.Marker({ element: el, draggable: moving }).setLngLat([s.lng, s.lat]).addTo(map);
      }
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (dragSuppressRef.current) {
          dragSuppressRef.current = false;
          return;
        }
        setSelectedId(s.id);
        setLineAdd(null);
        setPendingAdd(null);
        setMenu({ id: s.id, lng: s.lng, lat: s.lat });
      });
      marker.on("dragstart", () => {
        interactingRef.current = true;
        dragSuppressRef.current = true;
        setMenu(null);
      });
      marker.on("dragend", () => {
        const ll = marker.getLngLat();
        updatePoint(s.id, { lng: ll.lng, lat: ll.lat });
        setMoveId(null);
        window.setTimeout(() => {
          interactingRef.current = false;
          dragSuppressRef.current = false;
        }, 60);
      });
      markersRef.current.set(s.id, marker);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markerKey, selectedId, moveId, color, mapReady, styleVersion, lang]);

  // directions (reroute when a point is added / removed / moved)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    let cancelled = false;
    if (points.length >= 2) {
      setRouting(true);
      getDirections(points.map((p) => [p.lng, p.lat]))
        .then((d) => {
          if (cancelled) return;
          setDir(d);
          if (d) {
            drawRoute(map, d.geometry, colorRef.current);
            const b = new mapboxgl.LngLatBounds();
            points.forEach((s) => b.extend([s.lng, s.lat]));
            map.fitBounds(b, { padding: 70, maxZoom: 14, duration: 400 });
          }
        })
        .finally(() => !cancelled && setRouting(false));
    } else {
      setDir(null);
      clearRoute(map);
      if (points.length === 1) map.flyTo({ center: [points[0].lng, points[0].lat], zoom: 13 });
    }
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [coordKey, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    if (map && mapReady && map.getLayer("route-line")) map.setPaintProperty("route-line", "line-color", color);
  }, [color, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || (!menu && !lineAdd && !pendingAdd)) return;
    const onMove = () => setOverlayTick((n) => n + 1);
    map.on("move", onMove);
    return () => {
      map.off("move", onMove);
    };
  }, [menu, lineAdd, pendingAdd, mapReady]);

  useEffect(() => {
    if (selectedId) listRefs.current.get(selectedId)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [selectedId]);

  // ---- Google search --------------------------------------------------------
  useEffect(() => {
    if (!query.trim()) {
      setSuggestions([]);
      setSearchErr(null);
      return;
    }
    setSearching(true);
    const h = window.setTimeout(() => {
      googleAutocomplete(query).then(({ suggestions, error }) => {
        setSuggestions(suggestions);
        setSearchErr(error);
        setSearching(false);
      });
    }, 250);
    return () => window.clearTimeout(h);
  }, [query]);

  const searchErrMsg = (code: GoogleErrorCode): string =>
    ({
      "missing-key": t("routes.googleMissing"),
      "auth-failed": t("routes.search.errAuth"),
      "load-failed": t("routes.search.errLoad"),
      "request-denied": t("routes.search.errDenied"),
      unknown: t("routes.search.errUnknown"),
    })[code];

  async function pickSuggestion(s: Suggestion) {
    setSuggestions([]);
    setQuery("");
    const det = await googlePlaceDetails(s.placeId);
    if (!det) return;
    await addStop(det.lng, det.lat, det.name);
    mapRef.current?.flyTo({ center: [det.lng, det.lat], zoom: 14 });
  }

  // ---- reorder (whole points) -------------------------------------------------
  function movePoint(from: number, delta: number) {
    const to = from + delta;
    if (to < 0 || to >= pointsRef.current.length) return;
    setPoints((s) => {
      const c = [...s];
      const [moved] = c.splice(from, 1);
      c.splice(to, 0, moved);
      return c;
    });
  }
  const dragIndexRef = useRef<number | null>(null);
  function onListDrop(toIndex: number) {
    const from = dragIndexRef.current;
    dragIndexRef.current = null;
    if (from === null || from === toIndex) return;
    setPoints((s) => {
      const c = [...s];
      const [moved] = c.splice(from, 1);
      c.splice(toIndex, 0, moved);
      return c;
    });
  }

  // ---- auto-fill the schedule (secondary, suggestions only) -----------------
  async function runAutofill() {
    const start = parseHM(startTime);
    if (start === null) {
      setAutofill({ status: "needStart" });
      return;
    }
    const pts = pointsRef.current;
    if (pts.filter((p) => p.kind === "stop").length < 2) return;
    setAutofill({ status: "working" });
    const [legsRes, learned] = await Promise.all([
      getLegTimes(pts.map((p) => [p.lng, p.lat]), startTime),
      editing && route ? getLearnedTimes(route.id, startTime) : Promise.resolve(null),
    ]);
    if (!legsRes) {
      setAutofill({ status: "error" });
      return;
    }
    const learnedBy = new Map<string, number>();
    learned?.stretches.forEach((s) => learnedBy.set(`${s.from_stop_id}>${s.to_stop_id}`, s.median_s));
    const out: Record<string, Sugg> = {};
    let t0 = start; // the bus leaves the first stop at the start time
    let prevStop = 0;
    let usedHistory = false;
    let usedRoad = false;
    for (let i = 1; i < pts.length; i++) {
      const p = pts[i];
      if (p.kind !== "stop") continue;
      let secs = 0;
      for (let k = prevStop; k < i; k++) secs += legsRes.legs[k]?.duration ?? 0;
      let source: Sugg["source"] = legsRes.traffic ? "traffic" : "road";
      const a = pts[prevStop].sid;
      const b = p.sid;
      const hist = a && b ? learnedBy.get(`${a}>${b}`) : undefined;
      if (hist !== undefined) {
        secs = hist;
        source = "history";
        usedHistory = true;
      } else usedRoad = true;
      const arr = t0 + secs / 60;
      out[p.id] = { hm: hm(arr), source };
      t0 = Math.round(arr) + (p.dwell || 0);
      prevStop = i;
    }
    setSugg(out);
    setAutofill({ status: "ready", traffic: legsRes.traffic && usedRoad, learned: usedHistory ? learned?.trips_learned ?? 0 : 0 });
  }
  function applySugg(mode: "empty" | "all" | string) {
    setPoints((s) =>
      s.map((p) => {
        const g = sugg[p.id];
        if (!g || p.kind !== "stop") return p;
        if (mode === "all" || (mode === "empty" && !p.arrival) || mode === p.id) return { ...p, arrival: g.hm, suggested: false };
        return p;
      }),
    );
    if (mode === "all" || mode === "empty") {
      setSugg({});
      setAutofill({ status: "idle" });
    } else {
      setSugg((m) => {
        const c = { ...m };
        delete c[mode];
        return c;
      });
    }
  }
  const emptyWithSugg = points.filter((p) => p.kind === "stop" && !p.arrival && sugg[p.id]).length;

  // ---- save ----------------------------------------------------------------
  async function save() {
    if (!name.trim()) {
      setError(t("routes.needName"));
      return;
    }
    if (stopCount < 2) {
      setError(t("routes.needTwoStops"));
      return;
    }
    if (points[0]?.kind !== "stop" || points[points.length - 1]?.kind !== "stop") {
      setError(t("routes.endsMustBeStops"));
      return;
    }
    const empty = points.find(
      (s) => !Number.isFinite(s.lat) || !Number.isFinite(s.lng) || (s.kind === "stop" && s.name.trim() === "…"),
    );
    if (empty) {
      setSelectedId(empty.id);
      setError(t("routes.emptyStopName"));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      let order = 0;
      const stopsLegacy = points
        .filter((p) => p.kind === "stop")
        .map((s) => ({
          name: s.name.trim() || roleLabel(s) || `${t("routes.stop")} ${++order}`,
          lat: s.lat,
          lng: s.lng,
          stop_order: stopNo.get(s.id) ?? 0,
          dwell_minutes: s.dwell,
          arrival_time: s.arrival || null,
        }));
      const payload = {
        name: name.trim(),
        start_time: startTime || undefined,
        color,
        total_km: dir?.km,
        est_minutes: dir?.minutes,
        geometry: dir?.geometry,
        stops: stopsLegacy,
        points: points.map((p) => ({
          id: p.sid,
          kind: p.kind,
          name: p.kind === "stop" ? p.name.trim() || roleLabel(p) || `${t("routes.stop")} ${stopNo.get(p.id)}` : p.name.trim() || null,
          lat: p.lat,
          lng: p.lng,
          dwell_minutes: p.dwell,
          arrival_time: p.arrival || null,
        })),
      };
      const saved = editing && route ? await updateRoute(route.id, payload) : await createRoute(payload);
      onSaved(saved);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setSaving(false);
    }
  }

  // Between consecutive STOPS: drive time (Mapbox legs through the pass-through
  // points) and the scheduled gap.
  function gapInfo(fromIdx: number, toIdx: number) {
    const a = points[fromIdx];
    const b = points[toIdx];
    const legs = dir?.legs && dir.legs.length === points.length - 1 ? dir.legs : null;
    let drive: number | null = null;
    if (legs) {
      let secs = 0;
      for (let k = fromIdx; k < toIdx; k++) secs += legs[k].duration;
      drive = secs / 60;
    }
    const ma = fromIdx === 0 ? parseHM(startTime) ?? parseHM(a.arrival) : parseHM(a.arrival);
    const mb = parseHM(b.arrival);
    let gap: { text: string; invalid: boolean } | null = null;
    if (ma !== null && mb !== null) {
      const d = mb - ma;
      gap = d < 0 ? { text: t("routes.invalidArrival"), invalid: true } : { text: `+${fmtDurL(d, lang)}`, invalid: false };
    }
    return { drive, gap };
  }

  // ---- overlay geometry ----------------------------------------------------
  const map = mapRef.current;
  let menuPos: { x: number; y: number } | null = null;
  let linePos: { x: number; y: number } | null = null;
  let pendingPos: { x: number; y: number } | null = null;
  if (map && mapReady) {
    const cont = map.getContainer();
    const W = cont.clientWidth;
    const H = cont.clientHeight;
    if (menu) {
      const p = map.project([menu.lng, menu.lat]);
      const below = p.y < 84;
      menuPos = { x: Math.max(110, Math.min(W - 110, p.x)), y: below ? Math.min(H - 24, p.y + 24) : Math.max(24, p.y - 48) };
    }
    if (lineAdd) {
      const p = map.project([lineAdd.lng, lineAdd.lat]);
      const below = p.y < 84;
      linePos = { x: Math.max(110, Math.min(W - 110, p.x)), y: below ? Math.min(H - 24, p.y + 24) : Math.max(24, p.y - 48) };
    }
    if (pendingAdd) {
      const p = map.project([pendingAdd.lng, pendingAdd.lat]);
      pendingPos = { x: Math.max(20, Math.min(W - 20, p.x)), y: Math.max(20, Math.min(H - 20, p.y)) };
    }
  }
  const menuPoint = menu ? points.find((p) => p.id === menu.id) : undefined;
  const menuIdx = menu ? points.findIndex((p) => p.id === menu.id) : -1;

  const circleBtn =
    "flex h-11 w-11 items-center justify-center rounded-full border border-ink-700 bg-ink-900/95 text-white shadow-lg transition-colors hover:bg-ink-800 md:h-9 md:w-9";
  const circleAdd =
    "flex h-11 w-11 items-center justify-center rounded-full bg-brand text-xl font-bold leading-none text-white shadow-lg ring-2 ring-white transition hover:brightness-110 md:h-9 md:w-9 md:text-lg";
  const pillBtn =
    "flex h-11 items-center gap-1.5 whitespace-nowrap rounded-full border border-ink-700 bg-ink-900/95 px-3 text-xs font-medium text-white shadow-lg transition-colors hover:border-brand hover:bg-ink-800 md:h-9";

  const topHint = pickMode
    ? t("routes.pickHint")
    : moveId
      ? t("routes.moveHint")
      : pendingAdd
        ? t("routes.pendingAddHint")
        : WAYPOINTS_ON
          ? t("routes.mapHint2")
          : t("routes.mapHint");

  const usage = route?.usage;
  const routeLegsMinutes = dir?.minutes;

  // List rows: stops, and runs of consecutive pass-through points (grouped when > 2).
  type Row = { kind: "stop"; idx: number } | { kind: "wps"; idxs: number[]; key: string };
  const rows: Row[] = [];
  points.forEach((p, i) => {
    if (p.kind === "stop") rows.push({ kind: "stop", idx: i });
    else {
      const last = rows[rows.length - 1];
      if (last && last.kind === "wps") last.idxs.push(i);
      else rows.push({ kind: "wps", idxs: [i], key: p.id });
    }
  });

  const toggleIcon = (toStop: boolean) =>
    toStop ? (
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0Z" /><circle cx="12" cy="10" r="3" /></svg>
    ) : (
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><path d="M3 12h4M17 12h4" /></svg>
    );

  function waypointRow(i: number, nested: boolean) {
    const p = points[i];
    const selected = p.id === selectedId;
    return (
      <div
        key={p.id}
        ref={(el) => { listRefs.current.set(p.id, el); }}
        draggable
        onDragStart={() => (dragIndexRef.current = i)}
        onDragOver={(e) => e.preventDefault()}
        onDrop={() => onListDrop(i)}
        onClick={() => setSelectedId(p.id)}
        className={
          "flex items-center gap-2 rounded-md border border-dashed px-2 py-1 text-[11px] transition-colors " +
          (selected ? "border-brand/60 bg-brand/5" : "border-ink-800 hover:border-ink-700") +
          (nested ? " ms-3" : "")
        }
      >
        <span className="h-2.5 w-2.5 shrink-0 rounded-full border-2 bg-white" style={{ borderColor: color }} />
        <span className="min-w-0 flex-1 truncate text-slate-500" title={t("routes.waypointHint")}>
          {t("routes.kindWaypoint")}
          {p.name ? <span className="text-slate-600"> · {p.name}</span> : null}
        </span>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); toggleKind(p.id); }}
          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-ink-700 px-1.5 py-0.5 text-[10px] text-slate-300 hover:border-brand hover:text-white"
          title={t("routes.makeStop")}
        >
          {toggleIcon(true)} {t("routes.makeStopShort")}
        </button>
        <button onClick={(e) => { e.stopPropagation(); removePoint(p.id); }} className="shrink-0 rounded-md px-1.5 py-0.5 text-[11px] text-slate-500 hover:text-red-300" title={t("routes.remove")}>✕</button>
      </div>
    );
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-ink-950">
      <header className="flex items-center justify-between border-b border-ink-800 px-5 py-3">
        <h2 className="text-lg font-semibold text-white">{editing ? t("routes.editRoute") : t("routes.newRoute")}</h2>
        <button onClick={onClose} className="text-slate-400 hover:text-white" aria-label="Close">✕</button>
      </header>

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div className="flex h-[42dvh] min-w-0 shrink-0 flex-col md:h-auto md:flex-1">
          <div className="shrink-0 border-b border-ink-800 bg-ink-900/80 px-3 py-1.5 text-[11px] leading-snug text-slate-300 sm:text-xs">
            {topHint}
          </div>
          <div dir="ltr" className="relative min-h-0 flex-1">
            <MapView className="h-full w-full" styleSwitcher onReady={handleMapReady} onStyleChange={handleStyleChange} />

            {/* Point menu: the stop ⇄ pass-through switch is one tap, right on the point */}
            {menu && menuPos && menuPoint && (
              <div data-tick={overlayTick} className="absolute z-20 -translate-x-1/2 -translate-y-1/2" style={{ left: menuPos.x, top: menuPos.y }}>
                <div dir={lang === "ar" ? "rtl" : "ltr"} className="flex items-center gap-2 rounded-full bg-ink-900/95 p-1.5 shadow-2xl ring-1 ring-ink-700 backdrop-blur">
                  {WAYPOINTS_ON && (
                    <button
                      className={pillBtn + (isEnd(menuIdx) ? " opacity-50" : "")}
                      title={isEnd(menuIdx) ? t("routes.endsMustBeStops") : menuPoint.kind === "stop" ? t("routes.makeWaypoint") : t("routes.makeStop")}
                      onClick={(e) => { e.stopPropagation(); toggleKind(menuPoint.id); setMenu(null); }}
                    >
                      {toggleIcon(menuPoint.kind === "waypoint")}
                      {menuPoint.kind === "stop" ? t("routes.makeWaypointShort") : t("routes.makeStopShort")}
                    </button>
                  )}
                  {menuPoint.kind === "stop" && (
                    <>
                      <button className={circleBtn} title={t("routes.move")} aria-label={t("routes.move")} onClick={(e) => { e.stopPropagation(); startMove(menu.id); }}>
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="5 9 2 12 5 15" /><polyline points="9 5 12 2 15 5" /><polyline points="15 19 12 22 9 19" /><polyline points="19 9 22 12 19 15" /><line x1="2" y1="12" x2="22" y2="12" /><line x1="12" y1="2" x2="12" y2="22" /></svg>
                      </button>
                      <button className={circleBtn} title={t("routes.duplicate")} aria-label={t("routes.duplicate")} onClick={(e) => { e.stopPropagation(); duplicateAt(menu.id); }}>
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
                      </button>
                    </>
                  )}
                  <button className={circleBtn + " hover:bg-red-500/20"} title={t("routes.remove")} aria-label={t("routes.remove")} onClick={(e) => { e.stopPropagation(); removeFromMenu(menu.id); }}>
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#fca5a5" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="3 6 5 6 21 6" /><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg>
                  </button>
                </div>
                {endsHint && (
                  <div className="mt-1.5 max-w-[220px] rounded-md bg-ink-900/95 px-2 py-1 text-center text-[11px] text-amber-200 shadow-lg ring-1 ring-amber-500/40">{t("routes.endsMustBeStops")}</div>
                )}
              </div>
            )}

            {/* Line click → add a stop or a pass-through point on this stretch */}
            {lineAdd && linePos && (
              <div data-tick={overlayTick} className="absolute z-20 -translate-x-1/2 -translate-y-1/2" style={{ left: linePos.x, top: linePos.y }}>
                <div dir={lang === "ar" ? "rtl" : "ltr"} className="flex items-center gap-2 rounded-full bg-ink-900/95 p-1.5 shadow-2xl ring-1 ring-ink-700 backdrop-blur">
                  <button className={circleAdd} title={t("routes.addStopHere")} aria-label={t("routes.addStopHere")} onClick={(e) => { e.stopPropagation(); confirmLineInsert("stop"); }}>+</button>
                  {WAYPOINTS_ON && (
                    <button className={pillBtn} title={t("routes.waypointHint")} onClick={(e) => { e.stopPropagation(); confirmLineInsert("waypoint"); }}>
                      {toggleIcon(false)} {t("routes.addWaypointHere")}
                    </button>
                  )}
                </div>
              </div>
            )}

            {pendingAdd && pendingPos && (
              <button
                data-tick={overlayTick}
                onClick={(e) => { e.stopPropagation(); confirmPendingAdd(); }}
                title={t("routes.addStopHere")}
                aria-label={t("routes.addStopHere")}
                className={circleAdd + " absolute z-20 -translate-x-1/2 -translate-y-1/2"}
                style={{ left: pendingPos.x, top: pendingPos.y }}
              >
                +
              </button>
            )}

            {/* Legend: what the two kinds of point look like */}
            {WAYPOINTS_ON && points.some((p) => p.kind === "waypoint") && (
              <div dir={lang === "ar" ? "rtl" : "ltr"} className="pointer-events-none absolute bottom-2 start-2 z-10 flex items-center gap-3 rounded-lg bg-ink-900/85 px-2.5 py-1.5 text-[11px] text-slate-300 shadow ring-1 ring-ink-700">
                <span className="inline-flex items-center gap-1.5">
                  <span className="flex h-4 w-4 items-center justify-center rounded-full text-[9px] font-bold text-white" style={{ background: color }}>{L("1")}</span>
                  {t("routes.kindStop")}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full border-2 bg-white" style={{ borderColor: color }} />
                  {t("routes.kindWaypoint")}
                </span>
              </div>
            )}
          </div>
        </div>

        {/* Side panel */}
        <aside className="flex min-h-0 w-full flex-1 flex-col border-t border-ink-800 bg-ink-900/50 md:w-96 md:flex-none md:border-s md:border-t-0">
          <div className="flex-1 space-y-4 overflow-y-auto p-4 pb-4">
            <section className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{t("routes.basics")}</h3>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={t("routes.routeNamePh")}
                className="w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm text-slate-100 focus:border-brand focus:outline-none"
              />
              <label className="flex items-center justify-between gap-2 text-sm text-slate-300">
                <span>{t("routes.startTime")}</span>
                <input
                  type="time"
                  value={startTime}
                  onChange={(e) => setStartTime(e.target.value)}
                  className="rounded-lg border border-ink-700 bg-ink-850 px-2 py-1.5 text-sm text-slate-100 focus:border-brand focus:outline-none"
                />
              </label>
              <div className="space-y-1.5">
                <span className="block text-sm text-slate-300">{t("routes.color")}</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  {ROUTE_PALETTE.map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setColor(c)}
                      title={c}
                      aria-label={c}
                      className={"h-6 w-6 rounded-full border transition " + (color.toLowerCase() === c.toLowerCase() ? "border-white ring-2 ring-white" : "border-ink-700 hover:scale-110")}
                      style={{ background: c }}
                    />
                  ))}
                  <label className="relative h-6 w-6 cursor-pointer overflow-hidden rounded-full border border-ink-700" title={t("routes.customColor")}>
                    <input type="color" value={color} onChange={(e) => setColor(e.target.value)} className="absolute inset-0 h-full w-full cursor-pointer opacity-0" />
                    <span className="pointer-events-none absolute inset-0 flex items-center justify-center text-[11px] text-white" style={{ background: color }}>✎</span>
                  </label>
                </div>
              </div>
            </section>

            <section className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{t("routes.totals")}</h3>
              <div className="flex gap-2 text-xs">
                <div className="flex-1 rounded-lg border border-ink-800 bg-ink-900/40 px-3 py-2">
                  <div className="text-slate-500">{t("routes.totalKm")}</div>
                  <div className="text-sm font-semibold text-white">{routing ? t("routes.routing") : dir ? L(String(dir.km)) : "—"}</div>
                </div>
                <div className="flex-1 rounded-lg border border-ink-800 bg-ink-900/40 px-3 py-2">
                  <div className="text-slate-500">{t("routes.totalTime")}</div>
                  <div className="text-sm font-semibold text-white">{routing ? t("routes.routing") : routeLegsMinutes != null ? fmtDurL(routeLegsMinutes, lang) : "—"}</div>
                </div>
              </div>
              {!routing && dir?.spurs && dir.spurs.length > 0 && (
                <div role="alert" className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                  <div className="font-semibold">{t("routes.loopTitle")}</div>
                  <ul className="mt-1 list-disc space-y-0.5 ps-4">
                    {dir.spurs.map((sp, i) => {
                      const p = points[sp.stop];
                      const label = p ? (p.kind === "stop" ? p.name || `#${stopNo.get(p.id)}` : `${t("routes.kindWaypoint")}${p.name ? " · " + p.name : ""}`) : `#${sp.stop + 1}`;
                      return <li key={i}>{L(t("routes.loopAt").replace("{stop}", label).replace("{km}", (sp.extra_m / 1000).toFixed(1)))}</li>;
                    })}
                  </ul>
                  <div className="mt-1 text-amber-200/80">{t("routes.loopFix2")}</div>
                </div>
              )}
              {!routing && dir?.detours && dir.detours.length > 0 && (
                <div role="alert" className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                  <div className="font-semibold">{t("routes.detourTitle")}</div>
                  <ul className="mt-1 list-disc space-y-0.5 ps-4">
                    {dir.detours.map((d, i) => {
                      const p = points[d.point];
                      const label = p ? (p.kind === "stop" ? p.name || `#${stopNo.get(p.id)}` : `${t("routes.kindWaypoint")}${p.name ? " · " + p.name : ""}`) : `#${d.point + 1}`;
                      return (
                        <li key={i}>
                          <button type="button" className="text-start underline-offset-2 hover:underline" onClick={() => { if (p) { setSelectedId(p.id); mapRef.current?.flyTo({ center: [p.lng, p.lat], zoom: 15 }); } }}>
                            {L(t("routes.detourAt").replace("{point}", label).replace("{km}", (d.extra_m / 1000).toFixed(0)))}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                  <div className="mt-1 text-amber-200/80">{t("routes.detourFix")}</div>
                </div>
              )}
            </section>

            <section className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  {t("routes.stops")} ({L(String(stopCount))})
                </h3>
                <button
                  type="button"
                  onClick={() => { setAddOpen((o) => !o); setPickMode(false); }}
                  aria-expanded={addOpen}
                  className={"rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors " + (addOpen ? "border-brand bg-brand/15 text-white" : "border-ink-700 text-slate-300 hover:border-brand hover:text-white")}
                >
                  + {t("routes.addStop")}
                </button>
              </div>
              <p className="text-[10px] text-slate-600">{t("routes.scheduleHint")}</p>

              {/* Where this schedule applies (runs at other times / a trip running now) */}
              {usage && (usage.upcoming_runs > 0 || usage.active_trips > 0) && (
                <div className="space-y-1 rounded-lg border border-sky-500/30 bg-sky-500/5 px-2.5 py-1.5 text-[11px] text-sky-200">
                  {usage.start_times.length > 0 && (
                    <div>{L(t("routes.usageNote").replace("{times}", usage.start_times.join(lang === "ar" ? "، " : ", ")))}</div>
                  )}
                  {usage.active_trips > 0 && <div>{t("routes.activeNote")}</div>}
                </div>
              )}

              {/* Auto-fill: a clearly secondary action; results are suggestions only */}
              {AUTOFILL_ON && stopCount >= 2 && (
                <div className="space-y-1.5">
                  {autofill.status !== "ready" && (
                    <button
                      type="button"
                      onClick={runAutofill}
                      disabled={autofill.status === "working"}
                      className="inline-flex items-center gap-1.5 text-[11px] text-slate-400 underline-offset-2 hover:text-white hover:underline disabled:opacity-60"
                    >
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><polyline points="12 7 12 12 15 14" /></svg>
                      {autofill.status === "working" ? t("routes.autofillWorking") : t("routes.autofill")}
                    </button>
                  )}
                  {autofill.status === "needStart" && <p className="text-[11px] text-amber-300">{t("routes.autofillNeedStart")}</p>}
                  {autofill.status === "error" && <p className="text-[11px] text-amber-300">{t("routes.autofillFailed")}</p>}
                  {autofill.status === "ready" && (
                    <div className="space-y-1.5 rounded-lg border border-ink-700 bg-ink-900/70 px-2.5 py-2 text-[11px] text-slate-300">
                      <div>
                        {autofill.traffic
                          ? L(t("routes.autofillReady").replace("{time}", startTime))
                          : t("routes.autofillReadyNoTraffic")}
                        {autofill.learned ? L(t("routes.autofillHistory").replace("{n}", String(autofill.learned))) : ""}
                        {". "}
                        {t("routes.autofillNote")}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {emptyWithSugg > 0 && (
                          <button type="button" onClick={() => applySugg("empty")} className="rounded-md border border-brand/60 bg-brand/15 px-2 py-0.5 text-[11px] text-white hover:bg-brand/25">
                            {L(t("routes.autofillFillEmpty").replace("{n}", String(emptyWithSugg)))}
                          </button>
                        )}
                        <button type="button" onClick={() => applySugg("all")} className="rounded-md border border-ink-700 px-2 py-0.5 text-[11px] text-slate-200 hover:border-brand">
                          {t("routes.autofillReplaceAll")}
                        </button>
                        <button type="button" onClick={() => { setSugg({}); setAutofill({ status: "idle" }); }} className="px-1 text-[11px] text-slate-500 hover:text-white">
                          {t("routes.autofillDismiss")}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {addOpen && (
                <div className="space-y-2 rounded-lg border border-ink-700 bg-ink-900/60 p-2">
                  <div className="relative">
                    <input
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder={hasGoogleKey() ? t("routes.searchGoogle") : t("routes.googleMissing")}
                      disabled={!hasGoogleKey()}
                      autoFocus
                      className="w-full rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-sm text-slate-100 focus:border-brand focus:outline-none disabled:opacity-60"
                    />
                    {suggestions.length > 0 && (
                      <ul className="absolute z-10 mt-1 max-h-56 w-full overflow-auto rounded-lg border border-ink-700 bg-ink-900 shadow-xl">
                        {suggestions.map((s) => (
                          <li key={s.placeId}>
                            <button onClick={() => pickSuggestion(s)} className="block w-full px-3 py-2 text-start text-xs text-slate-200 hover:bg-ink-800">{s.description}</button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                  {searchErr && <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-1.5 text-[11px] text-amber-300">{searchErrMsg(searchErr)}</p>}
                  {!searchErr && searching && query.trim() && <p className="px-1 text-[11px] text-slate-500">{t("common.loading")}</p>}
                  {!searchErr && !searching && query.trim() && suggestions.length === 0 && <p className="px-1 text-[11px] text-slate-500">{t("routes.search.noResults")}</p>}
                  <button
                    type="button"
                    onClick={() => { setMenu(null); setLineAdd(null); setPendingAdd(null); setPickMode((p) => !p); }}
                    className={"flex w-full items-center justify-center gap-2 rounded-lg border px-3 py-2 text-sm transition-colors " + (pickMode ? "border-amber-400 bg-amber-500/15 text-amber-200" : "border-ink-700 text-slate-200 hover:border-brand hover:text-white")}
                  >
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0Z" /><circle cx="12" cy="10" r="3" /></svg>
                    {pickMode ? t("routes.pickHint") : t("routes.pickOnMap")}
                  </button>
                </div>
              )}

              {points.length === 0 && (
                <div className="rounded-lg border border-dashed border-ink-700 px-3 py-6 text-center text-xs text-slate-500">{t("routes.noStopsYet")}</div>
              )}

              <div className="space-y-0">
                {rows.map((row, ri) => {
                  if (row.kind === "wps") {
                    const open = openGroups.has(row.key) || row.idxs.length <= 2 || row.idxs.some((i) => points[i].id === selectedId);
                    return (
                      <div key={row.key} className="space-y-1 py-1 ps-2.5">
                        {open ? (
                          row.idxs.map((i) => waypointRow(i, false))
                        ) : (
                          <button
                            type="button"
                            onClick={() => setOpenGroups((g) => new Set(g).add(row.key))}
                            className="flex w-full items-center gap-2 rounded-md border border-dashed border-ink-800 px-2 py-1 text-start text-[11px] text-slate-500 hover:border-ink-700 hover:text-slate-300"
                          >
                            <span className="flex gap-0.5">{[0, 1, 2].map((k) => <span key={k} className="h-1.5 w-1.5 rounded-full border bg-white" style={{ borderColor: color }} />)}</span>
                            {L(t("routes.passesVia").replace("{n}", String(row.idxs.length)))}
                            <span className="ms-auto">▾</span>
                          </button>
                        )}
                      </div>
                    );
                  }
                  const i = row.idx;
                  const s = points[i];
                  const selected = s.id === selectedId;
                  const role = roleLabel(s);
                  const no = stopNo.get(s.id) ?? 0;
                  // next stop for the gap line
                  let nextStopIdx = -1;
                  for (let j = i + 1; j < points.length; j++) if (points[j].kind === "stop") { nextStopIdx = j; break; }
                  const gi = nextStopIdx > 0 ? gapInfo(i, nextStopIdx) : null;
                  const sg = sugg[s.id];
                  return (
                    <div key={s.id} ref={(el) => { listRefs.current.set(s.id, el); }}>
                      <div
                        draggable
                        onDragStart={() => (dragIndexRef.current = i)}
                        onDragOver={(e) => e.preventDefault()}
                        onDrop={() => onListDrop(i)}
                        onClick={() => setSelectedId(s.id)}
                        className={"rounded-lg border p-2 transition-colors " + (selected ? "border-brand bg-brand/10 ring-1 ring-brand/40" : "border-ink-800 hover:border-ink-700")}
                      >
                        <div className="flex items-center gap-2">
                          <span className="flex h-5 w-5 shrink-0 cursor-grab items-center justify-center rounded-full text-[10px] font-bold text-white" style={{ background: color }} title={t("routes.dragToReorder")}>{L(String(no))}</span>
                          {role && (
                            <span className={"shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-medium " + (no === 1 ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300" : "border-rose-500/40 bg-rose-500/10 text-rose-300")}>
                              {role}
                            </span>
                          )}
                          <input
                            value={s.name}
                            onChange={(e) => updatePoint(s.id, { name: e.target.value })}
                            placeholder={role ?? t("routes.stopNamePh")}
                            className="min-w-0 flex-1 rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-xs text-slate-100 focus:border-brand focus:outline-none"
                          />
                          <span className="flex shrink-0 flex-col">
                            <button type="button" aria-label="Move up" disabled={i === 0} onClick={(e) => { e.stopPropagation(); movePoint(i, -1); }} className="min-h-[22px] min-w-[34px] rounded-t-md border border-ink-700 px-2 text-[13px] leading-none text-slate-300 hover:border-brand hover:text-white disabled:opacity-30 md:min-h-0 md:min-w-0 md:px-1.5 md:text-[11px]">▲</button>
                            <button type="button" aria-label="Move down" disabled={i === points.length - 1} onClick={(e) => { e.stopPropagation(); movePoint(i, 1); }} className="min-h-[22px] min-w-[34px] rounded-b-md border border-t-0 border-ink-700 px-2 text-[13px] leading-none text-slate-300 hover:border-brand hover:text-white disabled:opacity-30 md:min-h-0 md:min-w-0 md:px-1.5 md:text-[11px]">▼</button>
                          </span>
                          <button onClick={(e) => { e.stopPropagation(); removePoint(s.id); }} className="shrink-0 rounded-md border border-red-500/40 px-2.5 py-2 text-[12px] text-red-300 hover:bg-red-500/10 md:px-1.5 md:py-1 md:text-[10px]" title={t("routes.remove")}>✕</button>
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 ps-7 text-[11px] text-slate-500">
                          <label className="flex items-center gap-1">
                            {no === 1 ? t("routes.arrivalOptional") : t("routes.arrival")}
                            <input type="time" value={s.arrival} onChange={(e) => updatePoint(s.id, { arrival: e.target.value, suggested: false })} className={"rounded-md border bg-ink-850 px-1.5 py-0.5 text-[11px] text-slate-100 focus:border-brand focus:outline-none " + (s.suggested ? "border-sky-500/60" : "border-ink-700")} />
                          </label>
                          {s.suggested && <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-1.5 text-[10px] text-sky-300">{t("routes.suggested")}</span>}
                          <label className="flex items-center gap-1">
                            {t("routes.dwellMin")}
                            <input type="number" min={0} value={s.dwell} onChange={(e) => updatePoint(s.id, { dwell: Number(e.target.value) || 0 })} className="w-14 rounded-md border border-ink-700 bg-ink-850 px-1.5 py-0.5 text-[11px] text-slate-100 focus:border-brand focus:outline-none" />
                          </label>
                          {WAYPOINTS_ON && (
                            <button
                              type="button"
                              disabled={isEnd(i)}
                              onClick={(e) => { e.stopPropagation(); toggleKind(s.id); }}
                              title={isEnd(i) ? t("routes.endsMustBeStops") : t("routes.makeWaypoint")}
                              className="ms-auto inline-flex items-center gap-1 rounded-md px-1 py-0.5 text-[10px] text-slate-500 hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
                            >
                              {toggleIcon(false)} {t("routes.makeWaypointShort")}
                            </button>
                          )}
                        </div>
                        {sg && sg.hm !== s.arrival && (
                          <div className="mt-1 flex items-center gap-2 ps-7 text-[11px]">
                            <button type="button" onClick={(e) => { e.stopPropagation(); applySugg(s.id); }} className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-sky-200 hover:bg-sky-500/20">
                              {L(t("routes.useSuggestion").replace("{time}", sg.hm))}
                            </button>
                            <span className="text-slate-600">{sg.source === "history" ? t("routes.fromHistory") : sg.source === "traffic" ? t("routes.fromTraffic") : t("routes.fromRoad")}</span>
                          </div>
                        )}
                      </div>
                      {gi && ri < rows.length - 1 && (
                        <div className="flex items-center gap-2 py-1 ps-2.5 text-[10px]">
                          <span className="text-slate-600">⋮</span>
                          {gi.drive !== null && <span className="text-slate-500">{L(t("routes.drive").replace("{dur}", fmtDurL(gi.drive, lang)))}</span>}
                          {gi.gap && (
                            <span className={"rounded-full border px-2 py-0.5 " + (gi.gap.invalid ? "border-red-500/40 bg-red-500/10 text-red-300" : "border-ink-700 text-slate-400")}>↓ {gi.gap.text}</span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {undo && (
                <div className="flex items-center justify-between rounded-lg border border-ink-700 bg-ink-900 px-3 py-2 text-xs text-slate-300">
                  <span>{undo.point.kind === "stop" ? t("routes.removed") : t("routes.removedWaypoint")}</span>
                  <button onClick={doUndo} className="font-medium text-brand-sage hover:underline">{t("routes.undo")}</button>
                </div>
              )}
            </section>
          </div>

          <div className="space-y-2 border-t border-ink-800 bg-ink-900 px-4 py-3 shadow-[0_-8px_20px_-8px_rgba(0,0,0,0.6)]">
            {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">{error}</div>}
            <div className="flex justify-end gap-2">
              <button onClick={onClose} className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-slate-300 hover:border-brand hover:text-white">{t("common.cancel")}</button>
              <Button onClick={save} loading={saving} className="w-auto px-6">{editing ? t("common.save") : t("common.create")}</Button>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
