"""Route management routes — org-scoped, permission-gated.

A route is an ordered list of POINTS (alerts Task 3):
  * stops      route_stops — numbered, with a waiting time and a scheduled time;
               the only points any driver / rider / report ever sees;
  * waypoints  route_waypoints (migration 058) — pass-through points that only
               make the route line follow a road: no dwell, no schedule, never
               a stop anywhere.
The editor sends `points` in order with their kind; switching a point between
stop and waypoint keeps its id and position, and a stop's own data (waiting
time, scheduled time) is set aside on the waypoint so it comes back.

Saves are atomic and IN PLACE (DB function route_save_points): stop ids survive
edits, so past trips keep their stop history and the learned travel times stay.
The route_stops.geog PostGIS point is set by a DB trigger from lat/lng.
SHARED by School and University (a route is a route; org-scoped).
"""

import logging
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from auth import require_permission
from database import supabase

router = APIRouter(prefix="/routes", tags=["routes"])
log = logging.getLogger("routes")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def waypoints_enabled() -> bool:
    """ROUTE_WAYPOINTS_ENABLED (ON unless 0): the editor's pass-through points."""
    return os.getenv("ROUTE_WAYPOINTS_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no")


class RouteStopCreate(BaseModel):
    name: str = Field(..., min_length=1)
    lat: float
    lng: float
    stop_order: int
    # Per-stop WAITING TIME (minutes) the driver holds for passengers. Defaults
    # to 4 when not provided. Doubles as the "required dwell" for the short-stop
    # alert (see routers/trips.py) and the upcoming driver-app arrival timer.
    dwell_minutes: int = 4
    arrival_time: Optional[time] = None  # manager-entered arrival at this stop


class RoutePointIn(BaseModel):
    """One point of the route, in order. kind='waypoint' = pass-through only."""
    id: Optional[str] = None  # keeps the point's identity (and its history) across edits / switches
    kind: str = "stop"
    name: Optional[str] = None
    lat: float
    lng: float
    dwell_minutes: Optional[int] = None
    arrival_time: Optional[time] = None


class RouteCreate(BaseModel):
    name: str = Field(..., min_length=1)
    geometry: Optional[dict] = None  # GeoJSON road path, stored as-is (jsonb)
    total_km: Optional[float] = None
    est_minutes: Optional[int] = None
    start_time: Optional[time] = None  # departure time of the first stop
    color: Optional[str] = None  # hex line color, e.g. "#3AA76D"
    stops: List[RouteStopCreate] = Field(default_factory=list)
    # NEW (Task 3): the ordered stops AND waypoints. When given, `stops` is ignored.
    points: Optional[List["RoutePointIn"]] = None


# Update reuses the same shape as create: a full replace of name/meta + stops.
class RouteUpdate(RouteCreate):
    pass


def _delete_route(route_id: str) -> None:
    """Best-effort rollback: remove a route (its stops and waypoints cascade)."""
    try:
        supabase.table("routes").delete().eq("id", route_id).execute()
    except Exception:
        pass


def _hm(v) -> Optional[str]:
    if v is None or v == "":
        return None
    return v.isoformat() if isinstance(v, time) else str(v)


def _stop_view(s: dict) -> dict:
    return {"id": s["id"], "name": s["name"], "stop_order": s["stop_order"], "lat": s["lat"], "lng": s["lng"],
            "dwell_minutes": s["dwell_minutes"], "arrival_time": s.get("arrival_time")}


def _points(stops: list, waypoints: list) -> list:
    """Stops and waypoints merged in route order, each with its kind. A
    waypoint carries the stop data set aside for it (`aside`)."""
    by_stop: dict = {}
    for w in sorted(waypoints, key=lambda w: (w.get("after_stop_order") or 0, w.get("seq") or 0)):
        by_stop.setdefault(w.get("after_stop_order"), []).append(w)
    out = []
    for s in sorted(stops, key=lambda s: s["stop_order"]):
        out.append({**_stop_view(s), "kind": "stop"})
        for w in by_stop.get(s["stop_order"], []):
            out.append({"id": w["id"], "kind": "waypoint", "name": w.get("name"), "lat": w["lat"], "lng": w["lng"],
                        "after_stop_order": w.get("after_stop_order"), "seq": w.get("seq"),
                        "aside": {"dwell_minutes": w.get("stop_dwell_minutes"), "arrival_time": w.get("stop_arrival_time")}})
    return out


def _serialize_route(route: dict, stops: list, waypoints: Optional[list] = None) -> dict:
    """Shared response shape for a route + its ordered stops (+ waypoints).
    `stops` stays exactly what it always was (real stops only)."""
    ordered = sorted(stops, key=lambda s: s["stop_order"])
    wps = waypoints or []
    return {
        "id": route["id"],
        "name": route["name"],
        "geometry": route.get("geometry"),
        "total_km": route.get("total_km"),
        "est_minutes": route.get("est_minutes"),
        "start_time": route.get("start_time"),
        "color": route.get("color"),
        "is_active": route.get("is_active"),
        "created_at": route.get("created_at"),
        "updated_at": route.get("updated_at"),
        "stops": [_stop_view(s) for s in ordered],
        "waypoints": [{"id": w["id"], "name": w.get("name"), "lat": w["lat"], "lng": w["lng"],
                       "after_stop_order": w.get("after_stop_order"), "seq": w.get("seq")} for w in wps],
        "points": _points(ordered, wps),
    }


def _split_points(body: "RouteCreate") -> tuple:
    """(stops, waypoints) rows for route_save_points from the request. With
    `points`: stops are numbered in order; a waypoint belongs to the stretch
    after the stop before it. The first and the last point must be stops."""
    if body.points is None:
        stops = [{"id": None, "name": s.name, "stop_order": s.stop_order, "lat": s.lat, "lng": s.lng,
                  "dwell_minutes": s.dwell_minutes, "arrival_time": _hm(s.arrival_time)} for s in body.stops]
        return stops, []
    pts = body.points
    if pts and (pts[0].kind == "waypoint" or pts[-1].kind == "waypoint"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="The first and the last point of a route must be stops (the trip starts and ends there).")
    stops, wps = [], []
    seq = 0
    for p in pts:
        pid = p.id if p.id and _UUID.match(p.id) else None
        if p.kind not in ("stop", "waypoint"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown point kind '{p.kind}'.")
        if p.kind == "stop":
            name = (p.name or "").strip() or f"Stop {len(stops) + 1}"
            stops.append({"id": pid, "name": name, "stop_order": len(stops) + 1, "lat": p.lat, "lng": p.lng,
                          "dwell_minutes": 4 if p.dwell_minutes is None else max(0, int(p.dwell_minutes)),
                          "arrival_time": _hm(p.arrival_time)})
            seq = 0
        else:
            if not waypoints_enabled():
                continue
            seq += 1
            wps.append({"id": pid, "after_stop_order": len(stops), "seq": seq, "lat": p.lat, "lng": p.lng,
                        "name": (p.name or "").strip() or None,
                        "stop_dwell_minutes": p.dwell_minutes, "stop_arrival_time": _hm(p.arrival_time)})
    return stops, wps


def _validate_stops(stops: list) -> None:
    if not stops:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A route must have at least one stop.",
        )
    orders = [s["stop_order"] for s in stops]
    if len(orders) != len(set(orders)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duplicate stop_order values are not allowed; each stop must have a unique order.",
        )


def _load_points(route_id: str) -> tuple:
    stops = (supabase.table("route_stops").select("id, name, stop_order, lat, lng, dwell_minutes, arrival_time")
             .eq("route_id", route_id).order("stop_order", desc=False).execute().data) or []
    try:
        wps = (supabase.table("route_waypoints")
               .select("id, after_stop_order, seq, lat, lng, name, stop_dwell_minutes, stop_arrival_time")
               .eq("route_id", route_id).execute().data) or []
    except Exception:
        wps = []
    return stops, wps


def _save_points(route_id: str, stops: list, wps: list) -> dict:
    """Atomic in-place save (route_save_points, migration 058): ids kept,
    history never deleted, all-or-nothing."""
    res = supabase.rpc("route_save_points", {"p_route_id": route_id, "p_stops": stops, "p_waypoints": wps}).execute()
    data = res.data
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def _log_switches(org_id: str, route_id: str, switched: dict, stops: list, wps: list, user_id: Optional[str]) -> None:
    """route_point_changes: which point became a waypoint / a stop, and by whom."""
    names = {x.get("id"): x.get("name") for x in stops + wps if x.get("id")}
    rows = []
    for change in ("stop_to_waypoint", "waypoint_to_stop"):
        for pid in switched.get(change) or []:
            rows.append({"org_id": org_id, "route_id": route_id, "point_id": pid, "change": change,
                         "name": names.get(pid), "changed_by": user_id})
    if rows:
        try:
            supabase.table("route_point_changes").insert(rows).execute()
        except Exception as exc:
            log.info("route_point_changes insert failed: %s", str(exc)[:160])


def _get_owned_route(route_id: str, org_id: str) -> dict:
    """Fetch a route scoped to the caller's org, or 404. Enforces tenant isolation."""
    res = (
        supabase.table("routes")
        .select("*")
        .eq("id", route_id)
        .eq("org_id", org_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found.")
    return res.data[0]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_route(
    body: RouteCreate,
    current_user: dict = Depends(require_permission("manage_routes")),
):
    # Tenant isolation: org is always the caller's own, from their token.
    org_id = current_user["org_id"]
    stops, wps = _split_points(body)
    _validate_stops(stops)
    for x in stops + wps:  # a brand-new route has no points of its own yet
        x["id"] = None

    try:
        route_response = (
            supabase.table("routes")
            .insert(
                {
                    "org_id": org_id,  # caller's org, NOT from the body
                    "name": body.name,
                    "geometry": body.geometry,
                    "total_km": body.total_km,
                    "est_minutes": body.est_minutes,
                    "start_time": body.start_time.isoformat() if body.start_time else None,
                    "color": body.color,
                    "is_active": True,
                }
            )
            .execute()
        )
        route = route_response.data[0]
        route_id = route["id"]
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not create route: {exc}",
        )

    try:
        _save_points(route_id, stops, wps)
    except Exception as exc:
        _delete_route(route_id)  # rollback the route (its points cascade)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not create route stops (route was rolled back): {exc}",
        )
    _queue_speed_profile(route_id)
    st, wp = _load_points(route_id)
    return _serialize_route(route, st, wp)


def _queue_speed_profile(route_id: str) -> None:
    """Road speed limits (Task 4): read the road limits along the new / edited
    line in the background. Never blocks or fails the save."""
    try:
        import speed_profile
        speed_profile.schedule_build(route_id, "route saved")
    except Exception:
        pass
    # Driver navigation: the manoeuvres along the new / edited line.
    try:
        import route_guidance
        route_guidance.schedule_build(route_id, "route saved")
    except Exception:
        pass


def _usage(route_ids: list) -> dict:
    """Per route: the upcoming runs (assignments from today, Cairo) and their
    start times, and the trips running now — so the editor can say how a
    schedule change applies."""
    out = {rid: {"upcoming_runs": 0, "start_times": [], "active_trips": 0} for rid in route_ids}
    if not route_ids:
        return out
    try:
        from capacity_logic import LOCAL_TZ
        today = datetime.now(LOCAL_TZ).date().isoformat()
        rows = (supabase.table("assignments").select("route_id, start_time, trip_date")
                .in_("route_id", route_ids).gte("trip_date", today).limit(5000).execute().data) or []
        for a in rows:
            u = out.get(a["route_id"])
            if u is None:
                continue
            u["upcoming_runs"] += 1
            hm = (a.get("start_time") or "")[:5]
            if hm and hm not in u["start_times"]:
                u["start_times"].append(hm)
        for u in out.values():
            u["start_times"].sort()
        act = (supabase.table("trips").select("route_id").in_("route_id", route_ids).eq("status", "active")
               .execute().data) or []
        for t in act:
            if t.get("route_id") in out:
                out[t["route_id"]]["active_trips"] += 1
    except Exception as exc:
        log.info("route usage failed: %s", str(exc)[:160])
    return out


@router.get("")
def list_routes(
    current_user: dict = Depends(require_permission("manage_routes")),
):
    # Tenant isolation: only the caller's own org.
    org_id = current_user["org_id"]

    routes_result = (
        supabase.table("routes")
        .select("id, name, total_km, est_minutes, start_time, color, geometry, is_active, created_at, updated_at")
        .eq("org_id", org_id)
        .order("created_at", desc=True)  # newest first
        .execute()
    )
    routes = routes_result.data
    route_ids = [r["id"] for r in routes]

    # Fetch all stops (and waypoints) for these routes in one query each.
    stops_by_route: dict = {}
    wps_by_route: dict = {}
    if route_ids:
        stops_result = (
            supabase.table("route_stops")
            .select("id, route_id, name, stop_order, lat, lng, dwell_minutes, arrival_time")
            .in_("route_id", route_ids)
            .order("stop_order", desc=False)
            .execute()
        )
        for s in stops_result.data:
            stops_by_route.setdefault(s["route_id"], []).append(s)
        try:
            for w in (supabase.table("route_waypoints")
                      .select("id, route_id, after_stop_order, seq, lat, lng, name, stop_dwell_minutes, stop_arrival_time")
                      .in_("route_id", route_ids).execute().data) or []:
                wps_by_route.setdefault(w["route_id"], []).append(w)
        except Exception:
            pass
    usage = _usage(route_ids)

    for r in routes:
        st = stops_by_route.get(r["id"], [])
        wp = wps_by_route.get(r["id"], [])
        r["stops"] = [_stop_view(s) for s in st]
        r["waypoints"] = [{"id": w["id"], "name": w.get("name"), "lat": w["lat"], "lng": w["lng"],
                           "after_stop_order": w.get("after_stop_order"), "seq": w.get("seq")} for w in wp]
        r["points"] = _points(st, wp)
        r["usage"] = usage.get(r["id"])

    return {"count": len(routes), "routes": routes}


@router.patch("/{route_id}")
def update_route(
    route_id: str,
    body: RouteUpdate,
    current_user: dict = Depends(require_permission("manage_routes")),
):
    """Update a route's name/meta and its points, in ONE transaction, IN PLACE.

    Stops keep their ids (route_save_points): past trips keep their stop
    history, the learned travel times stay, and a point switched between stop
    and waypoint keeps its identity. A running trip keeps the schedule it
    started with (trips.schedule); the next trips use the new times.
    """
    org_id = current_user["org_id"]
    _get_owned_route(route_id, org_id)  # 404 if not ours (tenant isolation)
    stops, wps = _split_points(body)
    _validate_stops(stops)

    try:
        updated = (
            supabase.table("routes")
            .update(
                {
                    "name": body.name,
                    "geometry": body.geometry,
                    "total_km": body.total_km,
                    "est_minutes": body.est_minutes,
                    "start_time": body.start_time.isoformat() if body.start_time else None,
                    "color": body.color,
                    # Bump on every edit so the app can detect route/stop changes.
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", route_id)
            .eq("org_id", org_id)
            .execute()
        )
        route = updated.data[0]
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not update route: {exc}",
        )

    try:
        switched = _save_points(route_id, stops, wps)
    except Exception as exc:
        # One transaction: nothing of the points changed.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not update route stops (nothing was changed): {exc}",
        )
    _log_switches(org_id, route_id, switched, stops, wps, current_user.get("id"))
    _queue_speed_profile(route_id)
    st, wp = _load_points(route_id)
    out = _serialize_route(route, st, wp)
    out["switched"] = switched
    return out


@router.get("/{route_id}/learned-times")
def learned_times(
    route_id: str,
    start: Optional[str] = Query(None, description="HH:MM the run starts (Cairo)."),
    current_user: dict = Depends(require_permission("manage_routes")),
):
    """What this route's REAL trips took between consecutive stops (median,
    trusted buckets only, for the time of day the run starts) and how long the
    bus really waits at each stop — the "auto-fill times" uses these before the
    road-and-traffic estimate whenever enough trips were learned."""
    org_id = current_user["org_id"]
    _get_owned_route(route_id, org_id)
    stops, _ = _load_points(route_id)
    try:
        import eta_learn as el
        import eta_runtime
        model = eta_runtime.model_for(route_id, org_id)
    except Exception:
        model = None
    if not model or len(stops) < 2:
        return {"route_id": route_id, "trips_learned": (model or {}).get("trips_learned", 0), "stretches": [], "dwell": []}
    from capacity_logic import LOCAL_TZ
    day = datetime.now(LOCAL_TZ).date()
    while day.weekday() in (4, 5):  # Friday / Saturday: the Egyptian weekend -> next working day
        day += timedelta(days=1)
    hm = (start or "07:00")[:5]
    try:
        h, m = int(hm[:2]), int(hm[3:5])
    except ValueError:
        h, m = 7, 0
    when = datetime(day.year, day.month, day.day, h, m, tzinfo=LOCAL_TZ)
    stretches, dwell = [], []
    for a, b in zip(stops, stops[1:]):
        st = el.lookup(model, "travel", a["id"], b["id"], when)
        if st:
            stretches.append({"from_stop_id": a["id"], "to_stop_id": b["id"], "median_s": st["median"],
                              "p75_s": st["p75"], "n": st["n"], "trips": st.get("trips"), "level": st["level"]})
            when += timedelta(seconds=st["median"])
        dw = el.lookup(model, "dwell", b["id"], b["id"], when)
        if dw:
            dwell.append({"stop_id": b["id"], "median_s": dw["median"], "n": dw["n"]})
            when += timedelta(seconds=dw["median"])
    return {"route_id": route_id, "trips_learned": model.get("trips_learned", 0), "stretches": stretches, "dwell": dwell}


def _median(xs: list) -> Optional[float]:
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


@router.get("/{route_id}/on-time")
def on_time(
    route_id: str,
    days: int = Query(30, ge=1, le=180),
    current_user: dict = Depends(require_permission("manage_routes")),
):
    """On-time performance of every stop over the last `days` days (from the
    arrival / departure events), with a suggested time where the bus is
    consistently early or late — so the admin can make the schedule match the
    road instead of living with the same alert every day."""
    org_id = current_user["org_id"]
    route = _get_owned_route(route_id, org_id)
    stops, _ = _load_points(route_id)
    import schedule as sched
    win = sched.window(org_id)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    try:
        rows = (supabase.table("alert_events").select("trip_id, type, metrics, started_at")
                .eq("org_id", org_id).eq("route_id", route_id).in_("type", ["stop_arrival", "stop_departure"])
                .gte("started_at", since).limit(5000).execute().data) or []
    except Exception:
        rows = []
    per: dict = {}
    trips = set()
    for r in rows:
        m = r.get("metrics") or {}
        if r["type"] == "stop_departure" and not m.get("first"):
            continue  # only the start is judged by its departure
        if m.get("basis") == "trip_start" or m.get("delta_s") is None or not m.get("stop_id"):
            continue
        per.setdefault(m["stop_id"], []).append(float(m["delta_s"]))
        trips.add(r.get("trip_id"))
    tpl = sched.template(route.get("start_time"), stops)
    anchor = tpl.get("anchor_min")
    out = []
    tot = ok = 0
    for e, s in zip(tpl["stops"], stops):
        ds = per.get(s["id"], [])
        n = len(ds)
        on = sum(1 for d in ds if sched.classify(d, win["early_min"], win["late_min"]) == "on_time")
        early = sum(1 for d in ds if sched.classify(d, win["early_min"], win["late_min"]) == "early")
        late = n - on - early
        med = _median(ds)
        suggest = None
        if n >= 3 and med is not None and anchor is not None and e.get("off_min") is not None \
                and sched.classify(med, win["early_min"], win["late_min"]) != "on_time":
            mins = (anchor + e["off_min"] + med / 60.0) % (24 * 60)
            suggest = f"{int(mins // 60):02d}:{int(round(mins % 60)) % 60:02d}"
        tot += n
        ok += on
        out.append({"stop_id": s["id"], "name": s["name"], "stop_order": s["stop_order"], "first": e["first"],
                    "scheduled": (route.get("start_time") if e["first"] else s.get("arrival_time")),
                    "n": n, "on_time": on, "early": early, "late": late,
                    "median_delta_min": round(med / 60.0, 1) if med is not None else None,
                    "suggest": suggest})
    return {"route_id": route_id, "days": days, "trips": len(trips), "window": win,
            "on_time_pct": round(100.0 * ok / tot, 1) if tot else None, "stops": out}


@router.delete("/{route_id}", status_code=status.HTTP_200_OK)
def delete_route(
    route_id: str,
    current_user: dict = Depends(require_permission("manage_routes")),
):
    """Delete a route and its stops. Blocked if any assignment still uses it.

    Historical trips keep their route_id column but it's nulled out (route_name
    just shows blank for them going forward); we only guard against assignments,
    which are the forward-looking schedule and would break if their route
    vanished. SHARED logic — identical for school and university, no module
    branching: a route is a route regardless of org module.
    """
    org_id = current_user["org_id"]
    _get_owned_route(route_id, org_id)  # 404 if not ours

    used_by = (
        supabase.table("assignments")
        .select("id", count="exact")
        .eq("route_id", route_id)
        .execute()
    )
    in_use = used_by.count or 0
    if in_use > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"This route is used by {in_use} assignment(s). "
                "Reassign or remove those assignments before deleting the route."
            ),
        )

    # A single delete on `routes` — route_stops cascades (route_stops.route_id is
    # ON DELETE CASCADE), so this is ATOMIC: either the route AND its stops are
    # both gone, or NEITHER is touched. (The old code deleted route_stops as a
    # separate statement first, so a later failure on the routes delete left
    # stops gone but the route stranded — that partial state can no longer
    # happen.)
    try:
        result = (
            supabase.table("routes")
            .delete()
            .eq("id", route_id)
            .eq("org_id", org_id)
            .execute()
        )
    except Exception as exc:
        # A remaining reference we don't already check above (or migration 037
        # not yet applied, so trips.route_id still RESTRICTs) — report clearly
        # instead of an unhandled 500 / "failed to fetch".
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This route couldn't be deleted because other records still "
                f"reference it: {exc}"
            ),
        )
    if not result.data:
        # Ownership was already verified above, so this means it was deleted
        # (or removed) between the check and here — treat as already-gone.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Route not found.")
    return {"deleted": route_id}
