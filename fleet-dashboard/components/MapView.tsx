"use client";

import { useEffect, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import "mapbox-gl/dist/mapbox-gl.css";
import { MAPBOX_TOKEN, hasMapboxToken, CAIRO } from "@/lib/mapbox";
import { useT } from "@/lib/i18n";
import { Ic, Popover, cx } from "@/components/ui";

// Base-map styles for the optional switcher. "auto" follows the app theme.
const SWITCHER_STYLES: { key: string; url: string | null }[] = [
  { key: "auto", url: null },
  { key: "streets", url: "mapbox://styles/mapbox/streets-v12" },
  { key: "satellite", url: "mapbox://styles/mapbox/satellite-v9" },
  { key: "satelliteStreets", url: "mapbox://styles/mapbox/satellite-streets-v12" },
  { key: "light", url: "mapbox://styles/mapbox/light-v11" },
  { key: "dark", url: "mapbox://styles/mapbox/dark-v11" },
  { key: "outdoors", url: "mapbox://styles/mapbox/outdoors-v12" },
];

if (hasMapboxToken()) {
  mapboxgl.accessToken = MAPBOX_TOKEN;
}

// Arabic (and any RTL script) label shaping. Without this plugin Mapbox draws
// Arabic letter-by-letter, disconnected and in the wrong order ("عراش" for
// "شارع"). Registered ONCE per page (module scope — every dashboard map goes
// through this component); a second setRTLTextPlugin call throws, hence the
// status guard. lazy=true: the worker only downloads it when a style actually
// contains RTL text (i.e. once labels switch to name_ar).
const RTL_PLUGIN_URL = "https://api.mapbox.com/mapbox-gl-js/plugins/mapbox-gl-rtl-text/v0.3.0/mapbox-gl-rtl-text.js";
if (typeof window !== "undefined" && mapboxgl.getRTLTextPluginStatus?.() === "unavailable") {
  try {
    mapboxgl.setRTLTextPlugin(RTL_PLUGIN_URL, null, true);
  } catch {
    /* already registered by another bundle chunk — fine */
  }
}

// Theme-aware style: a clean light/dark Mapbox style picked from the html `light`
// class (set by the theme toggle). Both read well; brand overlays sit on top.
function styleForTheme(): string {
  const light =
    typeof document !== "undefined" &&
    document.documentElement.classList.contains("light");
  return light
    ? "mapbox://styles/mapbox/light-v11"
    : "mapbox://styles/mapbox/dark-v11";
}

export type MapboxMap = mapboxgl.Map;

/* The two house maps: Mapbox's light and dark styles with their greys pulled
   towards our own (paper and pine), so the map belongs to the page around it and
   the only strong colours on it are ours: buses, routes, events. */
const TINT = {
  light: { land: "#f4f6f2", water: "#d5e4e3", green: "#e6eee2", road: "#ffffff", roadCase: "#e3e8e2", build: "#eaeee8" },
  dark: { land: "#151b17", water: "#0c1a1b", green: "#18221b", road: "#28322c", roadCase: "#1c241f", build: "#1b221e" },
};
function tint(map: mapboxgl.Map) {
  const c = TINT[document.documentElement.classList.contains("light") ? "light" : "dark"];
  const set = (id: string, prop: string, v: string) => {
    try {
      map.setPaintProperty(id, prop as never, v as never);
    } catch {
      /* this style has no such layer */
    }
  };
  for (const l of map.getStyle()?.layers ?? []) {
    if (l.type === "background") set(l.id, "background-color", c.land);
    else if (l.type === "fill") set(l.id, "fill-color", /water/.test(l.id) ? c.water : /park|landuse|land-structure|pitch|grass/.test(l.id) ? c.green : /building/.test(l.id) ? c.build : c.land);
    else if (l.type === "line" && /road|bridge|tunnel|street/.test(l.id)) set(l.id, "line-color", /case/.test(l.id) ? c.roadCase : c.road);
    else if (l.type === "line" && /water/.test(l.id)) set(l.id, "line-color", c.water);
  }
}

// Live road traffic, off until asked for: the usual answer to "why is it late?".
const TRAFFIC = "rm-traffic";
function drawTraffic(map: mapboxgl.Map, on: boolean) {
  if (!on) {
    if (map.getLayer(TRAFFIC)) map.removeLayer(TRAFFIC);
    return;
  }
  if (!map.getSource(TRAFFIC)) map.addSource(TRAFFIC, { type: "vector", url: "mapbox://mapbox.mapbox-traffic-v1" });
  if (map.getLayer(TRAFFIC)) return;
  const label = map.getStyle()?.layers?.find((l) => l.type === "symbol")?.id;
  map.addLayer(
    {
      id: TRAFFIC,
      type: "line",
      source: TRAFFIC,
      "source-layer": "traffic",
      filter: ["match", ["get", "class"], ["motorway", "trunk", "primary", "secondary", "motorway_link"], true, false],
      paint: {
        "line-width": ["interpolate", ["linear"], ["zoom"], 10, 1.2, 15, 3.5],
        "line-offset": ["interpolate", ["linear"], ["zoom"], 10, 1, 15, 3.5],
        "line-color": ["match", ["get", "congestion"], "low", "#8fc7a6", "moderate", "#e2ab4a", "heavy", "#d8604f", "severe", "#98281d", "rgba(0,0,0,0)"],
      },
    },
    label,
  );
}

export default function MapView({
  center = CAIRO,
  zoom = 11,
  className,
  interactive = true,
  styleSwitcher = false,
  early = false,
  bounds,
  onReady,
  onMapClick,
  onStyleChange,
}: {
  center?: [number, number];
  zoom?: number;
  className?: string;
  interactive?: boolean;
  /** Show a compact base-map style switcher (Streets/Satellite/…). */
  styleSwitcher?: boolean;
  /** Call onReady as soon as the style can take layers, without waiting for every tile. */
  early?: boolean;
  /** Open on this box instead of center/zoom. */
  bounds?: [[number, number], [number, number]] | null;
  onReady?: (map: mapboxgl.Map) => void;
  onMapClick?: (lngLat: { lng: number; lat: number }) => void;
  /** Fires after any style reload (theme OR switcher), so callers re-add layers. */
  onStyleChange?: (map: mapboxgl.Map) => void;
}) {
  const { t, tx, lang } = useT();
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<mapboxgl.Map | null>(null);
  // Map label language follows the UI: Arabic UI → Arabic tile labels (Mapbox
  // Streets carries `name_ar`; Mapbox's own `name` is the fallback when a
  // place has no Arabic label). Re-applied after every style load.
  const langRef = useRef(lang);
  langRef.current = lang;
  function applyLabelLanguage(map: mapboxgl.Map) {
    const style = map.getStyle();
    if (!style?.layers) return;
    const field: mapboxgl.ExpressionSpecification =
      langRef.current === "ar" ? ["coalesce", ["get", "name_ar"], ["get", "name"]] : ["coalesce", ["get", "name_en"], ["get", "name"]];
    for (const layer of style.layers) {
      if (layer.type !== "symbol" || !layer.layout || !("text-field" in layer.layout)) continue;
      try {
        map.setLayoutProperty(layer.id, "text-field", field);
      } catch {
        /* layer without a name field */
      }
    }
  }
  useEffect(() => {
    const map = mapRef.current;
    if (map && map.isStyleLoaded()) applyLabelLanguage(map);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);
  // When the user picks a style from the switcher, the theme observer stops
  // auto-swapping so the manual choice sticks across app light/dark toggles.
  const manualStyleRef = useRef<string | null>(null);
  const trafficRef = useRef(false);
  const [traffic, setTraffic] = useState(false);
  const [styleKey, setStyleKey] = useState("auto");

  // Keep latest callbacks in refs so the once-only init effect never goes stale.
  const onReadyRef = useRef(onReady);
  const onClickRef = useRef(onMapClick);
  const onStyleRef = useRef(onStyleChange);
  const askedRef = useRef("");
  onReadyRef.current = onReady;
  onClickRef.current = onMapClick;
  onStyleRef.current = onStyleChange;

  useEffect(() => {
    if (!containerRef.current || mapRef.current || !hasMapboxToken()) return;

    const map = new mapboxgl.Map({
      container: containerRef.current,
      style: styleForTheme(),
      center,
      zoom,
      interactive,
      attributionControl: true,
      ...(bounds ? { bounds, fitBoundsOptions: { padding: 60, maxZoom: 14 } } : {}),
    });
    mapRef.current = map;

    map.once(early ? "style.load" : "load", () => {
      applyLabelLanguage(map);
      onReadyRef.current?.(map);
    });
    map.on("click", (e) =>
      onClickRef.current?.({ lng: e.lngLat.lng, lat: e.lngLat.lat }),
    );
    map.on("style.load", () => {
      if (!manualStyleRef.current) tint(map);
      applyLabelLanguage(map);
      if (trafficRef.current) drawTraffic(map, true);
      onStyleRef.current?.(map);
    });

    // Swap the basemap when the theme (html.light) toggles. Markers survive a
    // setStyle; layers/sources are re-added by callers via onStyleChange.
    // Compare with the style last asked for, never with map.getStyle(): while a
    // style is loading it has none, and asking again restarts the load for ever.
    askedRef.current = styleForTheme();
    const obs = new MutationObserver(() => {
      if (manualStyleRef.current) return; // respect the user's manual style choice
      const next = styleForTheme();
      if (next === askedRef.current) return;
      askedRef.current = next;
      map.setStyle(next);
    });
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class"],
    });

    // The container settles after the first paint (full-height pages, panels that
    // open beside the map): keep the canvas the size of its box.
    const ro = new ResizeObserver(() => map.resize());
    ro.observe(containerRef.current);

    return () => {
      ro.disconnect();
      obs.disconnect();
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!hasMapboxToken()) {
    return (
      <div
        className={
          (className ?? "h-full w-full") +
          " flex items-center justify-center bg-sunken p-4 text-center text-muted"
        }
      >
        {t("map.tokenMissing")}
      </div>
    );
  }

  function pickStyle(s: { key: string; url: string | null }) {
    const map = mapRef.current;
    if (!map) return;
    setStyleKey(s.key);
    manualStyleRef.current = s.url; // null for "auto"
    const url = s.url ?? styleForTheme();
    askedRef.current = url;
    map.setStyle(url); // style.load re-fires onStyleChange
  }

  // dir=ltr + explicit direction keep the map canvas/controls from mirroring
  // under RTL/Arabic (Mapbox otherwise inherits the page's rtl direction).

  // Zoom buttons on the reading side's end, like every other map overlay here.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const nav = new mapboxgl.NavigationControl({ showCompass: false });
    map.addControl(nav, lang === "ar" ? "top-left" : "top-right");
    return () => {
      try {
        map.removeControl(nav);
      } catch {
        /* the map is already gone */
      }
    };
  }, [lang]);
  return (
    <div dir="ltr" style={{ direction: "ltr" }} className={"relative " + (className ?? "h-full w-full")}>
      <div ref={containerRef} className="h-full w-full" />

      {styleSwitcher && (
        <div className={cx("absolute top-[84px] z-10", lang === "ar" ? "left-[10px]" : "right-[10px]")}>
          <Popover
            width={196}
            className="py-1.5"
            trigger={({ toggle, ref, open }) => (
              <button ref={ref} onClick={toggle} title={t("map.layers")} aria-label={t("map.layers")} aria-expanded={open} className="map-card grid h-8 w-8 place-items-center !rounded-[6px] text-body hover:text-fg">
                <Ic n="layers" size={17} />
              </button>
            )}
          >
            {(close) => (
              <>
                {SWITCHER_STYLES.map((s) => (
                  <button key={s.key} onClick={() => { close(); pickStyle(s); }} className="pop-item">
                    <span className="flex-1">{t("map.style." + s.key)}</span>
                    {styleKey === s.key && <Ic n="check" size={15} className="text-accent" />}
                  </button>
                ))}
                <div className="my-1.5 border-t border-line" />
                <button role="menuitemcheckbox" aria-checked={traffic} onClick={() => { const on = !traffic; setTraffic(on); trafficRef.current = on; if (mapRef.current) drawTraffic(mapRef.current, on); }} className="pop-item">
                  <span className="flex-1">{tx("Traffic now", "حركة المرور الآن")}</span>
                  <span className={cx("switch scale-[.8]")} aria-checked={traffic} />
                </button>
              </>
            )}
          </Popover>
        </div>
      )}
    </div>
  );
}
