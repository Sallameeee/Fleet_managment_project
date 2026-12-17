"""Road speed limits (alerts Task 4) — the admin's controls and the driver's
profile. Shared by BOTH modules (University and School): nothing here reads or
writes module-specific data; every query is scoped to the caller's org.

  GET   /speed-limits/settings                 the policy, fleet maximum, law, how limits combine
  PATCH /speed-limits/settings                 road limits on/off, driver display on/off, grace on/off
  GET   /speed-limits/routes                   every route: profile status + coverage + route limit
  GET   /speed-limits/routes/{id}              the route coloured by the limit in force, with a sentence per piece
  PATCH /speed-limits/routes/{id}              this route's limit (a cap), or none
  POST  /speed-limits/routes/{id}/rebuild      read the map data again (background)
  GET   /speed-limits/zones                    the stretch limits the admin drew
  POST  /speed-limits/zones                    a new stretch limit (on one route, or every route there)
  PATCH /speed-limits/zones/{id}               change / pause it
  DELETE /speed-limits/zones/{id}              remove it
  GET   /speed-limits/trips/{trip_id}          (driver) the limits along the trip's route, for the app

How the limits combine (speed_limits.py): the limit in force at a point =
min(road limit there, the strictest cap). Road limit = the admin's stretch >
map data > the law for buses. Caps = fleet maximum (Edit Logs) · route · bus ·
driver. Road limits switched off -> the caps only.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

import speed_limits as SL
import speed_profile as SP
import trip_lifecycle as lifecycle
from alert_text import ar_num
from auth import require_permission, require_role
from database import supabase
from gps_filter import route_line_coords
from log_settings_logic import effective_log_settings

router = APIRouter(prefix="/speed-limits", tags=["speed-limits"])

MIN_KMH, MAX_KMH = 10, 160

COMBINE = [
    ("The road's limit is the speed sign on that road, exactly as the map data gives it (OpenStreetMap, confirmed by Mapbox). A limit you set for a stretch replaces it. Where no sign is known, the legal limit for that kind of road applies (Article 49).",
     "حد الطريق هو لافتة السرعة على هذا الطريق كما هي في بيانات الخرائط (OpenStreetMap، ويؤكدها Mapbox). والحد الذي تحدده أنت لجزء من الطريق يحل محلها. وحيث لا توجد لافتة معروفة يُطبَّق الحد القانوني لهذا النوع من الطرق (المادة ٤٩)."),
    ("The bus rule (off unless you switch it on): the legal limit for buses by Article 49 (as amended by Decree 1437/2021) is applied where it is lower than the sign, e.g. 80 on a highway signed 120. Every alert then shows both: the road sign and the bus limit.",
     "قاعدة الحافلات (متوقفة ما لم تفعّلها): يُطبَّق الحد القانوني للحافلات حسب المادة ٤٩ (المعدّلة بالقرار ١٤٣٧ لسنة ٢٠٢١) حيث يكون أقل من اللافتة، مثل ٨٠ على طريق سريع لافتته ١٢٠. وعندها يذكر كل تنبيه الاثنين: لافتة الطريق وحد الحافلات."),
    ("A fleet maximum you set is a cap: the limit is never above it, and every alert names it when it is the limit used. This route's, bus's or driver's limit works the same way.",
     "الحد الأقصى للأسطول الذي تحدده يعمل كسقف: لا يزيد الحد عنه أبدًا، وكل تنبيه يذكره عندما يكون هو الحد المطبَّق. وكذلك حد المسار أو الحافلة أو السائق."),
    ("Until you set a fleet maximum, the default 80 km/h applies only where no road limit is known at all. It never lowers a known road limit.",
     "ما لم تحدد حدًا أقصى للأسطول، يُطبَّق الحد الافتراضي ٨٠ كم/س فقط حيث لا يُعرف أي حد للطريق، ولا يخفض أبدًا حد طريق معروفًا."),
    ("When the limit drops, the driver gets a short distance to slow down gently before it counts.",
     "عندما ينخفض الحد، تُعطى للسائق مسافة قصيرة ليخفف سرعته بهدوء قبل أن يُحتسب التجاوز."),
    ("With road limits switched off, only the fleet maximum (or the default) and route, bus or driver limits apply.",
     "إذا أُوقفت حدود الطرق، يُطبَّق الحد الأقصى للأسطول (أو الافتراضي) فقط مع حدود المسار أو الحافلة أو السائق."),
]


# ── helpers ────────────────────────────────────────────────────────────────
def _rules(org_id: str) -> list:
    from routers.trips import _load_active_rules
    return _load_active_rules(org_id)


def _has_route_cap() -> bool:
    return lifecycle.has_col("routes", "speed_limit_kmh")


def _route(route_id: str, org_id: str) -> dict:
    cols = "id, name, geometry, updated_at" + (", speed_limit_kmh" if _has_route_cap() else "")
    rows = supabase.table("routes").select(cols).eq("id", route_id).eq("org_id", org_id).limit(1).execute().data
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found.")
    return rows[0]


def _fleet_view(cap: Optional[dict], eff: dict) -> dict:
    s = eff.get("speeding") or {}
    c = cap or {}
    return {"enabled": cap is not None, "kmh": c.get("fleet") if c.get("fleet") is not None else c.get("fallback"),
            "source": c.get("fleet_src"), "explicit": bool(s.get("explicit")),
            "fallback_only": c.get("fleet") is None and c.get("fallback") is not None}


def _round_coords(coords: list) -> list:
    return [[round(c[0], 6), round(c[1], 6)] for c in coords]


def _piece_out(s: dict, line: "SL.Line", tol_m: float = 2.0) -> dict:
    en, ar = SL.explain(s)
    keep = ("a", "b", "kmh", "src", "road_kmh", "road_src", "conf", "det", "name", "name_en", "cls", "posted",
            "osm", "mb", "map_kmh", "zone_id", "zone_name", "struct", "note", "area", "cap", "cap_src", "grace", "grace_to",
            "cat", "bus_kmh")
    out = {k: s.get(k) for k in keep}
    out["a"], out["b"] = round(s["a"], 1), round(s["b"], 1)
    out["explain_en"], out["explain_ar"] = en, ar
    out["coords"] = _round_coords(SL.simplify(line.slice(s["a"], s["b"]), tol_m))
    return out


def _road_coverage(eff: list, length: float) -> dict:
    return SL.coverage([{"a": s["a"], "b": s["b"], "src": s.get("road_src"), "det": s.get("det")} for s in eff], length)


def _compose_for(org_id: str, route_id: str, coords: list, cap: Optional[dict], grace: bool) -> tuple:
    """(Line, eff pieces, profile row, usable) for a route: the stored profile
    (fresh read, not the ping cache) + the org's stretches + the caps."""
    h = SP.line_hash(coords)
    row = SP._load_row(route_id)
    ok = SP.usable(row, h)
    zones = SP.zones_on_route(SP.zones_for(org_id), route_id)
    base = row if ok else {"route_id": route_id, "segments": [], "line_hash": h, "built_at": None}
    line, eff, _corr = SP.effective(base, coords, zones, cap, grace=grace)
    return line, eff, row, ok


def _status_view(row: Optional[dict], ok: bool, h: str, queued: bool) -> dict:
    st = (row or {}).get("status")
    if row and row.get("line_hash") != h:
        st = "outdated"
    return {"status": st or "missing", "usable": ok, "queued": queued, "built_at": (row or {}).get("built_at"),
            "next_refresh_at": (row or {}).get("next_refresh_at"), "sources": (row or {}).get("sources"),
            "attempts": (row or {}).get("attempts")}


# ── settings ───────────────────────────────────────────────────────────────
class PolicyPatch(BaseModel):
    road_limits: Optional[bool] = None
    driver_display: Optional[bool] = None
    grace: Optional[bool] = None
    bus_law: Optional[bool] = None


@router.get("/settings")
def get_settings(current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    eff = effective_log_settings(org_id)
    cap = SL.caps_for({}, _rules(org_id), eff, None)
    return {
        "policy": SP.policy(eff),
        "engine": {"enabled": SP.enabled(), "mapbox": bool(_mapbox_on())},
        "fleet": _fleet_view(cap, eff),
        "law": {"ref_en": SL.LAW_REF_EN, "ref_ar": SL.LAW_REF_AR, "table": SL.LAW_TABLE,
                "bus_law": SL.BUS_LAW, "sources": SL.LAW_SOURCES, "posted_limits": SL.posted_limits_on()},
        "combine": [{"en": en, "ar": ar} for en, ar in COMBINE],
    }


def _mapbox_on() -> bool:
    try:
        import mapbox_eta
        return bool(mapbox_eta.token()) and os.getenv("ROAD_LIMITS_MAPBOX", "1") != "0"
    except Exception:
        return False


@router.patch("/settings")
def patch_settings(body: PolicyPatch, current_user: dict = Depends(require_permission("manage_settings"))):
    org_id = current_user["org_id"]
    try:
        rows = supabase.table("organizations").select("log_settings").eq("id", org_id).limit(1).execute().data
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not read settings: {exc}")
    ls = dict((rows[0].get("log_settings") or {}) if rows else {})
    pol = dict(ls.get("speed_policy") or {})
    for k, v in body.model_dump(exclude_none=True).items():
        pol[k] = bool(v)
    ls["speed_policy"] = pol
    try:
        supabase.table("organizations").update({"log_settings": ls}).eq("id", org_id).execute()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not save settings: {exc}")
    return get_settings(current_user)


# ── routes ─────────────────────────────────────────────────────────────────
@router.get("/routes")
def list_routes(current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    cols = "id, name, is_active" + (", speed_limit_kmh" if _has_route_cap() else "")
    routes = supabase.table("routes").select(cols).eq("org_id", org_id).order("name").execute().data or []
    try:
        profs = {p["route_id"]: p for p in (supabase.table(SP.TABLE).select("route_id, status, coverage, built_at")
                                             .eq("org_id", org_id).execute().data or [])}
    except Exception:
        profs = {}
    out = []
    for r in routes:
        p = profs.get(r["id"]) or {}
        out.append({"route_id": r["id"], "name": r.get("name"), "is_active": r.get("is_active"),
                    "speed_limit_kmh": r.get("speed_limit_kmh"), "status": p.get("status") or "missing",
                    "coverage": p.get("coverage") or {}, "built_at": p.get("built_at")})
    return {"routes": out}


@router.get("/routes/{route_id}")
def route_limits(route_id: str, current_user: dict = Depends(require_permission("manage_routes"))):
    """The route coloured by the limit in force (fleet maximum + this route's
    limit; a bus or driver limit is per trip), with one sentence per piece."""
    org_id = current_user["org_id"]
    r = _route(route_id, org_id)
    eff_settings = effective_log_settings(org_id)
    pol = SP.policy(eff_settings)
    rules = _rules(org_id)
    route_cap = r.get("speed_limit_kmh")
    cap = SL.caps_for({}, rules, eff_settings, route_cap)
    fleet = SL.caps_for({}, rules, eff_settings, None)
    coords = route_line_coords(r.get("geometry"))
    head = {"route_id": route_id, "name": r.get("name"), "policy": pol, "in_force": pol["road_limits"] and SP.enabled(),
            "route_limit_kmh": route_cap, "route_limit_supported": _has_route_cap(), "fleet": _fleet_view(fleet, eff_settings),
            "cap": cap}
    if not coords or len(coords) < 2:
        return {**head, "profile": {"status": "no_line", "usable": False, "queued": False}, "segments": [],
                "coverage": {}, "length_m": 0, "zones": []}
    h = SP.line_hash(coords)
    line, eff, row, ok = _compose_for(org_id, route_id, coords, cap, pol["grace"])
    queued = SP.needs_build(row, h) and SP.schedule_build(route_id, "admin opened the route")
    try:  # every stretch of this route + the org-wide ones, paused ones too (to resume them)
        zones = [z for z in (supabase.table(SP.ZONES).select("*").eq("org_id", org_id).execute().data or [])
                 if z.get("route_id") in (None, route_id)]
    except Exception:
        zones = []
    iv = SL.zone_intervals(line, zones)
    on_line = {str(z.get("id")) for _a, _b, z in iv}
    return {**head, "profile": _status_view(row, ok, h, bool(queued)), "length_m": round(line.length, 1),
            "segments": [_piece_out(s, line) for s in eff], "coverage": _road_coverage(eff, line.length),
            "zones": [{**_zone_out(z), "on_this_route": str(z.get("id")) in on_line} for z in zones]}


class RouteLimitPatch(BaseModel):
    speed_limit_kmh: Optional[int] = Field(None, description="This route's limit (a cap), km/h; null = none.")


@router.patch("/routes/{route_id}")
def set_route_limit(route_id: str, body: RouteLimitPatch, current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    _route(route_id, org_id)
    if not _has_route_cap():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Route limits need migration 059.")
    v = body.speed_limit_kmh
    if v is not None and not (MIN_KMH <= v <= MAX_KMH):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"The limit must be between {MIN_KMH} and {MAX_KMH} km/h.")
    supabase.table("routes").update({"speed_limit_kmh": v}).eq("id", route_id).eq("org_id", org_id).execute()
    return route_limits(route_id, current_user)


@router.post("/routes/{route_id}/rebuild")
def rebuild(route_id: str, current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    _route(route_id, org_id)
    queued = SP.schedule_build(route_id, "admin asked for a refresh")
    return {"route_id": route_id, "queued": queued,
            "message_en": "The map data for this route is being read again. It takes a few minutes." if queued
            else "This route's map data is already being read.",
            "message_ar": "يُعاد الآن قراءة بيانات الخرائط لهذا المسار، ويستغرق ذلك بضع دقائق." if queued
            else "بيانات الخرائط لهذا المسار قيد القراءة بالفعل."}


# ── stretch limits (zones) ─────────────────────────────────────────────────
def _zone_out(z: dict) -> dict:
    return {k: z.get(k) for k in ("id", "route_id", "name", "limit_kmh", "coords", "from_m", "to_m", "length_m",
                                  "map_kmh", "note", "is_active", "created_at", "updated_at")}


class ZoneCreate(BaseModel):
    route_id: str = Field(..., description="The route the stretch was drawn on.")
    limit_kmh: int
    from_m: Optional[float] = None
    to_m: Optional[float] = None
    from_point: Optional[List[float]] = Field(None, description="[lng, lat] of one end (projected onto the line).")
    to_point: Optional[List[float]] = Field(None, description="[lng, lat] of the other end.")
    name: Optional[str] = None
    note: Optional[str] = None
    all_routes: bool = Field(False, description="Apply on every route that runs along this stretch.")


class ZonePatch(BaseModel):
    limit_kmh: Optional[int] = None
    name: Optional[str] = None
    note: Optional[str] = None
    is_active: Optional[bool] = None


def _project(line: "SL.Line", pt: Optional[List[float]]) -> Optional[float]:
    if not pt or len(pt) < 2:
        return None
    c = line.candidates(float(pt[1]), float(pt[0]), 300.0)
    return min(c)[1] if c else None


@router.get("/zones")
def list_zones(current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    try:
        rows = supabase.table(SP.ZONES).select("*").eq("org_id", org_id).order("created_at", desc=True).execute().data or []
    except Exception:
        rows = []
    return {"zones": [_zone_out(z) for z in rows]}


@router.post("/zones", status_code=status.HTTP_201_CREATED)
def create_zone(body: ZoneCreate, current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    if not (MIN_KMH <= body.limit_kmh <= MAX_KMH):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"The limit must be between {MIN_KMH} and {MAX_KMH} km/h.")
    r = _route(body.route_id, org_id)
    coords = route_line_coords(r.get("geometry"))
    if not coords or len(coords) < 2:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This route has no road line to draw on.")
    line = SL.Line(coords)
    a = body.from_m if body.from_m is not None else _project(line, body.from_point)
    b = body.to_m if body.to_m is not None else _project(line, body.to_point)
    if a is None or b is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pick both ends of the stretch on the route line.")
    a, b = sorted((max(0.0, float(a)), min(line.length, float(b))))
    if b - a < 20:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The stretch must be at least 20 m long.")
    seg_coords = _round_coords(SL.simplify(line.slice(a, b), 1.5))
    # what the map data said there (kept to show the correction)
    row = SP._load_row(body.route_id)
    map_kmh = None
    if SP.usable(row, SP.line_hash(coords)):
        vals = [s.get("kmh") for s in row.get("segments") or [] if s["b"] > a and s["a"] < b and s.get("kmh") is not None]
        map_kmh = min(vals) if vals else None
    rec = {"org_id": org_id, "route_id": None if body.all_routes else body.route_id,
           "name": (body.name or "").strip()[:120] or None, "limit_kmh": int(body.limit_kmh), "coords": seg_coords,
           "from_m": round(a, 1), "to_m": round(b, 1), "length_m": round(b - a, 1), "map_kmh": map_kmh,
           "note": (body.note or "").strip()[:500] or None, "is_active": True, "created_by": current_user.get("id")}
    try:
        z = supabase.table(SP.ZONES).insert(rec).execute().data[0]
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Could not save the stretch: {exc}")
    SP.forget_zones(org_id)
    return _zone_out(z)


def _own_zone(zone_id: str, org_id: str) -> dict:
    rows = supabase.table(SP.ZONES).select("*").eq("id", zone_id).eq("org_id", org_id).limit(1).execute().data
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stretch not found.")
    return rows[0]


@router.patch("/zones/{zone_id}")
def update_zone(zone_id: str, body: ZonePatch, current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    _own_zone(zone_id, org_id)
    upd = body.model_dump(exclude_none=True)
    if "limit_kmh" in upd and not (MIN_KMH <= upd["limit_kmh"] <= MAX_KMH):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"The limit must be between {MIN_KMH} and {MAX_KMH} km/h.")
    if "name" in upd:
        upd["name"] = upd["name"].strip()[:120] or None
    if "note" in upd:
        upd["note"] = upd["note"].strip()[:500] or None
    upd["updated_at"] = datetime.now(timezone.utc).isoformat()
    z = supabase.table(SP.ZONES).update(upd).eq("id", zone_id).eq("org_id", org_id).execute().data
    SP.forget_zones(org_id)
    return _zone_out(z[0] if z else _own_zone(zone_id, org_id))


@router.delete("/zones/{zone_id}")
def delete_zone(zone_id: str, current_user: dict = Depends(require_permission("manage_routes"))):
    org_id = current_user["org_id"]
    _own_zone(zone_id, org_id)
    supabase.table(SP.ZONES).delete().eq("id", zone_id).eq("org_id", org_id).execute()
    SP.forget_zones(org_id)
    return {"deleted": zone_id}


# ── driver ─────────────────────────────────────────────────────────────────
@router.get("/trips/{trip_id}")
def driver_profile(trip_id: str, current_user: dict = Depends(require_role("driver"))):
    """The limits along this trip's route, for the driver app (own trip only).
    The app finds its place on the line itself (heading + continuity) and shows
    the limit; off the line it uses the limit the server returns with every
    ping upload. `display` false = the org switched the driver display off."""
    org_id = current_user["org_id"]
    rows = (supabase.table("trips").select("id, org_id, driver_id, vehicle_id, route_id, status")
            .eq("id", trip_id).eq("org_id", org_id).limit(1).execute().data)
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trip not found.")
    trip = rows[0]
    if trip["driver_id"] != current_user["id"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This trip belongs to another driver.")
    eff_settings = effective_log_settings(org_id)
    pol = SP.policy(eff_settings)
    display = SP.driver_display(eff_settings)
    # "Slow down" on the phone starts at the same margin the server counts a fix
    # as over (episodes.SPEED_MARGIN_KMH), well before an event (10 s).
    import episodes as _ep
    warn_over = int(_ep.SPEED_MARGIN_KMH) if SL.driver_sign_applied() else 3
    base = {"trip_id": trip_id, "route_id": trip.get("route_id"), "display": display, "warn_over_kmh": warn_over, "warn_after_s": 4,
            "labels": {"limit_ar": "حد السرعة", "limit_en": "Speed limit", "slow_ar": "خفّف السرعة", "slow_en": "Slow down",
                       "ahead_ar": "حد أقل بعد قليل", "ahead_en": "Lower limit ahead"}}
    cap = SL.caps_for(trip, _rules(org_id), eff_settings, None)
    route_cap = None
    coords = None
    if trip.get("route_id"):
        try:
            r = _route(trip["route_id"], org_id)
            route_cap = r.get("speed_limit_kmh")
            coords = route_line_coords(r.get("geometry"))
        except HTTPException:
            coords = None
        cap = SL.caps_for(trip, _rules(org_id), eff_settings, route_cap)
    if cap is None:
        return {**base, "display": False, "cap": None, "segments": []}
    base["cap"] = {"kmh": cap.get("kmh") if cap.get("kmh") is not None else cap.get("fallback"),
                   "src": cap.get("src") or ("default" if cap.get("fallback") is not None else None), "fleet": cap.get("fleet")}
    if not coords or len(coords) < 2:
        return {**base, "segments": []}
    if not (pol["road_limits"] and SP.enabled()):
        line = SL.Line(coords)
        eff = SL.compose([], line.length, [], cap, grace=False)
    else:
        line, eff, _row, _ok = _compose_for(org_id, trip["route_id"], coords, cap, pol["grace"])
    segs = []
    for s in eff:
        en, ar = SL.SRC_LABEL.get(s.get("src") or "", ("", ""))
        segs.append({"a": round(s["a"], 1), "b": round(s["b"], 1), "kmh": s.get("kmh"), "src": s.get("src"),
                     "label_ar": ar, "label_en": en, "road_ar": s.get("name") or "", "road_en": s.get("name_en") or "",
                     "grace": bool(s.get("grace")), "coords": _round_coords(SL.simplify(line.slice(s["a"], s["b"]), 3.0)),
                     # the posted / road limit next to the APPLIED one (kmh), so the
                     # driver is told when the bus rule or a fleet limit is lower
                     **({"road_kmh": s.get("road_kmh"), "grace_to": s.get("grace_to")} if SL.driver_sign_applied() else {})})
    return {**base, "length_m": round(line.length, 1), "segments": segs,
            "text_ar": f"حد السرعة {ar_num(int(base['cap']['kmh']))} كم/س" if base["cap"].get("kmh") else ""}
