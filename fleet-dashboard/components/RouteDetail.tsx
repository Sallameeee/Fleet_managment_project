"use client";

import { useEffect, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import { deleteRoute, getRouteOnTime, getRouteQuality, type ManagerRoute, type OnTimeReport, type RouteQuality } from "@/lib/manager";
import { localizeDigits } from "@/lib/time";
import { getDirections, routeColor, addArrowLayer } from "@/lib/mapbox";
import { parseHM, fmtDur } from "@/lib/routeTime";
import { useT } from "@/lib/i18n";
import MapView, { type MapboxMap } from "@/components/MapView";
import RouteSpeedPanel from "@/components/RouteSpeedPanel";
import Link from "next/link";
import { TripsOfLink } from "@/components/trips/ui";
import { TRIPS_ON } from "@/lib/managerNav";

export default function RouteDetail({
  route,
  onClose,
  onEdit,
  onDeleted,
}: {
  route: ManagerRoute;
  onClose: () => void;
  onEdit: () => void;
  onDeleted: () => void;
}) {
  const { t, lang } = useT();
  const stops = [...route.stops].sort((a, b) => a.stop_order - b.stop_order);
  // Route line quality for tracking (stop pins far from the line, missing line).
  const [quality, setQuality] = useState<RouteQuality | null>(null);
  useEffect(() => {
    let live = true;
    if (route.id) getRouteQuality(route.id).then((q) => live && setQuality(q)).catch(() => {});
    return () => {
      live = false;
    };
  }, [route.id]);
  const stopIssue = (id?: string) => quality?.issues.find((i) => i.stop_id && i.stop_id === id);
  // On-time performance of every stop (last 30 days), with the time buses
  // really arrive where they are consistently early or late (Task 3).
  const [onTime, setOnTime] = useState<OnTimeReport | null>(null);
  useEffect(() => {
    let live = true;
    if (route.id) getRouteOnTime(route.id, 30).then((r) => live && setOnTime(r));
    return () => {
      live = false;
    };
  }, [route.id]);
  const L = (x: string) => localizeDigits(x, lang);
  // "1h 5m" in English, "١ س ٥ د" in Arabic.
  const D = (m: number) => L(lang === "ar" ? fmtDur(m).replace("h", " س").replace("m", " د") : fmtDur(m));
  const color = routeColor(route.color);

  const mapRef = useRef<MapboxMap | null>(null);
  // Road speed limits (Task 4): the panel draws its own layers on this map and
  // redraws them after a base-map style change.
  const [speedMap, setSpeedMap] = useState<MapboxMap | null>(null);
  const [styleTick, setStyleTick] = useState(0);
  const markersRef = useRef<mapboxgl.Marker[]>([]);
  const [deleting, setDeleting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // VIEW mode: the stop the manager tapped — highlighted in the list and on the
  // map, and the map flies to it. Read-only; editing is only via the Edit button.
  const [focusedIdx, setFocusedIdx] = useState<number | null>(null);
  const focusedRef = useRef<number | null>(null);
  focusedRef.current = focusedIdx;

  function styleMarker(el: HTMLElement, i: number, focused: boolean) {
    el.textContent = String(i + 1);
    el.style.cssText =
      `width:${focused ? 32 : 26}px;height:${focused ? 32 : 26}px;border-radius:9999px;background:${color};color:#fff;` +
      `display:flex;align-items:center;justify-content:center;font-size:${focused ? 13 : 12}px;font-weight:700;cursor:pointer;` +
      `border:${focused ? 3 : 2}px solid #fff;box-shadow:${focused ? "0 0 0 4px rgba(255,255,255,.35)," : ""}0 1px 4px rgba(0,0,0,.4);` +
      `transition:width .15s,height .15s`;
  }

  function focusStop(i: number) {
    setFocusedIdx(i);
    markersRef.current.forEach((m, j) => styleMarker(m.getElement(), j, j === i));
    const s = stops[i];
    const map = mapRef.current;
    if (s && map) map.flyTo({ center: [s.lng, s.lat], zoom: Math.max(map.getZoom(), 15), duration: 600 });
  }

  function drawLine(map: MapboxMap, geometry: GeoJSON.Geometry) {
    const data = { type: "Feature" as const, geometry, properties: {} };
    const src = map.getSource("route") as mapboxgl.GeoJSONSource | undefined;
    if (src) src.setData(data as GeoJSON.Feature);
    else {
      map.addSource("route", { type: "geojson", data: data as GeoJSON.Feature });
      map.addLayer({
        id: "route-line",
        type: "line",
        source: "route",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": color, "line-width": 5, "line-opacity": 0.85 },
      });
      addArrowLayer(map, "route-arrows", "route"); // direction of travel
    }
  }

  function render(map: MapboxMap) {
    markersRef.current.forEach((m) => m.remove());
    markersRef.current = [];
    if (stops.length === 0) return;
    const bounds = new mapboxgl.LngLatBounds();
    stops.forEach((s, i) => {
      bounds.extend([s.lng, s.lat]);
      const el = document.createElement("div");
      styleMarker(el, i, focusedRef.current === i);
      el.title = s.name;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        focusStop(i);
      });
      markersRef.current.push(new mapboxgl.Marker({ element: el }).setLngLat([s.lng, s.lat]).addTo(map));
    });
    if (stops.length === 1) {
      map.flyTo({ center: [stops[0].lng, stops[0].lat], zoom: 13 });
    } else {
      map.fitBounds(bounds, { padding: 70, maxZoom: 14, duration: 300 });
    }
    // Saved geometry if present, else recompute via Directions.
    if (route.geometry) {
      drawLine(map, route.geometry as unknown as GeoJSON.Geometry);
    } else if (stops.length >= 2) {
      getDirections(stops.map((s) => [s.lng, s.lat])).then((d) => d && drawLine(map, d.geometry));
    }
  }

  function handleReady(map: MapboxMap) {
    mapRef.current = map;
    render(map);
    setSpeedMap(map);
  }
  function handleStyleChange(map: MapboxMap) {
    mapRef.current = map; // style.load can precede (or replace) `load` — bind here too
    render(map); // setStyle wiped layers; redraw
    setSpeedMap(map);
    setStyleTick((n) => n + 1);
  }

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => () => markersRef.current.forEach((m) => m.remove()), []);

  const [deleteError, setDeleteError] = useState<string | null>(null);

  async function doDelete() {
    setDeleting(true);
    setDeleteError(null);
    try {
      await deleteRoute(route.id);
      onDeleted();
    } catch (e) {
      // Keep the dialog open and show WHY (e.g. the 409 "used by N
      // assignment(s)" message) instead of failing silently.
      setDeleteError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setDeleting(false);
    }
  }

  function diffBadge(a: string | null | undefined, b: string | null | undefined) {
    const ma = parseHM(a ?? "");
    const mb = parseHM(b ?? "");
    if (ma === null || mb === null) return { text: "—", invalid: false };
    const d = mb - ma;
    if (d < 0) return { text: t("routes.invalidArrival"), invalid: true };
    return { text: `+${D(d)}`, invalid: false };
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-canvas">
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5">
        <h2 className="min-w-0 truncate t-sec">{route.name}</h2>
        <div className="flex shrink-0 items-center gap-2">
          {TRIPS_ON && (
            <>
              <TripsOfLink by="route" id={route.id} label={t("nav.trips")} className="btn btn-quiet" />
              <Link href={`/manager/trips/compare?route=${route.id}`} className="btn btn-line hidden sm:inline-block">
                {t("tr.compareRoute")}
              </Link>
            </>
          )}
          <button
            onClick={onEdit}
            className="btn btn-primary sm:px-4"
          >
            {t("common.edit")}
          </button>
          <button
            onClick={() => { setDeleteError(null); setConfirming(true); }}
            className="btn btn-danger-line sm:px-4"
          >
            {t("common.delete")}
          </button>
          <button onClick={onClose} className="ms-2 text-muted hover:text-fg" aria-label="Close">✕</button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {/* Map (read-only, kept LTR so it never mirrors under RTL). On phones it
            takes the top ~42% of the screen and the stop list scrolls under it;
            on desktop the two sit side by side. */}
        <div dir="ltr" className="relative h-[42dvh] min-w-0 shrink-0 md:h-auto md:flex-1">
          <MapView className="h-full w-full" interactive onReady={handleReady} onStyleChange={handleStyleChange} />
        </div>

        {/* Stops + times — tap a stop to fly the map to it */}
        <aside className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto border-t border-line bg-transparent p-4 md:w-96 md:flex-none md:border-s md:border-t-0">
          <div className="grid grid-cols-3 border-b border-line pb-3">
            <div>
              <div className="t-label">{t("routes.totalKm")}</div>
              <div className="mt-0.5 text-[17px] font-semibold text-fg tnum">{route.total_km != null ? L(String(route.total_km)) : "–"}</div>
            </div>
            <div className="border-s border-line ps-3">
              <div className="t-label">{t("routes.totalTime")}</div>
              <div className="mt-0.5 text-[17px] font-semibold text-fg tnum">{route.est_minutes != null ? D(route.est_minutes) : "–"}</div>
            </div>
            <div className="border-s border-line ps-3">
              <div className="t-label">{t("routes.startTime")}</div>
              <div className="mt-0.5 text-[17px] font-semibold text-fg tnum">{L((route.start_time ?? "").slice(0, 5)) || "–"}</div>
            </div>
          </div>

          {quality && (
            <div
              className={
                "text-xs " +
                (quality.quality === "good" ? "" : "rounded-[6px] bg-warn-soft px-3 py-2")
              }
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted">{t("eta.quality")}</span>
                <span className={quality.quality === "good" ? "font-medium text-accent" : "font-medium text-warn"}>
                  {t(`eta.quality.${quality.quality}`)}
                </span>
              </div>
              {quality.quality !== "good" && (
                <p className="mt-1 text-body">{lang === "ar" ? quality.summary_ar : quality.summary_en}</p>
              )}
              {quality.issues.filter((i) => !i.stop_id).map((i) => (
                <p key={i.code} className="mt-1 text-warn">{lang === "ar" ? i.text_ar : i.text_en}</p>
              ))}
            </div>
          )}

          {route.id && <RouteSpeedPanel routeId={route.id} map={speedMap} styleTick={styleTick} />}

          <h3 className="text-[13px] font-semibold text-fg">
            {t("routes.stops")} ({stops.length})
          </h3>

          {stops.length === 0 && <p className="text-xs text-muted">{t("routes.noStops")}</p>}

          <ol>
            {stops.map((s, i) => {
              const next = stops[i + 1];
              const badge = next ? diffBadge(s.arrival_time, next.arrival_time) : null;
              return (
                <li key={s.id ?? i}>
                  <div
                    role="button"
                    tabIndex={0}
                    aria-pressed={focusedIdx === i}
                    onClick={() => focusStop(i)}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); focusStop(i); } }}
                    className={
                      "relative cursor-pointer rounded-[6px] px-2 py-2 transition-colors " +
                      (focusedIdx === i ? "bg-accent-soft" : "hover:bg-sunken")
                    }
                  >
                    <div className="flex items-center gap-2">
                      <span className="relative z-[1] flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 border-accent-solid bg-canvas text-[10.5px] font-semibold text-accent tnum">
                        {L(String(i + 1))}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-sm text-fg">{s.name}</span>
                      {(i === 0 || (i === stops.length - 1 && stops.length > 1)) && (
                        <span className="chip shrink-0">
                          {i === 0 ? t("routes.startPoint") : t("routes.endPoint")}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex items-center gap-3 ps-7 text-[12px] text-muted">
                      <span className="tnum">
                        {t("routes.arrival")} <b className="font-medium text-fg">{L((s.arrival_time ?? "").slice(0, 5)) || "–"}</b>
                      </span>
                      {s.dwell_minutes > 0 && (
                        <span className="tnum">
                          {t("routes.dwell")} {L(String(s.dwell_minutes))} {lang === "ar" ? "د" : "min"}
                        </span>
                      )}
                    </div>
                    {stopIssue(s.id) && (
                      <p className="mt-1 ps-7 text-[12px] text-warn">
                        {(() => {
                          const iss = stopIssue(s.id)!;
                          const txt = lang === "ar" ? iss.text_ar : iss.text_en;
                          return txt.includes(": ") ? txt.slice(txt.indexOf(": ") + 2) : txt;
                        })()}
                      </p>
                    )}
                  </div>
                  {badge && (
                    <div className="flex items-center gap-2 py-0.5 ps-[17px] text-[11.5px]">
                      <span className="h-5 w-[2px] rounded-full bg-accent-solid/50" aria-hidden />
                      <span className={"tnum " + (badge.invalid ? "font-medium text-bad" : "text-faint")}>{L(badge.text)}</span>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>

          {(route.waypoints?.length ?? 0) > 0 && (
            <p className="text-[12px] text-muted">{L(t("routes.passesVia").replace("{n}", String(route.waypoints?.length ?? 0)))}</p>
          )}

          {onTime && (
            <section className="space-y-2 border-t border-line pt-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-[13px] font-semibold text-fg">{t("routes.onTime.title")}</h3>
                {onTime.on_time_pct != null && (
                  <span className={"text-sm font-semibold " + (onTime.on_time_pct >= 80 ? "text-accent" : onTime.on_time_pct >= 60 ? "text-warn" : "text-bad")}>
                    {L(t("routes.onTime.overall").replace("{pct}", String(Math.round(onTime.on_time_pct))))}
                  </span>
                )}
              </div>
              {onTime.trips === 0 ? (
                <p className="text-[12px] text-muted">{t("routes.onTime.none")}</p>
              ) : (
                <>
                  <p className="text-[11.5px] text-muted">
                    {L(t("routes.onTime.sub").replace("{days}", String(onTime.days)).replace("{trips}", String(onTime.trips))
                      .replace("{early}", String(onTime.window.early_min)).replace("{late}", String(onTime.window.late_min)))}
                  </p>
                  <ul className="space-y-1">
                    {onTime.stops.filter((x) => x.n > 0).map((x) => (
                      <li key={x.stop_id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px]">
                        <span className="min-w-0 flex-1 truncate text-body">{x.name}</span>
                        <span className="text-muted">{L(t("routes.onTime.stopLine").replace("{on}", String(x.on_time)).replace("{n}", String(x.n)))}</span>
                        {x.median_delta_min != null && Math.abs(x.median_delta_min) >= 1 && (
                          <span className={x.median_delta_min > 0 ? "text-warn" : "text-info"}>
                            {L(t("routes.onTime.usually").replace("{min}", String(Math.round(Math.abs(x.median_delta_min))))
                              .replace("{dir}", t(x.median_delta_min > 0 ? "routes.onTime.late" : "routes.onTime.early")))}
                          </span>
                        )}
                        {x.suggest && (
                          <span title={t("routes.onTime.suggestHint")} className="rounded-full border border-info-line bg-info-soft px-1.5 text-[11.5px] text-info">
                            {L(t("routes.onTime.suggest").replace("{time}", x.suggest))}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          )}
        </aside>
      </div>

      {/* Delete confirm */}
      {confirming && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/60 p-4">
          <div className="w-full max-w-sm rounded-[6px] border border-line-strong bg-raised p-5">
            <h3 className="t-sec">{t("routes.deleteRoute")}</h3>
            <p className="mt-2 text-sm text-body">{t("routes.deleteConfirm")}</p>
            {deleteError && (
              <div className="note note-bad mt-3">
                {deleteError}
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => { setDeleteError(null); setConfirming(false); }}
                className="btn btn-line"
              >
                {t("common.cancel")}
              </button>
              <button
                onClick={doDelete}
                disabled={deleting}
                className="btn btn-danger disabled:opacity-60"
              >
                {deleting ? t("common.loading") : t("common.delete")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
