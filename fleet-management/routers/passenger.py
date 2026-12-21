"""Passenger-facing endpoints (role='passenger' only).

STRICT SCOPING (security): a passenger may ONLY see drivers currently running
their OWN route. Every query here is pinned to:
  * the passenger's org_id (from their token → profile), and
  * the passenger's route_id (from the passengers detail row).
There is no way to pass another org/route/driver id in — the passenger supplies
nothing; the server derives everything from the authenticated identity. So a
passenger can never read another route's drivers or any management data.
"""

from datetime import datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status

from auth import require_role
import trip_lifecycle as lifecycle
from capacity_logic import earliest_request_date, read_cutoff, require_school_org, require_university_org
import gps_filter
from database import supabase
import live_status
from features import require_feature
from live_logic import LOCAL_TZ, driver_live_positions, pick_current_assignment

router = APIRouter(prefix="/passenger", tags=["passenger"])

ONLINE_WINDOW = timedelta(minutes=2)


@router.get("/my-children")
def my_children(current_user: dict = Depends(require_role("passenger"))):
    """The students linked to the signed-in PARENT (school module). One parent
    account can own several children (siblings). Feeds the upcoming parent UI's
    child picker. Derived entirely from the authenticated parent — they pass
    nothing. (For a University passenger, this simply returns their own record.)"""
    import rider_family
    children = rider_family.visible_children(current_user)  # own children, then those shared with this account
    route_ids = list({r for c in children for r in (c.get("route_id"), c.get("return_route_id")) if r})
    routes = {}
    if route_ids:
        routes = {r["id"]: r["name"] for r in supabase.table("routes").select("id, name").in_("id", route_ids).execute().data}

    out = [
        {
            "id": c["id"],  # the child's stable student id — a future change request references this
            "name": c.get("name"),
            "grade": c.get("grade"),
            "class_name": c.get("class_name"),
            "route_id": c.get("route_id"),
            "route_name": routes.get(c.get("route_id")),
            "drop_off_stop": c.get("drop_off_stop"),  # the child's normal drop-off stop (name)
            "return_route_id": c.get("return_route_id"),  # School: the second trip of the day (migration 068)
            "return_route_name": routes.get(c.get("return_route_id")),
            "return_stop": c.get("return_stop"),
            "access": c.get("access") or "parent",      # 'guardian' = shared with this account by the parent
            "can_request": bool((c.get("permissions") or {}).get("requests")),
        }
        for c in children
    ]
    out.sort(key=lambda x: (x["access"] != "parent", (x["name"] or "").lower()))
    return {"count": len(out), "children": out}


@router.get("/change-options", dependencies=[Depends(require_feature("change_requests"))])
def change_options(current_user: dict = Depends(require_role("passenger"))):
    """Everything the parent's "request a bus change" form needs, in one call:
      * the org's routes, each with its ordered stops (for the searchable route
        dropdown + the stop dropdown filtered to that route),
      * the cutoff time, and
      * earliest_date — the first date still selectable under the SAME-DAY cutoff
        (today until the cutoff passes, else tomorrow). The picker uses this as its
        minimum so a date the server would reject is never offered.
    School orgs only."""
    org_id = current_user["org_id"]
    require_school_org(org_id)

    routes = (
        supabase.table("routes")
        .select("id, name, color, is_active")
        .eq("org_id", org_id)
        .execute()
        .data
    )
    routes = [r for r in routes if r.get("is_active", True)]
    route_ids = [r["id"] for r in routes]
    stops_by_route: dict = {}
    if route_ids:
        srows = (
            supabase.table("route_stops")
            .select("id, route_id, name, lat, lng, stop_order")
            .in_("route_id", route_ids)
            .order("stop_order", desc=False)
            .execute()
            .data
        )
        for s in srows:
            stops_by_route.setdefault(s["route_id"], []).append(
                {"id": s["id"], "name": s.get("name"), "lat": s.get("lat"), "lng": s.get("lng"), "stop_order": s.get("stop_order")}
            )

    out_routes = [
        {"id": r["id"], "name": r.get("name"), "color": r.get("color"), "stops": stops_by_route.get(r["id"], [])}
        for r in routes
    ]
    out_routes.sort(key=lambda x: (x["name"] or "").lower())

    cutoff = read_cutoff(org_id)
    return {
        "today": datetime.now(LOCAL_TZ).date().isoformat(),
        "cutoff_time": cutoff.strftime("%H:%M"),
        "earliest_date": earliest_request_date(org_id).isoformat(),
        "routes": out_routes,
    }


@router.get("/change-requests", dependencies=[Depends(require_feature("change_requests"))])
def my_change_requests(current_user: dict = Depends(require_role("passenger"))):
    """The signed-in PARENT's own change requests (all statuses), newest first —
    so the parent can see pending / approved / rejected. School orgs only."""
    org_id = current_user["org_id"]
    parent_id = current_user["id"]
    require_school_org(org_id)

    import rider_family
    q = (
        supabase.table("change_requests")
        .select("id, student_id, parent_id, current_route_id, requested_route_id, requested_stop, request_date, status, created_at, decided_at")
        .eq("org_id", org_id)
    )
    shared = [c["id"] for c in rider_family.visible_children(current_user) if c.get("access") == "guardian"]
    # A parent sees every request for their children; a guardian, the ones for the children shared with them.
    own = [c["id"] for c in rider_family.visible_children(current_user) if c.get("access") == "parent"]
    ids = own + shared
    q = q.in_("student_id", ids) if ids else q.eq("parent_id", parent_id)
    reqs = q.order("created_at", desc=True).execute().data
    student_ids = list({r["student_id"] for r in reqs if r.get("student_id")})
    route_ids = set()
    for r in reqs:
        for k in ("current_route_id", "requested_route_id"):
            if r.get(k):
                route_ids.add(r[k])
    students = {}
    if student_ids:
        students = {p["id"]: p.get("name") for p in supabase.table("passengers").select("id, name").in_("id", student_ids).execute().data}
    rnames = {}
    if route_ids:
        rnames = {x["id"]: x["name"] for x in supabase.table("routes").select("id, name").in_("id", list(route_ids)).execute().data}

    out = [
        {
            "id": r["id"],
            "status": r["status"],
            "request_date": r["request_date"],
            "student_id": r.get("student_id"),
            "student_name": students.get(r.get("student_id")),
            "current_route_name": rnames.get(r.get("current_route_id")),
            "requested_route_name": rnames.get(r.get("requested_route_id")),
            "requested_stop": r.get("requested_stop"),
            "created_at": r.get("created_at"),
            "decided_at": r.get("decided_at"),
            "mine": r.get("parent_id") == parent_id,
        }
        for r in reqs
    ]
    return {"count": len(out), "change_requests": out}


def _build_track(org_id: str, subject: dict, effective_route_id, effective_stop, changed_today: bool) -> dict:
    """Shared track PAYLOAD builder: route geometry + ordered stops, the effective
    stop resolved to coordinates (for distance/ETA), today's assignment (supervisor
    + bus driver + bus), and the live bus position/online. Module-AGNOSTIC — the
    caller decides whose row it is and which module gate to apply (school child vs
    university self), so this never mixes the two views."""
    result = {
        "child": subject,
        "changed_today": changed_today,
        "effective_stop": effective_stop,
        "drop_off_stop": None,
        "route": None,
        "bus": None,
        "supervisor": None,
        "bus_driver": None,
        "position": None,
        "online": False,
        "live_state": "offline",  # online | online_no_gps | offline (live_status)
    }
    if not effective_route_id:
        return result

    today = datetime.now(LOCAL_TZ).date().isoformat()
    r = supabase.table("routes").select("id, name, color, geometry").eq("id", effective_route_id).eq("org_id", org_id).limit(1).execute().data
    route = r[0] if r else {}
    stops = (
        supabase.table("route_stops")
        .select("id, name, lat, lng, stop_order")
        .eq("route_id", effective_route_id)
        .order("stop_order", desc=False)
        .execute()
        .data
    )
    result["route"] = {
        "id": route.get("id"),
        "name": route.get("name"),
        "color": route.get("color"),
        "geometry": route.get("geometry"),
        "stops": stops,
    }

    # Resolve the effective stop NAME to coordinates so the map can measure the
    # distance/ETA from the live bus to THAT stop.
    if effective_stop:
        target = next((s for s in stops if (s.get("name") or "").strip().lower() == effective_stop.strip().lower()), None)
        if target:
            result["drop_off_stop"] = {"id": target.get("id"), "name": target.get("name"), "lat": target.get("lat"),
                                       "lng": target.get("lng"), "stop_order": target.get("stop_order")}
        else:
            result["drop_off_stop"] = {"name": effective_stop, "lat": None, "lng": None, "stop_order": None}

    # Today's assignment → supervisor (app user), bus driver, bus.
    assigns = (
        supabase.table("assignments")
        .select("driver_id, vehicle_id, bus_driver_id, start_time, end_time")
        .eq("org_id", org_id)
        .eq("route_id", effective_route_id)
        .eq("trip_date", today)
        .execute()
        .data
    )
    a = pick_current_assignment(assigns, datetime.now(LOCAL_TZ).time()) if assigns else None
    supervisor_driver_id = None
    if a:
        supervisor_driver_id = a.get("driver_id")
        if supervisor_driver_id:
            sp = supabase.table("profiles").select("name, phone").eq("id", supervisor_driver_id).limit(1).execute().data
            if sp:
                result["supervisor"] = {"name": sp[0].get("name"), "phone": sp[0].get("phone")}
        if a.get("bus_driver_id"):
            bd = supabase.table("bus_drivers").select("name, phone").eq("id", a["bus_driver_id"]).eq("org_id", org_id).limit(1).execute().data
            if bd:
                result["bus_driver"] = {"name": bd[0].get("name"), "phone": bd[0].get("phone")}
        if a.get("vehicle_id"):
            v = supabase.table("vehicles").select("bus_number, plate_number").eq("id", a["vehicle_id"]).limit(1).execute().data
            if v:
                result["bus"] = {"bus_number": v[0].get("bus_number"), "plate_number": v[0].get("plate_number")}

    # Live position: the SAME feed the manager Full View uses.
    feed = driver_live_positions(org_id)
    entry = None
    if supervisor_driver_id:
        entry = next((d for d in feed if d["driver_id"] == supervisor_driver_id), None)
    if entry is None:
        entry = next((d for d in feed if d.get("route_id") == effective_route_id), None)
    if entry:
        result["position"] = entry.get("position")
        result["online"] = entry.get("online", False)
        result["live_state"] = entry.get("live_state", "offline")
    result["trip"] = _trip_events_today(org_id, effective_route_id, supervisor_driver_id)
    # ONE ETA everywhere: the server's prediction for THIS passenger's stop
    # (eta_runtime: live + Mapbox + learned history), not a phone-side guess.
    result["eta"] = None
    tr = result.get("trip")
    dst = result.get("drop_off_stop") or {}
    if tr and tr.get("status") == "active" and dst.get("id"):
        try:
            import eta_runtime
            result["eta"] = eta_runtime.for_stop({"id": tr["id"], "status": "active"}, dst["id"])
        except Exception:
            result["eta"] = None
    _apply_rider_privacy(org_id, result, stops, bool(tr and tr.get("status") == "active"))
    return result


def _apply_rider_privacy(org_id: str, result: dict, stops: list, trip_active: bool) -> None:
    """The riders-app privacy rules (rider_logic), enforced for EVERY client —
    also an old APK that still reads this endpoint. Off with RIDER_PRIVACY=0.

      * the bus is on the map only while its trip is running (never a parked
        bus's last place, never a depot or a driver's home);
      * names and phone numbers as the organisation's rider settings allow;
      * the plate number is not sent; School hides other families' stops."""
    try:
        import rider_logic as rl
        import rider_runtime as rt
        if not rt.privacy_on():
            return
        st, mod = rt.settings(org_id), rt.module(org_id)
        if not trip_active:
            result["position"], result["online"], result["live_state"] = None, False, "offline"
        sup, drv = result.get("supervisor"), result.get("bus_driver")
        if mod == rl.SCHOOL:
            if sup:
                result["supervisor"] = {"name": sup.get("name"), "phone": sup.get("phone") if st["show_supervisor_phone"] else None}
            if drv:
                result["bus_driver"] = ({"name": rl.first_name(drv.get("name")), "phone": drv.get("phone") if st["show_driver_phone"] else None}
                                        if st["show_driver_name"] else None)
        else:
            for key, person in (("supervisor", sup), ("bus_driver", drv)):
                if person:
                    result[key] = ({"name": rl.first_name(person.get("name")), "phone": person.get("phone") if st["show_driver_phone"] else None}
                                   if st["show_driver_name"] else None)
        if result.get("bus"):
            result["bus"] = {"bus_number": result["bus"].get("bus_number"), "plate_number": None}
        if result.get("route") and not st["show_other_stops"]:
            mine = (result.get("drop_off_stop") or {}).get("id")
            shown, _hidden = rl.stops_view(stops or [], mine, False)
            result["route"]["stops"] = [{"id": x["id"], "name": x["name"], "lat": x["lat"], "lng": x["lng"],
                                         "stop_order": x["stop_order"]} for x in shown]
    except Exception:
        return


def _trip_events_today(org_id: str, route_id, driver_id) -> Optional[dict]:
    """Today's trip on this route (the supervisor's if known, else the newest on
    the route) with its trip-lifecycle log points — so the parent / student app
    can show "trip started 7:00", "connection lost 6 min then restored", and
    how it ended. SHARED for both passenger flavours. Never raises."""
    try:
        start = datetime.combine(datetime.now(LOCAL_TZ).date(), time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
        cols = "id, status, started_at, ended_at" + (", end_reason" if lifecycle.has_col("trips", "end_reason") else "")
        q = supabase.table("trips").select(cols).eq("org_id", org_id).eq("route_id", route_id).gte("started_at", start.isoformat())
        if driver_id:
            q = q.eq("driver_id", driver_id)
        rows = q.order("started_at", desc=True).limit(1).execute().data
        if not rows:
            return None
        t = rows[0]
        # The same events as the Alerts page and the trip page (alert_events),
        # in the shape the parent / student app has always read. A connection
        # episode becomes "lost" + "restored"; parents get plain words, not the
        # technical cause the admin sees.
        import event_engine
        import event_text as etx
        from gps_filter import parse_dt
        evs = (supabase.table(event_engine.TABLE)
               .select("type, lat, lng, end_lat, end_lng, started_at, ended_at, duration_s, status, message_en, message_ar")
               .eq("trip_id", t["id"]).in_("type", ["trip_started", "trip_ended", "connection_lost"])
               .order("started_at", desc=False).execute().data) or []
        events = []
        for e in evs:
            if e["type"] != "connection_lost":
                events.append({"type": e["type"], "lat": e.get("lat"), "lng": e.get("lng"), "occurred_at": e.get("started_at"),
                               "detail": e.get("message_en"), "detail_ar": e.get("message_ar"),
                               "reason": t.get("end_reason") if e["type"] == "trip_ended" else None, "gap_min": None})
                continue
            a = parse_dt(e["started_at"])
            events.append({"type": "connection_lost", "lat": e.get("lat"), "lng": e.get("lng"), "occurred_at": e.get("started_at"),
                           "detail": f"Connection lost {etx.t_en(a)}", "detail_ar": f"انقطع الاتصال {etx.t_ar(a)}",
                           "reason": None, "gap_min": None})
            if e.get("status") == "ended" and e.get("ended_at"):
                b = parse_dt(e["ended_at"])
                secs = float(e.get("duration_s") or (b - a).total_seconds())
                events.append({"type": "connection_restored", "lat": e.get("end_lat"), "lng": e.get("end_lng"),
                               "occurred_at": e["ended_at"],
                               "detail": f"Connection restored {etx.t_en(b)} after {etx.span_en(secs)}",
                               "detail_ar": f"عاد الاتصال {etx.t_ar(b)} بعد انقطاع {etx.span_ar(secs)}",
                               "reason": None, "gap_min": max(1, round(secs / 60.0))})
        events.sort(key=lambda x: x.get("occurred_at") or "")
        return {"id": t["id"], "status": t.get("status"), "started_at": t.get("started_at"), "ended_at": t.get("ended_at"),
                "end_reason": t.get("end_reason"), "events": events}
    except Exception:
        return None


@router.get("/children/{student_id}/track")
def track_child(student_id: str, current_user: dict = Depends(require_role("passenger"))):
    """Everything needed to track ONE of the parent's children today: the child's
    EFFECTIVE route + stops, the live bus position (same source as the manager Full
    View), the supervisor (name + phone), and the bus driver (name + phone — the
    phone is meant to be visible to the parent). School orgs only; a parent can
    only see their OWN child (parent_id must match)."""
    parent_id = current_user["id"]
    org_id = current_user["org_id"]
    require_school_org(org_id)

    st = (
        supabase.table("passengers")
        .select("id, name, grade, class_name, route_id, drop_off_stop")
        .eq("id", student_id)
        .eq("org_id", org_id)
        .eq("parent_id", parent_id)  # OWN child only
        .limit(1)
        .execute()
        .data
    )
    if not st:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That child is not linked to your account.")
    child = st[0]

    # --- Today's EFFECTIVE route: an APPROVED change request for today overrides
    # the child's normal route; otherwise the normal route applies. ---
    today = datetime.now(LOCAL_TZ).date().isoformat()
    cr = (
        supabase.table("change_requests")
        .select("requested_route_id, requested_stop")
        .eq("org_id", org_id)
        .eq("student_id", student_id)
        .eq("request_date", today)
        .eq("status", "approved")
        .limit(1)
        .execute()
        .data
    )
    changed_today = bool(cr)
    effective_route_id = cr[0]["requested_route_id"] if changed_today else child.get("route_id")
    # The stop where the child gets off TODAY: the change request's requested_stop
    # when changed, otherwise the student's normal drop-off stop. Both are names.
    effective_stop = (cr[0].get("requested_stop") if changed_today else child.get("drop_off_stop")) or None

    subject = {"id": child["id"], "name": child.get("name"), "grade": child.get("grade"), "class_name": child.get("class_name")}
    return _build_track(org_id, subject, effective_route_id, effective_stop, changed_today)


@router.get("/me/track")
def track_me(current_user: dict = Depends(require_role("passenger"))):
    """UNIVERSITY STUDENT tracks THEIR OWN bus: their route + stops, their own stop,
    the live bus, and the supervisor/driver contact. UNIVERSITY orgs ONLY — schools
    use the parent endpoint /children/{id}/track; the two never overlap. Everything
    is derived from the caller's OWN passengers row (no child picker, no change
    requests)."""
    org_id = current_user["org_id"]
    require_university_org(org_id)  # hard module gate → school parents get a 403 here

    st = (
        supabase.table("passengers")
        .select("id, name, route_id, drop_off_stop")
        .eq("id", current_user["id"])  # the student IS their own passengers row
        .eq("org_id", org_id)
        .limit(1)
        .execute()
        .data
    )
    subject = {"id": current_user["id"], "name": (st[0].get("name") if st else current_user.get("name"))}
    if not st:
        return _build_track(org_id, subject, None, None, False)  # no student record yet
    s = st[0]
    out = _build_track(org_id, subject, s.get("route_id"), s.get("drop_off_stop"), False)
    # the office's delay notice for this route (Alerts page → "Tell the riders"); University only
    out["notice"] = _rider_notice(org_id, s.get("route_id"))
    return out


def _rider_notice(org_id: str, route_id) -> Optional[dict]:
    """The newest unexpired delay notice the admin sent to riders of THIS route
    from the Alerts page (University only: School parents get it as a regular
    notification instead). Pinned to the passenger's own org + route."""
    if not route_id:
        return None
    try:
        rows = (supabase.table("rider_notices").select("id, message_en, message_ar, created_at, expires_at")
                .eq("org_id", org_id).eq("route_id", route_id)
                .gt("expires_at", datetime.now(timezone.utc).isoformat())
                .order("created_at", desc=True).limit(1).execute().data)
    except Exception:
        return None  # table not there yet: no notice, never an error
    return rows[0] if rows else None


def _rider_safe_name(org_id: str, name):
    """Riders see the driver's first name only (rider settings; RIDER_PRIVACY)."""
    try:
        import rider_logic as rl
        import rider_runtime as rt
        if not rt.privacy_on():
            return name
        return rl.first_name(name) if rt.settings(org_id)["show_driver_name"] else None
    except Exception:
        return name


@router.get("/live")
def passenger_live(current_user: dict = Depends(require_role("passenger"))):
    """Live positions of the drivers currently assigned to (running an active
    trip on) THIS passenger's route — and nothing else."""
    org_id = current_user["org_id"]

    pax = (
        supabase.table("passengers").select("route_id").eq("id", current_user["id"]).limit(1).execute().data
    )
    route_id = pax[0]["route_id"] if pax else None
    if not route_id:
        return {"route_id": None, "count": 0, "drivers": [], "notice": None}

    # Active trips on the passenger's route ONLY (org + route pinned).
    active = (
        supabase.table("trips")
        .select("id, driver_id, vehicle_id, route_id")
        .eq("org_id", org_id)
        .eq("route_id", route_id)
        .eq("status", "active")
        .execute()
    ).data
    notice = _rider_notice(org_id, route_id)
    if not active:
        return {"route_id": route_id, "count": 0, "drivers": [], "notice": notice}

    driver_ids = list({t["driver_id"] for t in active})
    vehicle_ids = list({t["vehicle_id"] for t in active if t.get("vehicle_id")})
    names = {
        p["id"]: p["name"]
        for p in supabase.table("profiles").select("id, name").in_("id", driver_ids).execute().data
    }
    buses = {}
    if vehicle_ids:
        buses = {
            v["id"]: v["bus_number"]
            for v in supabase.table("vehicles").select("id, bus_number").in_("id", vehicle_ids).execute().data
        }

    cutoff = datetime.now(timezone.utc) - ONLINE_WINDOW
    # Shared live-state rule (live_status): online = app alive on the trip.
    online_ids = live_status.online_driver_ids(supabase, [t["id"] for t in active])
    out = []
    seen = set()
    for t in active:
        did = t["driver_id"]
        if did in seen:
            continue
        seen.add(did)
        # Newest ACCEPTED fix (shared GPS plausibility rule) — never a spike.
        _pos = gps_filter.latest_position(supabase, t["id"])
        lp = [_pos] if _pos else []
        position = None
        if lp:
            p = lp[0]
            position = {"lat": p["lat"], "lng": p["lng"], "recorded_at": p["recorded_at"]}
        online, gps_fresh, live_state = live_status.state_from(did in online_ids, position)
        out.append(
            {
                "driver_id": did,
                "name": _rider_safe_name(org_id, names.get(did)),
                "vehicle_bus_number": buses.get(t.get("vehicle_id")),
                "position": position,
                "online": online,
                "live_state": live_state,
                "gps_fresh": gps_fresh,
            }
        )
    return {"route_id": route_id, "count": len(out), "drivers": out, "notice": notice}
