from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from features import require_feature
from routers import (
    admin,
    alert_rules,
    alerts,
    app_updates,
    assignments,
    attendance,
    auth,
    branding,
    bus_drivers,
    capacity,
    centers,
    change_requests,
    dashboard,
    driver_groups,
    drivers,
    finance,
    history,
    live,
    logs,
    notifications,
    organizations,
    parent_reports,
    passenger,
    passengers,
    profile_requests,
    report_schedules,
    reports,
    routes,
    school,
    tracking,
    trip_debug,
    trips,
    users,
    vehicles,
)

app = FastAPI(title="routemind-fleet")

# 422s on the driver's tracking endpoints are recorded in the trip decision log
# (an APK/backend payload mismatch must never be silent again). Same response.
from fastapi.exceptions import RequestValidationError  # noqa: E402

import tracking_rejects  # noqa: E402

app.add_exception_handler(RequestValidationError, tracking_rejects.handler)

# CORS: permissive for now — the dashboard (web) and the driver/passenger mobile
# apps all call this API from different origins. Auth is via a Bearer token in the
# Authorization header (not cookies), so we don't need credentialed CORS; that's
# why allow_credentials is False, which lets us safely use the "*" wildcard
# (browsers reject "*" together with credentials). Tighten allow_origins to the
# real domains once they're known.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(branding.router)
app.include_router(organizations.router)
app.include_router(drivers.router)
# Driver-app releases (platform, super admin) + phone readiness (org-scoped, both modules).
app.include_router(app_updates.router)
# FEATURE-GATED routers: a disabled feature's endpoints 403 for that org (legacy
# orgs have everything on, so nothing existing breaks). Applied at include-time so
# each cleanly-mapped router is gated in ONE place. Mixed routers (school,
# passenger, passengers/parents) are gated per-endpoint inside the router.
app.include_router(driver_groups.router)
app.include_router(centers.router)
app.include_router(vehicles.router)
app.include_router(users.router)
app.include_router(routes.router)
app.include_router(assignments.router)
app.include_router(trips.router)
# Admin-only trip decision log + fix verdicts (org-scoped; shared by both modules).
app.include_router(trip_debug.router)
app.include_router(alert_rules.router)
app.include_router(alerts.router, dependencies=[Depends(require_feature("alerts"))])
from routers import events as _events  # noqa: E402  (event model, alerts Task 2)

app.include_router(_events.router, dependencies=[Depends(require_feature("alerts"))])
app.include_router(reports.router)
app.include_router(report_schedules.router)
app.include_router(tracking.router)
app.include_router(finance.router)
app.include_router(admin.router)
app.include_router(dashboard.router)
app.include_router(live.router)
app.include_router(history.router)
app.include_router(bus_drivers.router, dependencies=[Depends(require_feature("bus_drivers"))])
app.include_router(passengers.router, dependencies=[Depends(require_feature("passengers"))])
app.include_router(passenger.router)
app.include_router(attendance.router, dependencies=[Depends(require_feature("attendance"))])
app.include_router(capacity.router, dependencies=[Depends(require_feature("capacity"))])
app.include_router(change_requests.router, dependencies=[Depends(require_feature("change_requests"))])
app.include_router(school.router)
app.include_router(notifications.router, dependencies=[Depends(require_feature("notifications"))])
app.include_router(profile_requests.router, dependencies=[Depends(require_feature("profile_requests"))])
app.include_router(logs.router, dependencies=[Depends(require_feature("logs"))])
app.include_router(parent_reports.router, dependencies=[Depends(require_feature("reports"))])


@app.on_event("startup")
def _start_trip_lifecycle_sweeper() -> None:
    """Background sweeper for trip-lifecycle log points: CONNECTION LOST when no
    fix has arrived for > the org's grace, and the stale auto-close (TRIP ENDED
    with an inferred reason) when a trip has had no signal at all for > the org's
    limit. SHARED for both modules. Disable with LIFECYCLE_SWEEP=0."""
    import trip_lifecycle

    trip_lifecycle.start_sweeper()


@app.get("/")
def health_check():
    import os

    import trip_lifecycle

    return {
        "status": "ok",
        "service": "routemind-fleet",
        # Which commit is live (Railway injects it); None when run locally.
        "commit": (os.getenv("RAILWAY_GIT_COMMIT_SHA") or "")[:12] or None,
        # Proves the background lifecycle sweeper is alive in this process.
        "sweeper": trip_lifecycle.sweeper_status(),
    }

# Edit Logs (per-org event logging settings; shared by both modules).
from routers import log_settings as _log_settings  # noqa: E402

app.include_router(_log_settings.router)
from routers import today as _today  # noqa: E402

app.include_router(_today.router)
from routers import eta as _eta  # noqa: E402

app.include_router(_eta.router)
from routers import scoring as _scoring  # noqa: E402

app.include_router(_scoring.router)
# Sign-in details + admin password reset (drivers, supervisors, students, parents, staff).
from routers import accounts as _accounts  # noqa: E402

app.include_router(_accounts.router)
# Road speed limits (alerts Task 4; both modules): admin controls + driver profile.
from routers import speed_limits as _speed_limits  # noqa: E402

app.include_router(_speed_limits.router)


# Trips section (list, trip page, replay, logs, notes; both modules).
from routers import trip_records as _trip_records  # noqa: E402

app.include_router(_trip_records.router)


@app.on_event("startup")
def _start_trip_summaries() -> None:
    """Background measuring of finished trips (trip_summary.py): distance, top
    speed, moving time, gaps — so the Trips list never reads GPS points. Off with
    TRIP_SUMMARY=0 or LIFECYCLE_SWEEP=0."""
    import trip_summary

    trip_summary.start_maintenance()


@app.on_event("startup")
def _start_report_mailer() -> None:
    """Scheduled reports are SENT (report_mailer.py): due schedules every 5
    minutes, PDF + summary by email, retries, a record of every delivery. Off
    with REPORT_EMAILS=0 or LIFECYCLE_SWEEP=0; nothing is sent until
    EMAIL_API_KEY and EMAIL_FROM are set."""
    import report_mailer

    report_mailer.start_maintenance()


@app.on_event("startup")
def _start_speed_profiles() -> None:
    """Background upkeep of the road speed-limit profiles (missing / edited /
    due routes, 2 per 10 minutes; first pass 3 minutes after start). Never on
    the ping path. Off with ROAD_SPEED_LIMITS=0 or LIFECYCLE_SWEEP=0."""
    import speed_profile

    speed_profile.start_maintenance()


@app.on_event("startup")
def _start_route_guidance() -> None:
    """Background upkeep of the driver navigation data (route_guidance.py):
    missing / edited / due routes, 2 per 10 minutes; first pass 4 minutes after
    start. Off with ROUTE_GUIDANCE=0 or LIFECYCLE_SWEEP=0."""
    import route_guidance

    route_guidance.start_maintenance()


# Alert delivery (study item 4): push to browsers / installed dashboard / phones,
# email safety net, yellow summaries, quiet hours, caps, escalation, receipts.
from routers import devices as _devices  # noqa: E402
from routers import notify as _notify  # noqa: E402

app.include_router(_notify.router, dependencies=[Depends(require_feature("alerts"))])
app.include_router(_notify.public)
app.include_router(_devices.router)

# Riders app (parents in School, students in University): one ride object per
# rider, visibility + privacy enforced here, language, notifications. RIDER_APP.
from routers import rider as _rider  # noqa: E402

app.include_router(_rider.router)


@app.on_event("startup")
def _start_alert_delivery() -> None:
    """The delivery worker (alert_delivery.py): plans each newly notified red
    alert once, sends and retries, escalates, sends the summaries. Off with
    ALERT_DELIVERY=0 or LIFECYCLE_SWEEP=0; needs migration 065."""
    import alert_delivery

    alert_delivery.start()

# Demo organisations (demo_runner.py): virtual phones that drive real trips
# through the ordinary endpoints, for demos and live end-to-end proof. Refuses
# every organisation without is_demo. Off with DEMO_SIMULATOR=0.
from routers import demo as _demo  # noqa: E402

app.include_router(_demo.router)


@app.on_event("startup")
def _start_demo_runner() -> None:
    import demo_runner

    demo_runner.start()

# Transport module (employee-transport companies): its own API under /transport,
# refused for University and School. Off with TRANSPORT_MODULE=0.
from routers import transport as _transport  # noqa: E402

app.include_router(_transport.auth_router)
app.include_router(_transport.router)
from routers import transport_day as _transport_day  # noqa: E402

app.include_router(_transport_day.router)
from routers import transport_dispatch as _transport_dispatch  # noqa: E402

app.include_router(_transport_dispatch.router)
from routers import transport_learn as _transport_learn  # noqa: E402

app.include_router(_transport_learn.router)
from routers import transport_stations as _transport_stations  # noqa: E402

app.include_router(_transport_stations.router)
from routers import transport_itrack as _transport_itrack  # noqa: E402

app.include_router(_transport_itrack.router)


@app.on_event("startup")
def _start_transport() -> None:
    import os

    import transport_core

    # the live engine keeps running trips in memory: exactly one server may run it, so the
    # image check on GitHub and a local copy (same database) only answer requests
    live = os.getenv("RAILWAY_ENVIRONMENT_NAME") or os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_GIT_COMMIT_SHA") or os.getenv("TRANSPORT_WORKERS") == "1"
    if transport_core.enabled() and live:
        import transport_engine
        import transport_sim

        transport_engine.start_worker()
        transport_sim.start_worker()
    import transport_itrack

    transport_itrack.start_worker()  # the company's iTrack accounts: on the hosted server, or here with ITRACK_LOCAL=1
