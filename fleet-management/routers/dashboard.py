"""Manager dashboard summary (org-scoped, any authenticated org user).

Aggregates the landing-page widgets in one call: driver counts, the top driver
this month by actual km, and a live alerts feed.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Query

from alert_text import alert_message_ar
from auth import get_current_user
from database import supabase
import live_status
from routers.reports import LOCAL_TZ  # Egypt UTC+2, for month boundaries

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

ONLINE_WINDOW = timedelta(minutes=2)


@router.get("/summary")
def dashboard_summary(
    current_user: dict = Depends(get_current_user),
    alerts_limit: int = Query(8, ge=1, le=50),
):
    org_id = current_user["org_id"]

    # --- Drivers + counts ----------------------------------------------------
    drivers = (
        supabase.table("profiles")
        .select("id, name")
        .eq("org_id", org_id)
        .eq("role", "driver")
        .execute()
    ).data
    total = len(drivers)
    driver_name = {d["id"]: d["name"] for d in drivers}

    # Active trips right now -> "working_now" drivers.
    active = (
        supabase.table("trips")
        .select("id, driver_id")
        .eq("org_id", org_id)
        .eq("status", "active")
        .execute()
    ).data
    working_ids = {t["driver_id"] for t in active}
    active_trip_ids = [t["id"] for t in active]

    # ONLINE = the shared live-state rule (live_status): app alive (heartbeat /
    # any signal) on an active trip — a phone whose GPS is not reporting is
    # still online ("online_no_gps"), never counted as offline. Bounded to the
    # active trips' ids.
    online_ids = live_status.online_driver_ids(supabase, active_trip_ids)
    online = len(online_ids)

    driver_counts = {
        "total": total,
        "online": online,
        "offline": max(total - online, 0),
        "working_now": len(working_ids),
    }

    # --- Top driver this month (actual km) -----------------------------------
    today = datetime.now(LOCAL_TZ).date()
    month_start = today.replace(day=1)
    start_utc = datetime.combine(month_start, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    end_utc = datetime.combine(today + timedelta(days=1), time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)

    mtrips = (
        supabase.table("trips")
        .select("id, org_id, driver_id, status, started_at, ended_at, summary, summary_at")
        .eq("org_id", org_id)
        .gte("started_at", start_utc.isoformat())
        .lt("started_at", end_utc.isoformat())
        .execute()
    ).data
    trips_by_driver: dict = defaultdict(int)
    for t in mtrips:
        trips_by_driver[t["driver_id"]] += 1

    # Distance from each trip's measured summary (trip_summary.py) — the same km
    # the Trips list, the trip page and Reports show; no GPS point is read here.
    import trip_summary
    km_by_driver: dict = defaultdict(float)
    refreshed = 0
    for t in mtrips:
        s = t.get("summary") if isinstance(t.get("summary"), dict) else None
        if trip_summary.stale(t) and refreshed < 6:
            s = trip_summary.ensure(t) or s
            refreshed += 1
        if s and s.get("distance_km") is not None:
            km_by_driver[t["driver_id"]] += float(s["distance_km"]) * 1000.0

    top_driver = None
    if km_by_driver:
        did, meters = max(km_by_driver.items(), key=lambda kv: kv[1])
        top_driver = {
            "driver_id": did,
            "name": driver_name.get(did),
            "actual_km": round(meters / 1000.0, 2),
            "trips": trips_by_driver.get(did, 0),
            "score": None,
        }
        # The driver evaluation's score of the week (driver_scoring.py), when rated.
        try:
            import driver_scoring as _ds
            ws = _ds.week_start(today)
            row = (supabase.table("driver_scores").select("score, status").eq("org_id", org_id).eq("period", "week")
                   .eq("period_start", ws.isoformat()).eq("subject_id", did).limit(1).execute().data)
            if row and row[0].get("status") == "rated" and row[0].get("score") is not None:
                top_driver["score"] = float(row[0]["score"])
        except Exception:
            pass

    # --- Live alerts feed ----------------------------------------------------
    # The same events as the Alerts page and the trip page (alert_events, the
    # Task 2 engine), so every screen counts the same things.
    import event_engine
    ev_rows = (
        supabase.table(event_engine.TABLE)
        .select("id, type, severity, message_en, message_ar, started_at, is_read, driver_id, trip_id")
        .eq("org_id", org_id)
        .order("started_at", desc=True)
        .limit(alerts_limit)
        .execute()
    ).data or []
    trip_nos = {}
    tids = list({a["trip_id"] for a in ev_rows if a.get("trip_id")})
    if tids:
        trip_nos = {t["id"]: t.get("trip_no") for t in
                    (supabase.table("trips").select("id, trip_no").in_("id", tids).execute().data or [])}
    alerts = [
        {
            "id": a["id"],
            "type": a["type"],
            "severity": a.get("severity"),
            "detail": a.get("message_en"),
            "detail_ar": a.get("message_ar") or alert_message_ar(a.get("type"), a.get("message_en")),
            "occurred_at": a.get("started_at"),
            "is_read": a.get("is_read"),
            "driver_name": driver_name.get(a.get("driver_id")),
            "trip_id": a.get("trip_id"),
            "trip_code": f"TR-{trip_nos[a['trip_id']]}" if trip_nos.get(a.get("trip_id")) else None,
        }
        for a in ev_rows
    ]

    return {"drivers": driver_counts, "top_driver": top_driver, "alerts": alerts}
