"""Trip history for the manager History section (org-scoped, view_tracking).

Uses the DRIVER-STARTED trips (backend trips), not movement auto-splitting.
Returns, for a selected driver/vehicle (or all) over a date range, each trip
with its route + vehicle and its ordered pings (the actual path).

Query plan (bounded — never a full pings scan):
  1. trips in the range (started_at within the local-day bounds), org-scoped,
     optionally filtered to one driver or one vehicle.
  2. ONE pings query filtered by `trip_id IN (those trips)`, ordered by trip
     then recorded_at — so ping volume is bounded by the SELECTED trips only.
  3. batched name/geometry lookups for the referenced drivers/routes/vehicles.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from auth import require_permission
from capacity_logic import org_module
import gps_filter
import trip_lifecycle as lifecycle
from database import supabase

router = APIRouter(prefix="/history", tags=["history"])

from capacity_logic import LOCAL_TZ  # single DST-aware Africa/Cairo zone


def _local_hour(iso) -> int:
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(LOCAL_TZ).hour
    except Exception:
        return 8


def _derive_school_log(trip: dict, visits: list) -> dict:
    """Trip-log times derived from the trip + stop visits (no manual entry):
      * morning  → pickup_time (first stop arrival) + school_arrival_time (last
        stop arrival, else trip end)
      * afternoon → home_arrival_time (last stop arrival, else trip end)
    Session is inferred from the trip's start hour (before noon local = morning)."""
    started, ended = trip.get("started_at"), trip.get("ended_at")
    session = "morning" if _local_hour(started) < 12 else "afternoon"
    # A SKIPPED stop was never actually reached, so it must not count as an
    # arrival when deriving pickup / school-arrival times.
    arrivals = sorted(v["arrival_time"] for v in visits if v.get("arrival_time") and v.get("status") != "skipped")
    first = arrivals[0] if arrivals else None
    last = arrivals[-1] if arrivals else None
    if session == "morning":
        return {"session": "morning", "pickup_time": first or started, "school_arrival_time": last or ended, "home_arrival_time": None}
    return {"session": "afternoon", "pickup_time": started, "school_arrival_time": None, "home_arrival_time": last or ended}


def _waypoint_ids(stop_ids: list) -> set:
    """Ids among `stop_ids` that are now pass-through points (migration 058)."""
    if not stop_ids:
        return set()
    try:
        return {r["id"] for r in supabase.table("route_waypoints").select("id").in_("id", list(stop_ids)).execute().data or []}
    except Exception:
        return set()


def _saved_stop_names(trip_ids: list) -> dict:
    """(trip_id, stop_id) -> the stop name stored with the visit (migration 058)."""
    if not trip_ids or not lifecycle.has_col("stop_visits", "stop_name"):
        return {}
    try:
        rows = supabase.table("stop_visits").select("trip_id, stop_id, stop_name").in_("trip_id", list(trip_ids)).execute().data or []
        return {(r["trip_id"], r["stop_id"]): r.get("stop_name") for r in rows if r.get("stop_name")}
    except Exception:
        return {}


@router.get("")
def get_history(
    current_user: dict = Depends(require_permission("view_tracking")),
    kind: str = Query("drivers", description="drivers|vehicles"),
    subject_id: Optional[str] = Query(None, description="A specific driver/vehicle id, or omit for all."),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
):
    org_id = current_user["org_id"]
    if kind not in ("drivers", "vehicles"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="kind must be drivers|vehicles.")

    # Default range = last 7 days (local) if not supplied.
    today = datetime.now(LOCAL_TZ).date()
    d_from = date_from or (today - timedelta(days=7))
    d_to = date_to or today
    if d_to < d_from:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="date_to is before date_from.")
    start_utc = datetime.combine(d_from, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    end_utc = datetime.combine(d_to + timedelta(days=1), time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)

    # --- 1. trips in range (+ optional subject filter) ---
    _trip_cols = "id, driver_id, vehicle_id, route_id, status, started_at, ended_at"
    if lifecycle.has_col("trips", "end_reason"):
        _trip_cols += ", end_reason"
    if lifecycle.has_col("trips", "is_test"):
        _trip_cols += ", is_test"
    q = (
        supabase.table("trips")
        .select(_trip_cols)
        .eq("org_id", org_id)
        .gte("started_at", start_utc.isoformat())
        .lt("started_at", end_utc.isoformat())
    )
    if subject_id:
        q = q.eq("driver_id", subject_id) if kind == "drivers" else q.eq("vehicle_id", subject_id)
    trips = q.order("started_at", desc=False).execute().data
    if not trips:
        return {"trips": []}

    trip_ids = [t["id"] for t in trips]
    driver_ids = list({t["driver_id"] for t in trips if t.get("driver_id")})
    vehicle_ids = list({t["vehicle_id"] for t in trips if t.get("vehicle_id")})
    route_ids = list({t["route_id"] for t in trips if t.get("route_id")})

    names = {}
    if driver_ids:
        names = {p["id"]: p["name"] for p in supabase.table("profiles").select("id, name").in_("id", driver_ids).execute().data}
    buses = {}
    if vehicle_ids:
        buses = {v["id"]: v["bus_number"] for v in supabase.table("vehicles").select("id, bus_number").in_("id", vehicle_ids).execute().data}
    routes = {}
    if route_ids:
        for r in supabase.table("routes").select("id, name, geometry, color").in_("id", route_ids).execute().data:
            routes[r["id"]] = r

    # --- 2. pings for exactly these trips (bounded by selected trips) ---
    # PostgREST caps a single response at ~1000 rows. A busy trip (5s pings ≈
    # 720/hour) or several trips together easily exceed that, which previously
    # truncated the drawn polyline mid-route. We PAGE through with .range() until
    # a short page signals the end, so EVERY ping is returned and drawn.
    pings_by_trip = defaultdict(list)
    PAGE = 1000
    offset = 0
    cols = "trip_id, lat, lng, recorded_at, is_outlier"  # honour ingest tags (041); falls back below
    while True:
        try:
            chunk = (
                supabase.table("location_pings")
                .select(cols)
                .in_("trip_id", trip_ids)
                .order("trip_id", desc=False)
                .order("recorded_at", desc=False)
                .range(offset, offset + PAGE - 1)
                .execute()
            ).data
        except Exception as exc:
            if "is_outlier" in str(exc) and "is_outlier" in cols:
                cols = "trip_id, lat, lng, recorded_at"  # migration 041 not applied
                continue
            raise
        for p in chunk:
            pings_by_trip[p["trip_id"]].append(
                {"lat": p["lat"], "lng": p["lng"], "recorded_at": p["recorded_at"], "is_outlier": p.get("is_outlier")}
            )
        if len(chunk) < PAGE:
            break
        offset += PAGE
    # Shared GPS plausibility rule at the read boundary (gps_filter): duplicates
    # and physically impossible fixes (the "triangle") never reach the map.
    for _tid in list(pings_by_trip.keys()):
        pings_by_trip[_tid] = [
            {"lat": p["lat"], "lng": p["lng"], "recorded_at": p["recorded_at"]}
            for p in gps_filter.clean_pings(pings_by_trip[_tid])
        ]

    # --- 2b. stop-visits for these trips (arrival + waiting time per stop) ---
    # Embedded here (not a separate /trips/{id}/stop-visits call) so it shares the
    # History view_tracking permission and one round-trip. Tolerant of the table
    # not existing yet (older DBs) and of trips with no visits (older trips).
    visits_by_trip = defaultdict(list)
    try:
        _sv_base = "trip_id, stop_id, stop_order, arrival_time, departure_time, planned_dwell_seconds, actual_dwell_seconds"
        try:
            sv_rows = (
                supabase.table("stop_visits").select(_sv_base + ", status")
                .in_("trip_id", trip_ids).order("trip_id", desc=False).order("stop_order", desc=False).execute()
            ).data
        except Exception:
            # migration 036 (status column) not applied yet — legacy shape.
            sv_rows = (
                supabase.table("stop_visits").select(_sv_base)
                .in_("trip_id", trip_ids).order("trip_id", desc=False).order("stop_order", desc=False).execute()
            ).data
        sv_stop_ids = list({v["stop_id"] for v in sv_rows if v.get("stop_id")})
        sv_names = {}
        if sv_stop_ids:
            sv_names = {
                r["id"]: r["name"]
                for r in supabase.table("route_stops").select("id, name").in_("id", sv_stop_ids).execute().data
            }
        # A point that is now a pass-through point (route_waypoints) is not a
        # stop: its old visit rows are kept in the database but not reported.
        # A removed stop keeps the name it had (stop_visits.stop_name).
        now_wp = _waypoint_ids(sv_stop_ids)
        saved_names = _saved_stop_names(trip_ids)
        for v in sv_rows:
            if v.get("stop_id") in now_wp:
                continue
            visits_by_trip[v["trip_id"]].append(
                {
                    "stop_id": v.get("stop_id"),
                    "stop_name": sv_names.get(v.get("stop_id")) or saved_names.get((v["trip_id"], v.get("stop_id"))),
                    "stop_order": v.get("stop_order"),
                    "arrival_time": v.get("arrival_time"),
                    "departure_time": v.get("departure_time"),
                    "planned_dwell_seconds": v.get("planned_dwell_seconds"),
                    "actual_dwell_seconds": v.get("actual_dwell_seconds"),
                    "status": v.get("status") or "visited",
                }
            )
    except Exception:
        pass  # no stop_visits table / query failed → history still returns trips+pings

    # --- 2c. trip-lifecycle log points (start / end / connection lost / restored)
    # → map markers + the "how it ended" line. Tolerant of migration 045/046 absent.
    events_by_trip = defaultdict(list)
    try:
        ev_rows = (
            supabase.table("alerts").select("id, trip_id, type, lat, lng, detail, occurred_at" + (", meta" if lifecycle.has_col("alerts", "meta") else ""))
            .in_("trip_id", trip_ids).in_("type", list(lifecycle.EVENT_TYPES)).order("occurred_at", desc=False).execute()
        ).data
        for e in ev_rows:
            meta = e.get("meta") if isinstance(e.get("meta"), dict) else {}
            events_by_trip[e["trip_id"]].append(
                {"id": e["id"], "type": e["type"], "lat": e.get("lat"), "lng": e.get("lng"), "occurred_at": e.get("occurred_at"),
                 "detail": e.get("detail"), "detail_ar": meta.get("message_ar"), "reason": meta.get("reason"),
                 "gap_min": meta.get("gap_min"), "buffered": meta.get("buffered"), "place": meta.get("place")}
            )
    except Exception:
        pass  # enum/columns not migrated yet → no lifecycle markers

    is_school = org_module(org_id) == "school"
    out = []
    for t in trips:
        r = routes.get(t.get("route_id")) or {}
        visits = visits_by_trip.get(t["id"], [])
        out.append(
            {
                "trip_id": t["id"],
                "driver_id": t.get("driver_id"),
                "driver_name": names.get(t.get("driver_id")),
                "vehicle_id": t.get("vehicle_id"),
                "vehicle_bus_number": buses.get(t.get("vehicle_id")),
                "route_id": t.get("route_id"),
                "route_name": r.get("name"),
                "route_geometry": r.get("geometry"),
                "route_color": r.get("color"),
                "status": t.get("status"),
                "started_at": t.get("started_at"),
                "ended_at": t.get("ended_at"),
                "pings": pings_by_trip.get(t["id"], []),
                "stop_visits": visits,
                "events": events_by_trip.get(t["id"], []),
                "end_reason": t.get("end_reason"),
                "is_test": bool(t.get("is_test")),
                # School trip log: pickup / school-arrival / home-arrival, derived.
                "school_log": _derive_school_log(t, visits) if is_school else None,
            }
        )
    # Group-friendly order: by driver name, then time.
    out.sort(key=lambda x: ((x["driver_name"] or "").lower(), x["started_at"] or ""))
    return {"trips": out}
