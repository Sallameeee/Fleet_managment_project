"""Alerts panel — manager view of alerts raised by the detection engine.

Alerts are produced by the ping-processing logic in routers/trips.py
(short_stop, speeding, off_route). This router is read + mark-as-read only;
it does not create alerts.
"""

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from alert_text import alert_message_ar, strip_rule, type_label
from auth import require_permission
from capacity_logic import LOCAL_TZ
from database import supabase

router = APIRouter(prefix="/alerts", tags=["alerts"])


class AlertUpdate(BaseModel):
    is_read: bool


@router.get("")
def list_alerts(
    current_user: dict = Depends(require_permission("manage_trips")),
    type_filter: Optional[str] = Query(
        None, alias="type", description="Filter by alert type (any alert_type value)."
    ),
    is_read: Optional[bool] = Query(None, description="Filter by read/unread."),
    alert_date: Optional[date] = Query(
        None, alias="date", description="Filter by the LOCAL (Africa/Cairo) date of occurred_at (YYYY-MM-DD)."
    ),
):
    org_id = current_user["org_id"]

    query = supabase.table("alerts").select("*").eq("org_id", org_id)
    if type_filter:
        query = query.eq("type", type_filter)
    if is_read is not None:
        query = query.eq("is_read", is_read)
    if alert_date is not None:
        # The admin picks a LOCAL (Cairo) day; 00:00-02:00 local belongs to it.
        day_start = datetime.combine(alert_date, time.min, tzinfo=LOCAL_TZ)
        day_end = day_start + timedelta(days=1)
        query = query.gte("occurred_at", day_start.isoformat()).lt(
            "occurred_at", day_end.isoformat()
        )

    alerts = query.order("occurred_at", desc=True).execute().data  # newest first

    enriched = _enrich_alerts(alerts)
    return {"count": len(enriched), "alerts": enriched}


@router.post("/mark-all-read")
def mark_all_read(
    current_user: dict = Depends(require_permission("manage_trips")),
):
    """Mark every unread alert in the caller's org as read in one query.

    A single UPDATE (is_read=false → true, org-scoped) beats looping one PATCH
    per alert: one round-trip, atomic, and it can't partially fail across N rows.
    """
    org_id = current_user["org_id"]
    result = (
        supabase.table("alerts")
        .update({"is_read": True})
        .eq("org_id", org_id)
        .eq("is_read", False)
        .execute()
    )
    return {"updated": len(result.data or [])}


@router.patch("/{alert_id}")
def update_alert(
    alert_id: str,
    body: AlertUpdate,
    current_user: dict = Depends(require_permission("manage_trips")),
):
    org_id = current_user["org_id"]
    result = (
        supabase.table("alerts")
        .update({"is_read": body.is_read})
        .eq("id", alert_id)
        .eq("org_id", org_id)  # org-scope: can't touch another org's alert
        .execute()
    )
    if not result.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No alert with id '{alert_id}' exists in your organization.",
        )
    return result.data[0]


def _enrich_alerts(alerts: list) -> list:
    """Attach driver_name plus route/vehicle context (via the alert's trip)."""
    if not alerts:
        return []

    driver_ids = {a["driver_id"] for a in alerts if a.get("driver_id")}
    trip_ids = {a["trip_id"] for a in alerts if a.get("trip_id")}

    # driver names
    drivers = {}
    if driver_ids:
        rows = supabase.table("profiles").select("id, name").in_("id", list(driver_ids)).execute().data
        drivers = {r["id"]: r["name"] for r in rows}

    # trip -> route_id / vehicle_id, then names
    trips = {}
    if trip_ids:
        rows = (
            supabase.table("trips")
            .select("id, route_id, vehicle_id")
            .in_("id", list(trip_ids))
            .execute()
        ).data
        trips = {r["id"]: r for r in rows}

    route_ids = {t["route_id"] for t in trips.values() if t.get("route_id")}
    vehicle_ids = {t["vehicle_id"] for t in trips.values() if t.get("vehicle_id")}

    routes = {}
    if route_ids:
        rows = supabase.table("routes").select("id, name").in_("id", list(route_ids)).execute().data
        routes = {r["id"]: r["name"] for r in rows}
    vehicles = {}
    if vehicle_ids:
        rows = supabase.table("vehicles").select("id, bus_number").in_("id", list(vehicle_ids)).execute().data
        vehicles = {r["id"]: r["bus_number"] for r in rows}

    out = []
    for a in alerts:
        trip = trips.get(a.get("trip_id"), {})
        meta = a.get("meta") if isinstance(a.get("meta"), dict) else None
        detail_ar = ((meta or {}).get("message_ar")) or alert_message_ar(a.get("type"), a.get("detail"))
        out.append(
            {
                "id": a["id"],
                "type": a["type"],
                "type_label": type_label(a.get("type"), "en"),
                "type_label_ar": type_label(a.get("type"), "ar"),
                "detail": strip_rule(a.get("detail")),
                "lat": a.get("lat"),
                "lng": a.get("lng"),
                "occurred_at": a.get("occurred_at"),
                "is_read": a.get("is_read"),
                "driver_id": a.get("driver_id"),
                "driver_name": drivers.get(a.get("driver_id")),
                "trip_id": a.get("trip_id"),
                "route_name": routes.get(trip.get("route_id")),
                "vehicle_bus_number": vehicles.get(trip.get("vehicle_id")),
                # Trip-lifecycle log points store their bilingual messages + params
                # here (migration 046); absent for legacy rows / pre-migration.
                "meta": meta,
                "detail_ar": strip_rule(detail_ar),
            }
        )
    return out
