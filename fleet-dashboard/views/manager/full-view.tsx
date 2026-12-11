"use client";

// The live map: the whole screen is the map, the list beside it is the same
// buses in words. One set of states filters both. Choosing a bus opens its trip
// as a stop line: where it has been, where it is, what is next and when.
//
// Sources: GET /live/positions every 5 s (where, how fast, signal) and
// GET /today every 20 s (the trip's progress and its one sentence).

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import DriverGroupsPanel from "@/components/DriverGroupsPanel";
import MapView, { type MapboxMap } from "@/components/MapView";
import { Bus, Chip, Dot, ErrorNote, Ic, SearchBox, Segmented, Sk, TEXT, cx, num, routeName, telHref, type Tone } from "@/components/ui";
import { googleAutocomplete, googlePlaceDetails, hasGoogleKey, type Suggestion } from "@/lib/google";
import { useT } from "@/lib/i18n";
import { getDriverPositions, getToday, listCenters, listDriverGroups, listDrivers, listRoutes, type DriverGroup, type DriverPosition, type ManagerDriver, type ManagerRoute, type OrgCenter, type TodayRow } from "@/lib/manager";
import { TRIPS_ON } from "@/lib/managerNav";
import { addArrowLayer, getDirections, haversineMeters, nearestRoute, pointToSegmentMeters, routeColor, type LngLat } from "@/lib/mapbox";
import { useIsSchool } from "@/lib/module";
import { fmtAgo, localizeDigits } from "@/lib/time";
import { tripHref } from "@/lib/trips";

type State = "moving" | "stopped" | "silent" | "parked";
const ORDER: State[] = ["moving", "stopped", "silent", "parked"];
const TONE: Record<State, Tone> = { moving: "good", stopped: "info", silent: "bad", parked: "none" };
const HEX: Record<State, string> = { moving: "#257c50", stopped: "#4a7eb0", silent: "#cb3a2d", parked: "#97a39c" };
const MOVING_KMH = 4;

type Dist = "loading" | { km: number; minutes: number; name?: string } | null;

/** Best-effort next stop: the end of the route segment the bus is closest to. */
function nextStopIndex(stops: { lng: number; lat: number }[], p: LngLat): number {
  if (stops.length < 2) return stops.length - 1;
  let best = Infinity;
  let seg = 0;
  for (let i = 0; i < stops.length - 1; i++) {
    const d = pointToSegmentMeters(p, [stops[i].lng, stops[i].lat], [stops[i + 1].lng, stops[i + 1].lat]);
    if (d < best) {
      best = d;
      seg = i;
    }
  }
  return Math.min(seg + 1, stops.length - 1);
}

/** The line the manager drew, as saved; straight between stops only if there is none. */
function routeGeometry(r: ManagerRoute): GeoJSON.LineString | null {
  const geo = r.geometry;
  if (geo && Array.isArray(geo.coordinates) && geo.coordinates.length > 1) return geo as GeoJSON.LineString;
  const coords = [...r.stops].sort((a, b) => a.stop_order - b.stop_order).map((s) => [s.lng, s.lat] as [number, number]);
  return coords.length >= 2 ? { type: "LineString", coordinates: coords } : null;
}
const stopsOf = (r: ManagerRoute | null | undefined) => (r ? [...r.stops].sort((a, b) => a.stop_order - b.stop_order) : []);

function stateOf(d: DriverPosition): State {
  if (!d.on_trip) return "parked";
  if ((d.live_state ?? (d.online ? "online" : "offline")) !== "online") return "silent";
  return d.speed_kmh === undefined || d.speed_kmh === null || d.speed_kmh >= MOVING_KMH ? "moving" : "stopped";
}

export default function FullViewPage() {
  return (
    <Suspense>
      <LiveMap />
    </Suspense>
  );
}

function LiveMap() {
  const { t, tx, lang } = useT();
  const school = useIsSchool();
  const sp = useSearchParams();
  const [positions, setPositions] = useState<DriverPosition[]>([]);
  const [today, setToday] = useState<Record<string, TodayRow>>({});
  const [routesById, setRoutesById] = useState<Record<string, ManagerRoute>>({});
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [shownRoutes, setShownRoutes] = useState<string[]>([]);
  const [filter, setFilter] = useState<State | null>(null);
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"all" | "groups">("all");
  const [groups, setGroups] = useState<DriverGroup[]>([]);
  const [roster, setRoster] = useState<ManagerDriver[]>([]);
  const [centers, setCenters] = useState<OrgCenter[]>([]);
  const [dist, setDist] = useState<{ next: Dist; end: Dist; center: Dist } | null>(null);
  const [nearestMode, setNearestMode] = useState(false);
  const [nearest, setNearest] = useState<{ id: string; meters: number; point: LngLat } | null>(null);
  const [nQuery, setNQuery] = useState("");
  const [nSuggestions, setNSuggestions] = useState<Suggestion[]>([]);

  const mapRef = useRef<MapboxMap | null>(null);
  const [mapReady, setMapReady] = useState(false);
  const markers = useRef(new Map<string, { m: mapboxgl.Marker; el: HTMLElement; sig: string; raf: number }>());
  const stopMarkers = useRef<mapboxgl.Marker[]>([]);
  const drawn = useRef<string[]>([]);
  const fitted = useRef(false);
  const positionsRef = useRef(positions);
  positionsRef.current = positions;
  const dirCache = useRef(new Map<string, { km: number; minutes: number }>());
  const nearestModeRef = useRef(nearestMode);
  nearestModeRef.current = nearestMode;
  const routesRef = useRef(routesById);
  routesRef.current = routesById;
  const nearestMarker = useRef<mapboxgl.Marker | null>(null);
  const primaryCenter = centers.find((c) => c.is_primary) ?? centers[0] ?? null;

  /* ------------------------------------------------------------- data --- */
  useEffect(() => {
    let on = true;
    const load = () => {
      if (document.visibilityState !== "visible" && positionsRef.current.length) return;
      getDriverPositions()
        .then((p) => {
          if (!on) return;
          setPositions(p);
          setError(null);
        })
        .catch((e) => on && setError(e instanceof Error ? e.message : t("common.loadFailed")))
        .finally(() => on && setLoading(false));
    };
    const trips = () =>
      getToday()
        .then((d) => on && setToday(Object.fromEntries(d.rows.filter((r) => r.trip_id).map((r) => [r.trip_id!, r]))))
        .catch(() => {});
    load();
    trips();
    const a = setInterval(load, 5000);
    const b = setInterval(trips, 20000);
    return () => {
      on = false;
      clearInterval(a);
      clearInterval(b);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reloadGroups = useCallback(() => {
    listDriverGroups().then(setGroups).catch(() => {});
  }, []);
  useEffect(() => {
    listRoutes().then((rs) => setRoutesById(Object.fromEntries(rs.map((r) => [r.id, r])))).catch(() => {});
    listDrivers().then(setRoster).catch(() => {});
    listCenters().then(setCenters).catch(() => {});
    reloadGroups();
  }, [reloadGroups]);

  // ?bus=U-02 (from Today) opens that bus once its position is here.
  const wanted = useRef(sp.get("bus"));
  useEffect(() => {
    if (!wanted.current) return;
    const hit = positions.find((d) => d.vehicle_bus_number === wanted.current && d.on_trip) ?? positions.find((d) => d.vehicle_bus_number === wanted.current);
    if (hit) {
      wanted.current = null;
      fitted.current = true;
      setFocusedId(hit.driver_id);
    }
  }, [positions]);

  const posById = useMemo(() => Object.fromEntries(positions.map((d) => [d.driver_id, d])), [positions]);
  const counts = useMemo(() => {
    const c: Record<State, number> = { moving: 0, stopped: 0, silent: 0, parked: 0 };
    positions.forEach((d) => c[stateOf(d)]++);
    return c;
  }, [positions]);
  const list = useMemo(() => {
    const s = q.trim().toLowerCase();
    const rank: Record<State, number> = { silent: 0, moving: 1, stopped: 1, parked: 2 };
    return positions
      .filter((d) => (!filter || stateOf(d) === filter) && (!s || `${d.name ?? ""} ${d.vehicle_bus_number ?? ""} ${d.route_name ?? ""}`.toLowerCase().includes(s)))
      .sort((a, b) => rank[stateOf(a)] - rank[stateOf(b)] || (a.vehicle_bus_number ?? "~").localeCompare(b.vehicle_bus_number ?? "~", undefined, { numeric: true }));
  }, [positions, filter, q]);

  /* ------------------------------------------------------ map: routes --- */
  const focused = focusedId ? posById[focusedId] ?? null : null;
  const focusRoute = focused?.route_id ?? null;
  const lines = useMemo(() => (focusRoute && !shownRoutes.includes(focusRoute) ? [...shownRoutes, focusRoute] : shownRoutes), [shownRoutes, focusRoute]);

  const drawRoutes = useCallback(
    (map: MapboxMap) => {
      drawn.current.forEach((rid) => {
        for (const l of [`lr-arrow-${rid}`, `lr-line-${rid}`, `lr-case-${rid}`]) if (map.getLayer(l)) map.removeLayer(l);
        if (map.getSource(`lr-${rid}`)) map.removeSource(`lr-${rid}`);
      });
      drawn.current = [];
      lines.forEach((rid, i) => {
        const r = routesById[rid];
        const geometry = r && routeGeometry(r);
        if (!geometry) return;
        map.addSource(`lr-${rid}`, { type: "geojson", data: { type: "Feature", geometry, properties: {} } as GeoJSON.Feature });
        map.addLayer({ id: `lr-case-${rid}`, type: "line", source: `lr-${rid}`, layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#ffffff", "line-width": 7.5, "line-opacity": 0.9 } });
        map.addLayer({ id: `lr-line-${rid}`, type: "line", source: `lr-${rid}`, layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": routeColor(r.color, i), "line-width": 4 } });
        addArrowLayer(map, `lr-arrow-${rid}`, `lr-${rid}`); // direction of travel
        drawn.current.push(rid);
      });
    },
    [lines, routesById],
  );
  useEffect(() => {
    if (mapRef.current && mapReady) drawRoutes(mapRef.current);
  }, [drawRoutes, mapReady]);

  // Stops of the chosen bus's route.
  useEffect(() => {
    stopMarkers.current.forEach((m) => m.remove());
    stopMarkers.current = [];
    const map = mapRef.current;
    const r = focusRoute ? routesById[focusRoute] : null;
    if (!map || !mapReady || !r) return;
    for (const s of stopsOf(r)) {
      const el = document.createElement("div");
      el.className = "stop-mk";
      el.title = s.name ?? "";
      el.style.setProperty("--mk", routeColor(r.color, 0));
      stopMarkers.current.push(new mapboxgl.Marker({ element: el }).setLngLat([s.lng, s.lat]).addTo(map));
    }
  }, [focusRoute, routesById, mapReady]);

  /* ----------------------------------------------------- map: markers --- */
  const visible = useMemo(() => new Set(list.map((d) => d.driver_id)), [list]);
  const selectedKey = [...selectedIds].sort().join(",");
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const seen = new Set<string>();
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    positions.forEach((d) => {
      if (!d.position || !visible.has(d.driver_id)) return;
      seen.add(d.driver_id);
      const st = stateOf(d);
      const to: LngLat = [d.position.lng, d.position.lat];
      let x = markers.current.get(d.driver_id);
      if (!x) {
        const el = document.createElement("div");
        el.className = "bus-mk";
        el.innerHTML = '<div class="plate-mk"><span class="arrow"></span><span class="n" dir="auto"></span></div>';
        el.addEventListener("click", (ev) => {
          ev.stopPropagation();
          setFocusedId(d.driver_id);
        });
        x = { el, sig: "", raf: 0, m: new mapboxgl.Marker({ element: el, anchor: "bottom" }).setLngLat(to).addTo(map) };
        markers.current.set(d.driver_id, x);
      }
      const on = d.driver_id === focusedId;
      const picked = selectedIds.includes(d.driver_id);
      x.el.classList.toggle("is-on", on || picked);
      x.el.classList.toggle("is-dim", (selectedIds.length > 0 || !!focusedId) && !picked && !on);
      x.el.classList.toggle("is-parked", st === "parked");
      x.el.style.setProperty("--mk", HEX[st]);
      x.el.style.setProperty("--hd", `${d.heading ?? 0}deg`);
      x.el.title = d.name ?? "";
      const sig = `${st}|${d.heading == null}|${d.vehicle_bus_number}|${d.name}`;
      if (sig !== x.sig) {
        x.sig = sig;
        x.el.querySelector(".n")!.textContent = d.vehicle_bus_number ?? d.name ?? "";
        x.el.querySelector(".arrow")!.innerHTML =
          st === "moving" && d.heading != null
            ? '<svg width="9" height="9" viewBox="0 0 10 10" fill="currentColor"><path d="M5 .8 9 9 5 7.2 1 9Z"/></svg>'
            : st === "silent"
              ? '<svg width="9" height="9" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M5 2v3.4M5 8v.01"/></svg>'
              : "";
      }
      // Glide to the new place over the polling gap instead of jumping.
      const from = x.m.getLngLat();
      cancelAnimationFrame(x.raf);
      const far = haversineMeters([from.lng, from.lat], to);
      if (still || far < 2 || far > 1500) x.m.setLngLat(to);
      else {
        const x0 = x;
        const t0 = performance.now();
        const step = (now: number) => {
          const k = Math.min(1, (now - t0) / 4600);
          x0.m.setLngLat([from.lng + (to[0] - from.lng) * k, from.lat + (to[1] - from.lat) * k]);
          if (k < 1) x0.raf = requestAnimationFrame(step);
        };
        x.raf = requestAnimationFrame(step);
      }
    });
    markers.current.forEach((x, id) => {
      if (seen.has(id)) return;
      cancelAnimationFrame(x.raf);
      x.m.remove();
      markers.current.delete(id);
    });
    if (!fitted.current && !focusedId) {
      // Open on the buses that are working now; parked ones only if none is.
      const here = positions.filter((d) => d.position);
      const working = here.filter((d) => d.on_trip);
      const b = new mapboxgl.LngLatBounds();
      (working.length ? working : here).forEach((d) => b.extend([d.position!.lng, d.position!.lat]));
      if (!b.isEmpty()) {
        map.resize();
        map.fitBounds(b, { padding: { top: 80, bottom: 70, left: 60, right: 70 }, maxZoom: 14, duration: 0 });
        fitted.current = true;
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [positions, visible, focusedId, selectedKey, mapReady]);
  useEffect(() => {
    const all = markers.current;
    return () => all.forEach((x) => cancelAnimationFrame(x.raf));
  }, []);

  // Fit to the choice, never on a poll.
  const routeLoaded = !!(focusRoute && routesById[focusRoute]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const here = positionsRef.current.filter((d) => d.position);
    if (selectedIds.length) {
      const b = new mapboxgl.LngLatBounds();
      here.filter((d) => selectedIds.includes(d.driver_id)).forEach((d) => b.extend([d.position!.lng, d.position!.lat]));
      if (!b.isEmpty()) map.fitBounds(b, { padding: 90, maxZoom: 15, duration: 500 });
    } else if (focusedId) {
      const f = here.find((d) => d.driver_id === focusedId);
      if (!f) return;
      const b = new mapboxgl.LngLatBounds().extend([f.position!.lng, f.position!.lat]);
      const r = f.on_trip && f.route_id ? routesRef.current[f.route_id] : null;
      const g = r ? routeGeometry(r) : null;
      if (g) (g.coordinates as LngLat[]).forEach((c) => b.extend(c));
      map.fitBounds(b, { padding: 80, maxZoom: 14.5, duration: 600 });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKey, focusedId, mapReady, routeLoaded]);

  /* ---------------------------------------------------- nearest route --- */
  function computeNearest(point: LngLat) {
    const best = nearestRoute(
      point,
      Object.values(routesRef.current)
        .map((r) => ({ id: r.id, coords: (routeGeometry(r)?.coordinates ?? []) as LngLat[] }))
        .filter((x) => x.coords.length),
    );
    if (!best) return;
    setNearest({ ...best, point });
    setShownRoutes((s) => (s.includes(best.id) ? s : [...s, best.id]));
  }
  useEffect(() => {
    if (!nQuery.trim()) {
      setNSuggestions([]);
      return;
    }
    const h = window.setTimeout(() => googleAutocomplete(nQuery).then((r) => setNSuggestions(r.suggestions)), 250);
    return () => window.clearTimeout(h);
  }, [nQuery]);
  async function pickNearestPlace(s: Suggestion) {
    setNSuggestions([]);
    setNQuery("");
    const det = await googlePlaceDetails(s.placeId);
    if (!det) return;
    mapRef.current?.flyTo({ center: [det.lng, det.lat], zoom: 13 });
    computeNearest([det.lng, det.lat]);
  }
  useEffect(() => {
    nearestMarker.current?.remove();
    nearestMarker.current = null;
    const map = mapRef.current;
    if (!map || !mapReady || !nearest) return;
    const el = document.createElement("div");
    el.style.cssText = "width:16px;height:16px;border-radius:99px;background:#d68e1b;border:3px solid #fff;box-shadow:0 0 0 1px rgba(19,30,24,.25),0 2px 6px rgba(10,18,14,.35)";
    nearestMarker.current = new mapboxgl.Marker({ element: el }).setLngLat(nearest.point).addTo(map);
    const b = new mapboxgl.LngLatBounds().extend(nearest.point);
    const r = routesRef.current[nearest.id];
    (((r && routeGeometry(r)?.coordinates) ?? []) as LngLat[]).forEach((c) => b.extend(c));
    map.fitBounds(b, { padding: 80, maxZoom: 15, duration: 400 });
  }, [nearest, mapReady]);

  /* ------------------------------------------ road distances (cached) --- */
  const directions = useCallback(async (from: LngLat, to: LngLat) => {
    const key = `${from[1].toFixed(4)},${from[0].toFixed(4)}|${to[1].toFixed(4)},${to[0].toFixed(4)}`;
    const hit = dirCache.current.get(key);
    if (hit) return hit;
    const d = await getDirections([from, to], []);
    if (!d) return null;
    const v = { km: d.km, minutes: d.minutes };
    dirCache.current.set(key, v);
    return v;
  }, []);
  const fp = focused?.position ?? null;
  const fpKey = fp ? `${fp.lat.toFixed(3)},${fp.lng.toFixed(3)}` : "";
  useEffect(() => {
    const f = positionsRef.current.find((d) => d.driver_id === focusedId);
    if (!f?.position) {
      setDist(null);
      return;
    }
    const bus: LngLat = [f.position.lng, f.position.lat];
    const stops = stopsOf(f.route_id ? routesRef.current[f.route_id] : null);
    let off = false;
    (async () => {
      setDist((d) => d ?? { next: "loading", end: "loading", center: primaryCenter ? "loading" : null });
      let next: Dist = null;
      let end: Dist = null;
      let center: Dist = null;
      if (stops.length) {
        const ns = stops[nextStopIndex(stops, bus)];
        const ls = stops[stops.length - 1];
        const nd = await directions(bus, [ns.lng, ns.lat]);
        const ed = await directions(bus, [ls.lng, ls.lat]);
        next = nd ? { ...nd, name: ns.name ?? undefined } : null;
        end = ed ? { ...ed, name: ls.name ?? undefined } : null;
      }
      if (primaryCenter) center = await directions(bus, [primaryCenter.lng, primaryCenter.lat]);
      if (!off) setDist({ next, end, center });
    })();
    return () => {
      off = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusedId, fpKey, primaryCenter?.id, directions, routeLoaded]);
  useEffect(() => setDist(null), [focusedId]);

  /* ----------------------------------------------------------- render --- */
  const toggleSelect = (id: string) => setSelectedIds((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const toggleRoute = (id: string) => setShownRoutes((r) => (r.includes(id) ? r.filter((x) => x !== id) : [...r, id]));
  const selectMany = (ids: string[], on: boolean) => setSelectedIds((cur) => (on ? [...new Set([...cur, ...ids])] : cur.filter((x) => !ids.includes(x))));
  const allIds = list.map((d) => d.driver_id);
  const allSelected = allIds.length > 0 && allIds.every((id) => selectedIds.includes(id));
  const label: Record<State, string> = {
    moving: tx("Moving", "تتحرك"),
    stopped: tx("Stopped", "متوقفة"),
    silent: tx("No signal", "بلا إشارة"),
    parked: tx("Not on a trip", "ليست في رحلة"),
  };
  const side = lang === "ar" ? "rtl" : "ltr";

  return (
    <div className="flex h-full flex-col lg:absolute lg:inset-0 lg:flex-row">
      {/* ------------------------------------------------ the list --- */}
      <div className="order-2 flex min-h-0 w-full flex-col border-line bg-canvas lg:order-1 lg:w-[348px] lg:shrink-0 lg:border-e">
        {focused ? (
          <BusPanel
            d={focused}
            state={stateOf(focused)}
            stateLabel={label[stateOf(focused)]}
            row={focused.trip_id ? today[focused.trip_id] ?? null : null}
            route={focused.route_id ? routesById[focused.route_id] ?? null : null}
            phone={roster.find((r) => r.id === focused.driver_id)?.phone ?? null}
            dist={dist}
            hasCenter={!!primaryCenter}
            pinned={!!focused.route_id && shownRoutes.includes(focused.route_id)}
            onPin={() => focused.route_id && toggleRoute(focused.route_id)}
            onClose={() => setFocusedId(null)}
          />
        ) : (
          <>
            <div className="space-y-3 border-b border-line px-4 pb-3 pt-4">
              <div className="flex items-center justify-between gap-3">
                <h1 className="text-[17px] font-semibold">{tx("Live map", "الخريطة المباشرة")}</h1>
                <Segmented value={view} onChange={setView} options={[{ value: "all", label: tx("Buses", "الحافلات") }, { value: "groups", label: t("full.viewGroups") }]} />
              </div>
              {view === "all" && <SearchBox value={q} onChange={setQ} placeholder={school ? tx("Bus, supervisor or route", "حافلة أو مشرف أو مسار") : tx("Bus, driver or route", "حافلة أو سائق أو مسار")} />}
            </div>
            {error && (
              <div className="p-3 pb-0">
                <ErrorNote>{error}</ErrorNote>
              </div>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto">
              {view === "groups" ? (
                <DriverGroupsPanel groups={groups} roster={roster} posById={posById} selectedIds={selectedIds} focusedId={focusedId} onToggleSelect={toggleSelect} onSelectMany={selectMany} onFocus={setFocusedId} onReload={reloadGroups} />
              ) : loading ? (
                <div className="space-y-5 p-4">
                  {Array.from({ length: 6 }).map((_, i) => (
                    <div key={i} className="space-y-2">
                      <Sk w="60%" />
                      <Sk w="85%" h={10} />
                    </div>
                  ))}
                </div>
              ) : !positions.length ? (
                <div className="p-4">
                  <p className="font-medium text-fg">{tx("No bus has sent its position in the last day", "لم ترسل أي حافلة موقعها خلال آخر يوم")}</p>
                  <p className="mt-1 text-muted">{school ? tx("A bus appears here as soon as its supervisor starts a trip in the app.", "تظهر الحافلة هنا فور أن يبدأ مشرفها رحلة من التطبيق.") : tx("A bus appears here as soon as its driver starts a trip in the app.", "تظهر الحافلة هنا فور أن يبدأ سائقها رحلة من التطبيق.")}</p>
                  <Link href="/manager/assignments" className="btn btn-line btn-sm mt-3">{tx("See the schedule", "عرض الجدول")}</Link>
                </div>
              ) : !list.length ? (
                <p className="p-4 text-muted">
                  {tx("No bus matches.", "لا توجد حافلة مطابقة.")}{" "}
                  <button className="link" onClick={() => { setQ(""); setFilter(null); }}>{tx("Show all", "عرض الكل")}</button>
                </p>
              ) : (
                <>
                  <label className="flex items-center gap-2.5 px-4 pb-1 pt-2.5 text-[12.5px] text-muted">
                    <input type="checkbox" checked={allSelected} onChange={() => setSelectedIds(allSelected ? [] : allIds)} />
                    <span className="flex-1">{selectedIds.length ? tx(`${num(selectedIds.length, lang)} selected`, `${num(selectedIds.length, lang)} محددة`) : t("full.selectAll")}</span>
                    {selectedIds.length > 0 && <button type="button" className="link" onClick={() => setSelectedIds([])}>{tx("Clear", "مسح")}</button>}
                  </label>
                  <ul>
                    {list.map((d) => (
                      <BusRow key={d.driver_id} d={d} state={stateOf(d)} label={label} row={d.trip_id ? today[d.trip_id] ?? null : null} checked={selectedIds.includes(d.driver_id)} onCheck={() => toggleSelect(d.driver_id)} onOpen={() => setFocusedId(d.driver_id)} />
                    ))}
                  </ul>
                </>
              )}
            </div>
          </>
        )}
      </div>

      {/* ------------------------------------------------- the map --- */}
      <div dir="ltr" className="relative order-1 h-[54dvh] min-w-0 flex-1 lg:order-2 lg:h-auto">
        <MapView
          className="h-full w-full"
          styleSwitcher
          onReady={(map) => {
            mapRef.current = map;
            map.on("click", (e) => {
              if (nearestModeRef.current) computeNearest([e.lngLat.lng, e.lngLat.lat]);
            });
            setMapReady(true);
          }}
          onStyleChange={(map) => {
            drawn.current = []; // setStyle wiped the layers
            drawRoutes(map);
          }}
        />

        {/* The fleet in four numbers; each one filters the map and the list. */}
        <div dir={side} className="map-card absolute start-3 top-3 z-10 flex max-w-[calc(100%-64px)] overflow-x-auto" role="group" aria-label={tx("Filter by state", "تصفية حسب الحالة")}>
          {ORDER.map((s, i) => (
            <button
              key={s}
              onClick={() => setFilter(filter === s ? null : s)}
              aria-pressed={filter === s}
              disabled={!counts[s] && filter !== s}
              className={cx("flex items-center gap-2 whitespace-nowrap px-3 py-2 text-[13px] transition-colors disabled:opacity-60", i > 0 && "border-s border-line", filter === s ? "bg-fg text-canvas" : "text-body enabled:hover:bg-hover")}
            >
              <Dot tone={TONE[s]} />
              <span className={cx("text-[15px] font-semibold leading-none tnum", filter !== s && (s === "silent" && counts[s] ? "text-bad" : "text-fg"))}>{num(counts[s], lang)}</span>
              {label[s]}
            </button>
          ))}
        </div>

        {shownRoutes.length > 0 && (
          <div dir={side} className="map-card absolute bottom-7 start-3 z-10 max-w-[260px] px-3 py-2.5 text-[13px]">
            <p className="mb-1 flex items-center justify-between gap-4 text-[12.5px] text-muted">
              {t("full.routesShown")}
              <button onClick={() => setShownRoutes([])} className="link">{t("full.clearRoutes")}</button>
            </p>
            <ul>
              {shownRoutes.map((rid, i) => (
                <li key={rid} className="flex h-7 items-center gap-2">
                  <span className="h-1 w-4 shrink-0 rounded-full" style={{ background: routeColor(routesById[rid]?.color, i) }} />
                  <span className="min-w-0 flex-1 truncate text-fg"><bdi>{routesById[rid]?.name ?? "–"}</bdi></span>
                  <button onClick={() => toggleRoute(rid)} className="text-muted hover:text-fg" aria-label={t("full.hideRoute")} title={t("full.hideRoute")}>
                    <Ic n="close" size={14} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Which route passes closest to a place (used when placing a new rider). */}
        <div dir={side} className="absolute bottom-7 end-3 z-10 flex flex-col items-end gap-2">
          {nearestMode && (
            <div className="map-card w-72 p-3 text-[13px]">
              <p className="mb-2 text-muted">{t("full.nearestHint")}</p>
              <SearchBox value={nQuery} onChange={setNQuery} placeholder={hasGoogleKey() ? t("full.searchPlace") : t("routes.googleMissing")} />
              {nSuggestions.length > 0 && (
                <ul className="mt-1.5 max-h-44 overflow-auto">
                  {nSuggestions.map((s) => (
                    <li key={s.placeId}>
                      <button onClick={() => pickNearestPlace(s)} className="pop-item !px-1.5">{s.description}</button>
                    </li>
                  ))}
                </ul>
              )}
              {nearest && (
                <p className="mt-2.5 border-t border-line pt-2.5 text-fg">
                  <bdi className="font-medium">{routesById[nearest.id]?.name ?? "–"}</bdi>
                  <span className="block text-muted">
                    {nearest.meters < 1000
                      ? tx(`${num(Math.round(nearest.meters), lang)} m away`, `على بعد ${num(Math.round(nearest.meters), lang)} مترًا`)
                      : tx(`${num(nearest.meters / 1000, lang, 1)} km away`, `على بعد ${num(nearest.meters / 1000, lang, 1)} كم`)}
                  </span>
                </p>
              )}
            </div>
          )}
          <button
            onClick={() => {
              if (nearestMode) setNearest(null);
              setNearestMode((v) => !v);
            }}
            aria-pressed={nearestMode}
            className={cx("map-card flex h-9 items-center gap-2 px-3 text-[13px] font-medium", nearestMode ? "!bg-fg text-canvas" : "text-fg hover:bg-hover")}
          >
            <Ic n={nearestMode ? "close" : "target"} size={16} />
            {t("full.nearestRoute")}
          </button>
        </div>
      </div>
    </div>
  );
}

function BusRow({ d, state, label, row, checked, onCheck, onOpen }: { d: DriverPosition; state: State; label: Record<State, string>; row: TodayRow | null; checked: boolean; onCheck: () => void; onOpen: () => void }) {
  const { tx, lang } = useT();
  const right =
    state === "moving"
      ? d.speed_kmh != null
        ? tx(`${num(d.speed_kmh, lang)} km/h`, `${num(d.speed_kmh, lang)} كم/س`)
        : label.moving
      : state === "parked"
        ? d.position
          ? fmtAgo(d.position.recorded_at, lang)
          : ""
        : label[state];
  const line = state === "parked" ? d.name : (row && (lang === "ar" ? row.sentence_ar : row.sentence_en)) || d.name;
  return (
    <li className={cx("flex items-start gap-2.5 border-b border-line px-4 transition-colors hover:bg-sunken", checked && "bg-accent-soft/60")}>
      <input type="checkbox" checked={checked} onChange={onCheck} className="mt-[15px]" aria-label={d.vehicle_bus_number ?? d.name ?? ""} />
      <button onClick={onOpen} className="min-w-0 flex-1 py-2.5 text-start">
        <span className="flex items-center gap-2">
          {d.vehicle_bus_number ? <Bus n={d.vehicle_bus_number} /> : <span className="text-[12.5px] text-muted">{tx("No bus", "بلا حافلة")}</span>}
          <span className="min-w-0 flex-1 truncate font-medium text-fg"><bdi>{d.route_name ?? (state === "parked" ? d.name : "–")}</bdi></span>
          <span className={cx("shrink-0 text-[12.5px] tnum", state === "silent" ? "font-medium text-bad" : state === "moving" ? "font-medium text-accent" : "text-muted")}>{right}</span>
        </span>
        {(state !== "parked" || d.route_name) && <span className={cx("mt-0.5 block truncate text-[12.5px]", row?.tone === "red" ? "text-bad" : "text-muted")}>{line}</span>}
      </button>
    </li>
  );
}

function BusPanel({ d, state, stateLabel, row, route, phone, dist, hasCenter, pinned, onPin, onClose }: {
  d: DriverPosition;
  state: State;
  stateLabel: string;
  row: TodayRow | null;
  route: ManagerRoute | null;
  phone: string | null;
  dist: { next: Dist; end: Dist; center: Dist } | null;
  hasCenter: boolean;
  pinned: boolean;
  onPin: () => void;
  onClose: () => void;
}) {
  const { t, tx, lang } = useT();
  const school = useIsSchool();
  const tel = telHref(row?.driver_phone ?? phone);
  const stops = stopsOf(route);
  const done = row?.stops_done ?? 0;
  const running = d.on_trip && !!row && !row.ended_at;
  const eta = row?.next_stop;
  const far = (x: Dist) => (x === "loading" ? <Sk w={72} h={11} /> : !x ? "–" : <span className="tnum">{tx(`${num(x.km, lang, 1)} km, ${num(x.minutes, lang)} min`, `${num(x.km, lang, 1)} كم، ${num(x.minutes, lang)} د`)}</span>);
  const net = d.last_net_state && d.last_net_state !== "online" ? d.last_net_state : null;
  const tone = TONE[state];

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="border-b border-line px-4 pb-4 pt-3">
        <button onClick={onClose} className="link-quiet -ms-0.5 mb-2.5 inline-flex items-center gap-1.5 text-[13px]">
          <Ic n="back" size={15} flip />
          {tx("All buses", "كل الحافلات")}
        </button>
        <div className="flex items-center gap-2.5">
          <Bus n={d.vehicle_bus_number} className="!px-1.5 !text-[15px] !leading-6" />
          <Chip tone={tone === "info" ? "none" : tone}>
            {stateLabel}
            {state === "moving" && d.speed_kmh != null && <span className="tnum">{tx(`${num(d.speed_kmh, lang)} km/h`, `${num(d.speed_kmh, lang)} كم/س`)}</span>}
          </Chip>
        </div>
        <h1 className="mt-2 text-[17px] font-semibold leading-snug"><bdi>{d.route_name ? routeName(d.route_name, row?.shift_label) : d.name}</bdi></h1>
        {d.route_name && <p className="text-[13.5px] text-muted"><bdi>{d.name}</bdi></p>}
        {running && row && <p className={cx("mt-2 text-[14px]", row.tone === "red" ? TEXT.bad : row.tone === "amber" ? TEXT.warn : "text-body")}>{lang === "ar" ? row.sentence_ar : row.sentence_en}</p>}
        <div className="mt-3 flex flex-wrap gap-2">
          {tel && (
            <a href={tel} className={cx("btn btn-sm", state === "silent" ? "btn-primary" : "btn-line")}>
              <Ic n="phone" size={14} />
              {school ? tx("Call supervisor", "الاتصال بالمشرف") : t("today.callDriver")}
            </a>
          )}
          {d.trip_id && <Link href={TRIPS_ON ? tripHref(d.trip_id) : "/manager/history"} className="btn btn-line btn-sm">{d.on_trip ? tx("Open trip", "فتح الرحلة") : tx("Last trip", "آخر رحلة")}</Link>}
          {d.route_id && (
            <button onClick={onPin} aria-pressed={pinned} className="btn btn-quiet btn-sm" title={pinned ? t("full.hideRoute") : tx("Keep this route on the map", "إبقاء المسار على الخريطة")}>
              <Ic n="layers" size={14} />
              {pinned ? t("full.hideRoute") : tx("Keep route", "تثبيت المسار")}
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {running && stops.length > 0 ? (
          <ol aria-label={tx("Stops", "المحطات")}>
            {stops.map((s, i) => {
              const past = i < done;
              const next = i === done;
              return (
                <li key={s.id ?? i} className="relative flex gap-3 pb-4 last:pb-0">
                  {i < stops.length - 1 && <span className={cx("absolute bottom-0 start-[5px] top-[10px] w-[2px]", i < done - 1 ? "bg-accent-solid" : "bg-line-strong")} aria-hidden />}
                  <span className={cx("relative mt-[4px] h-3 w-3 shrink-0 rounded-full border-2", past ? "border-accent-solid bg-accent-solid" : next ? "live-dot border-accent-solid bg-canvas" : "border-line-strong bg-canvas")} aria-hidden />
                  <span className={cx("min-w-0 flex-1 text-[13.5px] leading-5", next ? "font-medium text-fg" : past ? "text-muted" : "text-body")}><bdi>{s.name ?? "–"}</bdi></span>
                  {next && eta && (
                    <span className="shrink-0 text-[13px] font-medium leading-5 text-accent tnum">
                      {eta.at_stop ? tx("here now", "هنا الآن") : eta.eta_s != null ? tx(`${num(Math.max(1, Math.round(eta.eta_s / 60)), lang)} min`, `${num(Math.max(1, Math.round(eta.eta_s / 60)), lang)} د`) : ""}
                    </span>
                  )}
                </li>
              );
            })}
          </ol>
        ) : (
          !d.on_trip && <p className="text-muted">{d.assignment_window ? tx(`Next assignment ${d.assignment_window}`, `التكليف القادم ${localizeDigits(d.assignment_window, lang)}`) : tx("Nothing more scheduled today.", "لا يوجد تكليف آخر اليوم.")}</p>
        )}

        <dl className="mt-5 border-t border-line text-[13px] [&>div]:flex [&>div]:justify-between [&>div]:gap-4 [&>div]:border-b [&>div]:border-line [&>div]:py-2 [&_dd]:text-end [&_dd]:text-fg [&_dt]:text-muted">
          <div><dt>{tx("Position received", "آخر استلام للموقع")}</dt><dd title={d.live_reason ?? undefined}>{d.position ? fmtAgo(d.position.recorded_at, lang) : t("full.noPosition")}</dd></div>
          {!d.on_trip && d.last_ended_at && <div><dt>{tx("Last trip ended", "انتهت آخر رحلة")}</dt><dd>{fmtAgo(d.last_ended_at, lang)}{d.end_reason ? `${tx(", ", "، ")}${t(`hist.endReason.${d.end_reason}`)}` : ""}</dd></div>}
          {d.on_trip && d.connection_lost_at && <div><dt>{t("live.connectionLost")}</dt><dd className="!text-bad">{fmtAgo(d.connection_lost_at, lang)}{net ? `, ${net}` : ""}</dd></div>}
          {d.on_trip && d.last_battery != null && <div><dt>{t("live.battery")}</dt><dd className={d.last_battery <= 15 ? "!text-warn" : ""}>{tx(`${num(d.last_battery, lang)}%`, `${num(d.last_battery, lang)}٪`)}</dd></div>}
          {d.position && d.route_id && <div><dt className="min-w-0 truncate">{t("full.toNextStop")}</dt><dd>{far(dist?.next ?? null)}</dd></div>}
          {d.position && d.route_id && <div><dt>{t("full.toRouteEnd")}</dt><dd>{far(dist?.end ?? null)}</dd></div>}
          {d.position && <div><dt>{school ? tx("To the school", "إلى المدرسة") : tx("To the campus", "إلى الحرم الجامعي")}</dt><dd>{hasCenter ? far(dist?.center ?? null) : <Link href="/manager/settings" className="link">{tx("Set its place", "تحديد موقعه")}</Link>}</dd></div>}
          {d.assignment_count > 1 && <div><dt>{tx("Trips today", "رحلات اليوم")}</dt><dd className="tnum">{num(d.assignment_count, lang)}</dd></div>}
        </dl>
      </div>
    </div>
  );
}
