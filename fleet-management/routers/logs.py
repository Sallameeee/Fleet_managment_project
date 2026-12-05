"""Logs / events feed (School module).

A human-readable view of the org's events — read from alert_events, the one
event table every screen uses (Alerts page, trip page, driver evaluation, parent
feed), so a count here always matches a count there. READ-ONLY; no detection.

  * GET /logs/today            — today's events across all drivers (live feed)
  * GET /logs/all              — all events (full logs), newest first
  * GET /logs/driver/{id}      — one driver's events (for the driver detail)

Manager-guarded (view_tracking) + school-only + org-scoped.
"""

from datetime import datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query

from alert_text import alert_message_ar, type_label
from auth import require_permission
from capacity_logic import LOCAL_TZ, require_school_org
from database import supabase


router = APIRouter(prefix="/logs", tags=["logs"])

# Human labels: ONE catalog for every alert type (alert_text.TYPE_LABELS).


def _fetch(org_id: str, *, driver_id: Optional[str] = None, day=None, limit: int = 200) -> list:
    """The org's events from alert_events — the SAME rows the Alerts page, the
    trip page and the driver evaluation read — in the LogEvent shape this feed
    has always returned (plus severity, trip id and trip number)."""
    import event_engine
    q = (supabase.table(event_engine.TABLE)
         .select("id, type, severity, message_en, message_ar, started_at, lat, lng, driver_id, vehicle_id, route_id, "
                 "trip_id, metrics")
         .eq("org_id", org_id))
    if driver_id:
        q = q.eq("driver_id", driver_id)
    if day is not None:
        start = datetime.combine(day, time.min, tzinfo=LOCAL_TZ)
        end = start + timedelta(days=1)
        q = q.gte("started_at", start.isoformat()).lt("started_at", end.isoformat())
    rows = q.order("started_at", desc=True).limit(limit).execute().data or []

    def names(table, ids, label):
        ids = [i for i in ids if i]
        if not ids:
            return {}
        try:
            return {r["id"]: r.get(label) for r in supabase.table(table).select(f"id, {label}").in_("id", ids).execute().data or []}
        except Exception:
            return {}

    drivers = names("profiles", list({r.get("driver_id") for r in rows}), "name")
    vehicles = names("vehicles", list({r.get("vehicle_id") for r in rows}), "bus_number")
    routes = names("routes", list({r.get("route_id") for r in rows}), "name")
    trips = {}
    tids = list({r.get("trip_id") for r in rows if r.get("trip_id")})
    if tids:
        trips = {t["id"]: t for t in (supabase.table("trips").select("id, trip_no, end_reason").in_("id", tids)
                                      .execute().data or [])}
    out = []
    for r in rows:
        t = r.get("type")
        trip = trips.get(r.get("trip_id")) or {}
        out.append({
            "id": r["id"], "type": t, "severity": r.get("severity"),
            "label": type_label(t, "en"), "label_ar": type_label(t, "ar"),
            "detail": r.get("message_en"),
            "detail_ar": r.get("message_ar") or alert_message_ar(t, r.get("message_en")) or r.get("message_en"),
            "end_reason": trip.get("end_reason") if t == "trip_ended" else None,
            "meta": r.get("metrics") if isinstance(r.get("metrics"), dict) else None,
            "lat": r.get("lat"), "lng": r.get("lng"), "occurred_at": r.get("started_at"),
            "driver_id": r.get("driver_id"), "driver_name": drivers.get(r.get("driver_id")),
            "route_name": routes.get(r.get("route_id")), "vehicle_bus_number": vehicles.get(r.get("vehicle_id")),
            "trip_id": r.get("trip_id"), "trip_no": trip.get("trip_no"),
            "trip_code": f"TR-{trip['trip_no']}" if trip.get("trip_no") else None,
        })
    return out


@router.get("/today")
def logs_today(current_user: dict = Depends(require_permission("view_tracking"))):
    """Today's events (local day) across all drivers, newest first — the live feed."""
    org_id = current_user["org_id"]
    require_school_org(org_id)
    events = _fetch(org_id, day=datetime.now(LOCAL_TZ).date(), limit=300)
    return {"count": len(events), "events": events}


@router.get("/all")
def logs_all(
    current_user: dict = Depends(require_permission("view_tracking")),
    limit: int = Query(500, ge=1, le=1000),
):
    """All events (full logs), newest first, with detail + timestamps."""
    org_id = current_user["org_id"]
    require_school_org(org_id)
    events = _fetch(org_id, limit=limit)
    return {"count": len(events), "events": events}


@router.get("/driver/{driver_id}")
def logs_driver(
    driver_id: str,
    current_user: dict = Depends(require_permission("view_tracking")),
    limit: int = Query(100, ge=1, le=500),
):
    """One driver's/supervisor's notable events (for the driver detail)."""
    org_id = current_user["org_id"]
    require_school_org(org_id)
    events = _fetch(org_id, driver_id=driver_id, limit=limit)
    return {"count": len(events), "events": events, "driver_id": driver_id}
