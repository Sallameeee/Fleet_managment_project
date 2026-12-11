"use client";

import { useEffect, useRef, useState } from "react";
import mapboxgl from "mapbox-gl";
import {
  createSpeedZone,
  deleteSpeedZone,
  getRouteSpeedLimits,
  rebuildRouteSpeedLimits,
  setRouteSpeedLimit,
  updateSpeedZone,
  type RouteSpeedLimits,
  type SpeedPiece,
} from "@/lib/manager";
import { useT } from "@/lib/i18n";
import { localizeDigits } from "@/lib/time";
import { useToast } from "@/lib/toast";
import type { MapboxMap } from "@/classic/components/MapView";
import { ROAD_SPEED_LIMITS_UI } from "@/classic/components/SpeedLimitSettings";

const SRC = "speed-limits";
const SEL_SRC = "speed-sel";
const L_SEL = "speed-sel";
const L_SOLID = "speed-solid";
const L_DASH = "speed-dash";
const L_HIT = "speed-hit";
const LAYERS = [L_HIT, L_DASH, L_SOLID, L_SEL];

// One colour per limit (lower = warmer). Grey = no limit known.
const STEPS: [number, string][] = [
  [40, "#dc2626"],
  [50, "#f97316"],
  [60, "#eab308"],
  [70, "#84cc16"],
  [80, "#22c55e"],
  [90, "#14b8a6"],
  [100, "#3b82f6"],
];
const NONE_COLOR = "#64748b";
const COLOR_EXPR = [
  "step",
  ["coalesce", ["get", "kmh"], -1],
  NONE_COLOR,
  0, STEPS[0][1],
  41, STEPS[1][1],
  51, STEPS[2][1],
  61, STEPS[3][1],
  71, STEPS[4][1],
  81, STEPS[5][1],
  91, STEPS[6][1],
] as unknown as mapboxgl.ExpressionSpecification;

// ── geometry helpers (metres, local flat frame — fine for a city-scale line) ──
function metres(a: [number, number], b: [number, number]) {
  const kx = 111320 * Math.cos(((a[1] + b[1]) / 2) * (Math.PI / 180));
  return Math.hypot((b[0] - a[0]) * kx, (b[1] - a[1]) * 110574);
}

/** Nearest point of the route (all pieces) to a click: the chainage along the line. */
function project(pieces: SpeedPiece[], p: [number, number]): { ch: number; d: number } | null {
  let best: { ch: number; d: number } | null = null;
  const kx = 111320 * Math.cos(p[1] * (Math.PI / 180));
  const ky = 110574;
  for (const s of pieces) {
    const c = s.coords;
    if (c.length < 2) continue;
    let total = 0;
    for (let i = 1; i < c.length; i++) total += metres(c[i - 1], c[i]);
    const scale = total > 0 ? (s.b - s.a) / total : 0;
    let run = 0;
    for (let i = 1; i < c.length; i++) {
      const ax = c[i - 1][0] * kx, ay = c[i - 1][1] * ky, bx = c[i][0] * kx, by = c[i][1] * ky;
      const px = p[0] * kx, py = p[1] * ky;
      const dx = bx - ax, dy = by - ay;
      const l2 = dx * dx + dy * dy;
      const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2));
      const d = Math.hypot(px - ax - t * dx, py - ay - t * dy);
      const seg = Math.sqrt(l2);
      if (!best || d < best.d) best = { ch: s.a + (run + t * seg) * scale, d };
      run += seg;
    }
  }
  return best;
}

/** The route's coordinates between two chainages. */
function slice(pieces: SpeedPiece[], a: number, b: number): [number, number][] {
  const out: [number, number][] = [];
  for (const s of pieces) {
    if (s.b <= a || s.a >= b || s.coords.length < 2) continue;
    const c = s.coords;
    const cum = [0];
    for (let i = 1; i < c.length; i++) cum.push(cum[i - 1] + metres(c[i - 1], c[i]));
    const scale = cum[cum.length - 1] > 0 ? (s.b - s.a) / cum[cum.length - 1] : 0;
    const at = (ch: number): [number, number] => {
      const m = scale > 0 ? (ch - s.a) / scale : 0;
      for (let i = 1; i < c.length; i++) {
        if (cum[i] >= m) {
          const seg = cum[i] - cum[i - 1];
          const t = seg > 0 ? (m - cum[i - 1]) / seg : 0;
          return [c[i - 1][0] + t * (c[i][0] - c[i - 1][0]), c[i - 1][1] + t * (c[i][1] - c[i - 1][1])];
        }
      }
      return c[c.length - 1];
    };
    const lo = Math.max(a, s.a), hi = Math.min(b, s.b);
    out.push(at(lo));
    for (let i = 1; i < c.length - 1; i++) {
      const ch = s.a + cum[i] * scale;
      if (ch > lo && ch < hi) out.push(c[i]);
    }
    out.push(at(hi));
  }
  return out;
}

type Pick = { step: "start" | "end" | "form"; a?: number; b?: number };

/**
 * The route coloured by the speed limit in force (VIEW mode of a route), with
 * where every limit comes from, a plain sentence for any point, the route's own
 * limit and the stretches the admin set (picked on the line). Draws its own
 * layers on the route map; removes them when closed.
 */
export default function RouteSpeedPanel({ routeId, map, styleTick }: { routeId: string; map: MapboxMap | null; styleTick: number }) {
  const { t, lang } = useT();
  const toast = useToast();
  const L = (x: string) => localizeDigits(x, lang);
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<RouteSpeedLimits | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [pick, setPick] = useState<Pick | null>(null);
  const [form, setForm] = useState({ limit: "", name: "", all: false });
  const [routeLimit, setRouteLimit] = useState("");
  const [busy, setBusy] = useState(false);
  const dataRef = useRef<RouteSpeedLimits | null>(null);
  const pickRef = useRef<Pick | null>(null);
  const popupRef = useRef<mapboxgl.Popup | null>(null);
  dataRef.current = data;
  pickRef.current = pick;

  async function load() {
    try {
      const d = await getRouteSpeedLimits(routeId);
      setData(d);
      setRouteLimit(d.route_limit_kmh != null ? String(d.route_limit_kmh) : "");
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.loadFailed"));
    }
  }

  // load when opened; while the map data is being read, look again every 20 s
  useEffect(() => {
    if (!open) return;
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, routeId]);
  const building = !!data && !data.profile.usable && ["missing", "pending", "outdated", "building"].includes(data.profile.status);
  useEffect(() => {
    if (!open || !building) return;
    let n = 0;
    const id = setInterval(() => {
      n += 1;
      if (n > 30) clearInterval(id);
      load();
    }, 20000);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, building]);

  // draw / remove the layers
  useEffect(() => {
    if (!map) return;
    const remove = () => {
      for (const id of LAYERS) if (map.getLayer(id)) map.removeLayer(id);
      for (const id of [SRC, SEL_SRC]) if (map.getSource(id)) map.removeSource(id);
      popupRef.current?.remove();
    };
    if (!open || !data) {
      remove();
      return;
    }
    const fc: GeoJSON.FeatureCollection = {
      type: "FeatureCollection",
      features: data.segments
        .filter((s) => s.coords.length >= 2)
        .map((s, i) => ({
          type: "Feature",
          properties: { i, kmh: s.kmh, dashed: s.src === "road_inferred" ? 1 : 0 },
          geometry: { type: "LineString", coordinates: s.coords },
        })),
    };
    const src = map.getSource(SRC) as mapboxgl.GeoJSONSource | undefined;
    if (src) src.setData(fc);
    else {
      map.addSource(SRC, { type: "geojson", data: fc });
      map.addSource(SEL_SRC, { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      map.addLayer({ id: L_SEL, type: "line", source: SEL_SRC, layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": 14, "line-opacity": 0.45 } });
      map.addLayer({ id: L_SOLID, type: "line", source: SRC, filter: ["==", ["get", "dashed"], 0],
        layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": COLOR_EXPR, "line-width": 6 } });
      map.addLayer({ id: L_DASH, type: "line", source: SRC, filter: ["==", ["get", "dashed"], 1],
        layout: { "line-cap": "butt", "line-join": "round" }, paint: { "line-color": COLOR_EXPR, "line-width": 6, "line-dasharray": [1.4, 1.1] } });
      map.addLayer({ id: L_HIT, type: "line", source: SRC, paint: { "line-color": "#000000", "line-width": 22, "line-opacity": 0 } });
    }
  }, [map, open, data, styleTick]);

  // highlight: the selected piece, or the stretch being picked
  useEffect(() => {
    if (!map || !open) return;
    const s = map.getSource(SEL_SRC) as mapboxgl.GeoJSONSource | undefined;
    if (!s || !data) return;
    let coords: [number, number][] = [];
    if (pick?.a != null && pick?.b != null) coords = slice(data.segments, Math.min(pick.a, pick.b), Math.max(pick.a, pick.b));
    else if (sel != null && data.segments[sel]) coords = data.segments[sel].coords;
    s.setData({ type: "FeatureCollection", features: coords.length >= 2 ? [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } }] : [] });
  }, [map, open, data, sel, pick, styleTick]);

  // clicks: explain a point, or pick the ends of a stretch
  useEffect(() => {
    if (!map || !open) return;
    const onClick = (e: mapboxgl.MapMouseEvent) => {
      const d = dataRef.current;
      if (!d) return;
      const p: [number, number] = [e.lngLat.lng, e.lngLat.lat];
      const pk = pickRef.current;
      if (pk && (pk.step === "start" || pk.step === "end")) {
        const pr = project(d.segments, p);
        if (!pr || pr.d > 120) return;
        if (pk.step === "start") setPick({ step: "end", a: pr.ch });
        else setPick({ step: "form", a: Math.min(pk.a ?? 0, pr.ch), b: Math.max(pk.a ?? 0, pr.ch) });
        return;
      }
      const hits = map.queryRenderedFeatures(e.point, { layers: [L_HIT] });
      const i = hits.length ? Number(hits[0].properties?.i) : NaN;
      if (Number.isNaN(i) || !d.segments[i]) {
        setSel(null);
        popupRef.current?.remove();
        return;
      }
      setSel(i);
      const s = d.segments[i];
      const el = document.createElement("div");
      el.dir = lang === "ar" ? "rtl" : "ltr";
      el.style.cssText = "font-size:12px;line-height:1.45;color:#0f172a;max-width:260px";
      const head = document.createElement("div");
      head.style.cssText = "font-weight:700;font-size:13px;margin-bottom:2px";
      head.textContent = s.kmh != null ? L(`${s.kmh} ${t("speed.kmh")}`) : "—";
      const body = document.createElement("div");
      body.textContent = lang === "ar" ? s.explain_ar : s.explain_en;
      el.append(head, body);
      const road = lang === "ar" ? s.name || s.name_en : s.name_en || s.name;
      if (road) {
        const r = document.createElement("div");
        r.style.cssText = "margin-top:3px;color:#475569";
        r.textContent = road;
        el.append(r);
      }
      popupRef.current?.remove();
      popupRef.current = new mapboxgl.Popup({ closeButton: true, maxWidth: "280px" }).setLngLat(e.lngLat).setDOMContent(el).addTo(map);
    };
    const enter = () => (map.getCanvas().style.cursor = "pointer");
    const leave = () => (map.getCanvas().style.cursor = "");
    map.on("click", onClick);
    map.on("mouseenter", L_HIT, enter);
    map.on("mouseleave", L_HIT, leave);
    return () => {
      map.off("click", onClick);
      map.off("mouseenter", L_HIT, enter);
      map.off("mouseleave", L_HIT, leave);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, open, lang]);

  // remove everything on unmount
  useEffect(
    () => () => {
      popupRef.current?.remove();
    },
    [],
  );

  async function saveRouteLimit(v: number | null) {
    setBusy(true);
    try {
      const d = await setRouteSpeedLimit(routeId, v);
      setData(d);
      setRouteLimit(d.route_limit_kmh != null ? String(d.route_limit_kmh) : "");
      toast.success(t("speed.saved"));
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  async function saveZone() {
    if (!pick || pick.a == null || pick.b == null) return;
    const limit = Number(form.limit);
    if (!Number.isFinite(limit) || limit < 10 || limit > 160) {
      setError(lang === "ar" ? "الحد يجب أن يكون بين ١٠ و١٦٠ كم/س." : "The limit must be between 10 and 160 km/h.");
      return;
    }
    setBusy(true);
    try {
      await createSpeedZone({ route_id: routeId, limit_kmh: Math.round(limit), from_m: pick.a, to_m: pick.b,
        name: form.name.trim() || undefined, all_routes: form.all });
      setPick(null);
      setSel(null);
      setForm({ limit: "", name: "", all: false });
      toast.success(t("speed.zone.saved"));
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  async function zoneAction(id: string, action: "pause" | "resume" | "remove") {
    setBusy(true);
    try {
      if (action === "remove") await deleteSpeedZone(id);
      else await updateSpeedZone(id, { is_active: action === "resume" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  async function rebuild() {
    setBusy(true);
    try {
      const r = await rebuildRouteSpeedLimits(routeId);
      toast.success(lang === "ar" ? r.message_ar : r.message_en);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.failed"));
    } finally {
      setBusy(false);
    }
  }

  if (!ROAD_SPEED_LIMITS_UI) return null;

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-ink-800 bg-ink-900/40 px-3 py-2 text-start text-sm text-slate-200 transition-colors hover:border-brand hover:text-white"
      >
        <span>{t("speed.route.button")}</span>
        <span className="flex gap-0.5" aria-hidden>
          {STEPS.slice(1, 6).map(([k, c]) => <span key={k} className="h-2 w-3 rounded-sm" style={{ background: c }} />)}
        </span>
      </button>
    );
  }

  const cov = data?.coverage ?? {};
  const covParts: { k: string; pct: number; cls: string }[] = [
    { k: "tagged", pct: cov.tagged_pct ?? 0, cls: "bg-emerald-500" },
    { k: "continued", pct: cov.continued_pct ?? 0, cls: "bg-teal-300" },
    { k: "inferred", pct: cov.inferred_pct ?? 0, cls: "bg-amber-400" },
    { k: "admin", pct: cov.admin_pct ?? 0, cls: "bg-sky-400" },
    { k: "none", pct: cov.none_pct ?? 0, cls: "bg-slate-600" },
  ];
  const zonesHere = (data?.zones ?? []).filter((z) => z.route_id === routeId || z.on_this_route);
  const selPiece = sel != null ? data?.segments[sel] : null;
  const inputCls = "w-20 rounded-lg border border-ink-700 bg-ink-850 px-2 py-1 text-sm text-slate-100 focus:border-brand focus:outline-none";

  return (
    <section className="space-y-3 rounded-lg border border-ink-800 bg-ink-900/40 px-3 py-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{t("speed.route.button")}</h3>
        <button type="button" onClick={() => { setOpen(false); setPick(null); setSel(null); }} className="text-xs text-slate-500 hover:text-white">
          {t("speed.route.hide")}
        </button>
      </div>
      {error && <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">{error}</div>}
      {!data && !error && <p className="text-xs text-slate-500">{t("common.loading")}</p>}
      {data && (
        <>
          {/* legend */}
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-400">
            {STEPS.map(([k, c]) => (
              <span key={k} className="inline-flex items-center gap-1">
                <span className="h-2 w-4 rounded-sm" style={{ background: c }} />
                {L(String(k))}
              </span>
            ))}
            <span className="text-slate-500">{t("speed.kmh")}</span>
          </div>
          <p className="text-[11px] text-slate-500">{t("speed.route.dashed")}</p>

          {data.profile.status === "no_line" && <p className="text-xs text-amber-300">{t("speed.route.noLine")}</p>}
          {building && <p className="text-xs text-sky-300">{t("speed.route.building")}</p>}
          {!data.profile.usable && data.profile.status === "failed" && <p className="text-xs text-amber-300">{t("speed.route.failed")}</p>}
          {!data.in_force && <p className="text-xs text-amber-300">{t("speed.route.off")}</p>}

          {/* coverage */}
          {data.profile.usable && (
            <div>
              <div className="text-[11px] text-slate-500">{t("speed.route.coverage")}</div>
              <div className="mt-1 flex h-2 overflow-hidden rounded-full bg-ink-800">
                {covParts.filter((p) => p.pct > 0).map((p) => (
                  <span key={p.k} className={p.cls} style={{ width: `${p.pct}%` }} />
                ))}
              </div>
              <ul className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11px] text-slate-400">
                {covParts.map((p) => (
                  <li key={p.k} className="flex items-center gap-1.5">
                    <span className={"h-2 w-2 shrink-0 rounded-full " + p.cls} />
                    <span className="min-w-0 flex-1 truncate">{t(`speed.cov.${p.k}`)}</span>
                    <span className="text-slate-300">{L(`${Math.round(p.pct)}%`)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* selected point */}
          {selPiece && !pick && (
            <div className="rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-xs">
              <div className="font-semibold text-white">{selPiece.kmh != null ? L(`${selPiece.kmh} ${t("speed.kmh")}`) : "—"}</div>
              <p className="mt-0.5 text-slate-300">{lang === "ar" ? selPiece.explain_ar : selPiece.explain_en}</p>
              <button
                type="button"
                onClick={() => { setPick({ step: "form", a: selPiece.a, b: selPiece.b }); setForm((f) => ({ ...f, limit: selPiece.road_kmh != null ? String(selPiece.road_kmh) : "" })); }}
                className="mt-1.5 text-brand-sage hover:underline"
              >
                {t("speed.zone.useThis")}
              </button>
            </div>
          )}
          {!selPiece && !pick && <p className="text-[11px] text-slate-500">{t("speed.route.tapHint")}</p>}

          {/* route limit */}
          {data.route_limit_supported && (
            <div>
              <div className="text-xs text-slate-300">{t("speed.route.limit")}</div>
              <div className="mt-1 flex flex-wrap items-center gap-2">
                <input type="number" min={10} max={160} value={routeLimit} placeholder={t("speed.route.none")}
                  onChange={(e) => setRouteLimit(e.target.value)} className={inputCls} />
                <span className="text-xs text-slate-400">{t("speed.kmh")}</span>
                <button type="button" disabled={busy || routeLimit.trim() === ""} onClick={() => saveRouteLimit(Math.round(Number(routeLimit)))}
                  className="rounded-lg bg-brand px-3 py-1 text-xs font-medium text-white hover:bg-brand-sage disabled:opacity-50">
                  {t("common.save")}
                </button>
                {data.route_limit_kmh != null && (
                  <button type="button" disabled={busy} onClick={() => saveRouteLimit(null)} className="text-xs text-slate-500 hover:text-white">
                    {t("speed.route.clear")}
                  </button>
                )}
              </div>
              <p className="mt-0.5 text-[11px] text-slate-500">{t("speed.route.limitHelp")}</p>
            </div>
          )}

          {/* stretches */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs text-slate-300">{t("speed.zone.title")}</div>
              {!pick && data.segments.length > 0 && (
                <button type="button" onClick={() => { setSel(null); popupRef.current?.remove(); setPick({ step: "start" }); }}
                  className="text-xs text-brand-sage hover:underline">
                  + {t("speed.zone.add")}
                </button>
              )}
            </div>
            {pick && pick.step !== "form" && (
              <div className="flex items-center justify-between gap-2 rounded-lg border border-sky-500/40 bg-sky-500/10 px-3 py-2 text-xs text-sky-200">
                <span>{t(pick.step === "start" ? "speed.zone.pickStart" : "speed.zone.pickEnd")}</span>
                <button type="button" onClick={() => setPick(null)} className="text-slate-400 hover:text-white">{t("common.cancel")}</button>
              </div>
            )}
            {pick?.step === "form" && pick.a != null && pick.b != null && (
              <div className="space-y-2 rounded-lg border border-ink-700 bg-ink-850 px-3 py-2 text-xs">
                <p className="text-slate-400">{L(`${Math.round(pick.b - pick.a)} m`)}</p>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-slate-300">{t("speed.zone.limit")}</span>
                  <input type="number" min={10} max={160} value={form.limit} onChange={(e) => setForm((f) => ({ ...f, limit: e.target.value }))} className={inputCls} autoFocus />
                </div>
                <input type="text" value={form.name} maxLength={120} placeholder={t("speed.zone.name")}
                  onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                  className="w-full rounded-lg border border-ink-700 bg-ink-900 px-2 py-1 text-sm text-slate-100 focus:border-brand focus:outline-none" />
                <label className="flex items-center gap-2 text-slate-300">
                  <input type="checkbox" checked={form.all} onChange={(e) => setForm((f) => ({ ...f, all: e.target.checked }))} />
                  {t("speed.zone.allRoutes")}
                </label>
                <p className="text-[11px] text-slate-500">{t("speed.zone.help")}</p>
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setPick(null)} className="rounded-lg border border-ink-700 px-3 py-1 text-slate-300 hover:text-white">{t("common.cancel")}</button>
                  <button type="button" disabled={busy} onClick={saveZone} className="rounded-lg bg-brand px-3 py-1 font-medium text-white hover:bg-brand-sage disabled:opacity-50">{t("common.save")}</button>
                </div>
              </div>
            )}
            {zonesHere.length === 0 && !pick && <p className="text-[11px] text-slate-500">{t("speed.zone.empty")}</p>}
            <ul className="space-y-1">
              {zonesHere.map((z) => (
                <li key={z.id} className={"flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-lg border border-ink-800 px-2 py-1.5 text-[11px] " + (z.is_active ? "" : "opacity-60")}>
                  <span className="font-semibold text-white">{L(`${z.limit_kmh} ${t("speed.kmh")}`)}</span>
                  <span className="min-w-0 flex-1 truncate text-slate-300">{z.name || "—"}</span>
                  {z.length_m != null && <span className="text-slate-500">{L(`${Math.round(z.length_m)} m`)}</span>}
                  {z.map_kmh != null && z.map_kmh !== z.limit_kmh && (
                    <span className="text-slate-500">{L(t("speed.zone.mapSaid").replace("{kmh}", String(z.map_kmh)))}</span>
                  )}
                  {z.route_id == null && <span className="rounded-full border border-ink-700 px-1.5 text-slate-400">{t("speed.zone.allBadge")}</span>}
                  {!z.is_active && <span className="text-amber-300">{t("speed.zone.paused")}</span>}
                  <span className="flex gap-2">
                    <button type="button" disabled={busy} onClick={() => zoneAction(z.id, z.is_active ? "pause" : "resume")} className="text-slate-400 hover:text-white">
                      {t(z.is_active ? "speed.zone.pause" : "speed.zone.resume")}
                    </button>
                    <button type="button" disabled={busy} onClick={() => zoneAction(z.id, "remove")} className="text-red-300 hover:text-red-200">
                      {t("speed.zone.remove")}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          </div>

          {/* map data status */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-ink-800 pt-2 text-[11px] text-slate-500">
            <span>
              {data.profile.built_at
                ? L(t("speed.route.builtAt").replace("{date}", new Date(data.profile.built_at).toLocaleDateString(lang === "ar" ? "ar-EG" : "en-GB")))
                : ""}
            </span>
            <button type="button" disabled={busy} onClick={rebuild} className="text-slate-400 hover:text-white disabled:opacity-50">
              {t("speed.route.refresh")}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
