"""ALERT INSIGHTS (alerts Task 5) — what turns an alert into a decision.

For one alert:
  context(ev)        what the trip was doing at that moment (last stop reached,
                     next stop and its planned time, how late it was running,
                     riders aboard — School: the supervisor's boarding marks;
                     University: riders registered on the route), the driver's
                     and bus driver's phone, the planned route and its stops
  driver_history(ev) this driver's alerts of the same kind (this week, 30 days)
                     and the place of this one in the week ("3rd this week")
  hotspot(ev)        the same kind of alert near the same place, any driver
                     (last 60 days): a place problem rather than a driver one
For the page:
  digest(org, ...)   a day or a week in a few numbers: by severity and kind,
                     open vs handled, the drivers and places that need a look,
                     events per 100 km, the change against the period before
  tuning(org)        "this kind of alert isn't useful" + false alarms → a
                     quieter rule for that kind, with how many of the last 30
                     days' alerts it would have kept quiet

Every query is pinned to the org. School and University share this code; the
only module-aware piece is WHO the riders are (rider_context), in two separate
branches that never read the other module's tables.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import event_engine
from alert_text import type_label
from capacity_logic import LOCAL_TZ, org_module
from database import supabase

EXCLUDED = ("false_alarm", "test")      # never counted against a driver
HOTSPOT_RADIUS_M = 300.0
HOTSPOT_DAYS = 60


def _rows(q) -> list:
    try:
        return q.execute().data or []
    except Exception:
        return []


def _dt(v) -> Optional[datetime]:
    return event_engine._dt(v)


def _hav(a_lat, a_lng, b_lat, b_lng) -> float:
    r = 6371000.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lng - a_lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def where(ev: dict) -> tuple:
    """The place that best stands for the alert: its worst moment, else its start."""
    if ev.get("peak_lat") is not None and ev.get("peak_lng") is not None:
        return float(ev["peak_lat"]), float(ev["peak_lng"])
    if ev.get("lat") is not None and ev.get("lng") is not None:
        return float(ev["lat"]), float(ev["lng"])
    return None, None


def ordinal(n: int) -> tuple[str, str]:
    en = {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")
    ar = {1: "الأول", 2: "الثاني", 3: "الثالث", 4: "الرابع", 5: "الخامس", 6: "السادس", 7: "السابع", 8: "الثامن",
          9: "التاسع", 10: "العاشر"}.get(n, f"رقم {n}")
    return en, ar


# ── one alert ───────────────────────────────────────────────────────────────
def driver_history(ev: dict) -> Optional[dict]:
    did = ev.get("driver_id")
    s = _dt(ev.get("started_at"))
    if not did or s is None:
        return None
    since = s - timedelta(days=30)
    rows = _rows(supabase.table(event_engine.TABLE).select("id, type, severity, started_at, resolution")
                 .eq("org_id", ev["org_id"]).eq("driver_id", did).gte("started_at", since.isoformat())
                 .lte("started_at", (s + timedelta(days=7)).isoformat()).limit(2000))
    rows = [r for r in rows if r.get("resolution") not in EXCLUDED]
    local = s.astimezone(LOCAL_TZ)
    week_start = datetime.combine(local.date() - timedelta(days=local.weekday() + 1 if local.weekday() != 6 else 0), time.min,
                                  tzinfo=LOCAL_TZ)  # weeks start on Sunday (Egypt)
    # a warning (yellow / red) is counted among warnings of its kind; brief
    # green readings would make "the 15th this week" say nothing useful
    serious = ev.get("severity") in ("yellow", "red")
    same = [r for r in rows if r["type"] == ev["type"] and (not serious or r.get("severity") in ("yellow", "red"))]
    in_week = [r for r in same if week_start <= _dt(r["started_at"]) < week_start + timedelta(days=7)]
    upto = [r for r in in_week if _dt(r["started_at"]) <= s]
    last30 = [r for r in rows if _dt(r["started_at"]) <= s]
    n = len(upto)
    o_en, o_ar = ordinal(max(1, n))
    return {
        "same_type_week": len(in_week), "same_type_30d": sum(1 for r in same if _dt(r["started_at"]) <= s),
        "this_in_week": n, "ordinal_en": o_en, "ordinal_ar": o_ar, "serious": serious,
        "red_30d": sum(1 for r in last30 if r.get("severity") == "red"),
        "yellow_30d": sum(1 for r in last30 if r.get("severity") == "yellow"),
        "week_start": week_start.date().isoformat(),
    }


def hotspot(ev: dict) -> Optional[dict]:
    lat, lng = where(ev)
    s = _dt(ev.get("started_at"))
    if lat is None or s is None or ev.get("type") in ("trip_started", "trip_ended", "trip_not_started"):
        return None
    dlat = HOTSPOT_RADIUS_M / 111000.0
    dlng = HOTSPOT_RADIUS_M / (111000.0 * max(0.2, math.cos(math.radians(lat))))
    rows = _rows(supabase.table(event_engine.TABLE)
                 .select("id, driver_id, trip_id, severity, started_at, lat, lng, peak_lat, peak_lng, resolution")
                 .eq("org_id", ev["org_id"]).eq("type", ev["type"])
                 .gte("started_at", (s - timedelta(days=HOTSPOT_DAYS)).isoformat())
                 .lte("started_at", (s + timedelta(days=1)).isoformat())
                 .gte("lat", lat - 3 * dlat).lte("lat", lat + 3 * dlat)
                 .gte("lng", lng - 3 * dlng).lte("lng", lng + 3 * dlng).limit(1000))
    near = []
    for r in rows:
        if r.get("resolution") in EXCLUDED:
            continue
        a, b = where(r)
        if a is not None and _hav(lat, lng, a, b) <= HOTSPOT_RADIUS_M:
            near.append(r)
    others = [r for r in near if r["id"] != ev["id"]]
    drivers = {r.get("driver_id") for r in near if r.get("driver_id")}
    days = {(_dt(r["started_at"]).astimezone(LOCAL_TZ).date()) for r in near}
    return {"count": len(near), "others": len(others), "drivers": len(drivers), "days": len(days),
            "radius_m": HOTSPOT_RADIUS_M, "window_days": HOTSPOT_DAYS,
            "is_hotspot": len(near) >= 3 and len(drivers) >= 2,
            "red": sum(1 for r in near if r.get("severity") == "red"),
            "first": min((r["started_at"] for r in near), default=None)}


def rider_context(org_id: str, trip: dict, at: datetime) -> Optional[dict]:
    """Who rides this trip. School: the supervisor's boarding marks up to `at`.
    University: riders registered on the route. Two separate branches."""
    module = org_module(org_id)
    if module == "school":
        rows = _rows(supabase.table("attendance").select("student_id, boarded, recorded_at").eq("org_id", org_id)
                     .eq("trip_id", trip["id"]))
        boarded = [r for r in rows if r.get("boarded") and (_dt(r.get("recorded_at")) or at) <= at]
        return {"module": "school", "boarded_by_then": len(boarded), "marked": len(rows),
                "on_route": len(_rows(supabase.table("passengers").select("id").eq("org_id", org_id)
                                      .eq("route_id", trip.get("route_id")))) if trip.get("route_id") else 0}
    if not trip.get("route_id"):
        return None
    return {"module": "university",
            "on_route": len(_rows(supabase.table("passengers").select("id").eq("org_id", org_id).eq("route_id", trip["route_id"])))}


def trip_context(ev: dict) -> Optional[dict]:
    """What the trip was doing at the alert's moment."""
    if not ev.get("trip_id"):
        return None
    org_id = ev["org_id"]
    rows = _rows(supabase.table("trips").select("id, org_id, trip_no, status, started_at, ended_at, route_id, driver_id, vehicle_id, "
                                                "assignment_id, schedule, end_reason")
                 .eq("id", ev["trip_id"]).eq("org_id", org_id).limit(1))
    if not rows:
        return None
    trip = rows[0]
    at = _dt(ev.get("peak_at")) or _dt(ev.get("started_at"))
    from routers import trip_records as trr
    ctx = trr._stop_context([trip])
    stops = trr._stop_rows(trip, ctx)
    last = nxt = None
    for r in stops:
        v = r.get("visit") or {}
        arr = _dt(v.get("arrival_time"))
        if arr and arr <= at:
            last = r
    started = False if last is None else True
    for r in stops:
        if r.get("removed"):
            continue
        v = r.get("visit") or {}
        arr = _dt(v.get("arrival_time"))
        if (last is None or (r.get("order") or 0) > (last.get("order") or 0)) and (arr is None or arr > at):
            nxt = r
            break

    def stop_out(r: Optional[dict]) -> Optional[dict]:
        if not r:
            return None
        v = r.get("visit") or {}
        arr = v.get("arrival_time")
        delta = None
        if arr and r.get("planned_at"):
            delta = round((_dt(arr) - _dt(r["planned_at"])).total_seconds())
        return {"stop_id": r["stop_id"], "order": r.get("order"), "name": r.get("name"), "planned_at": r.get("planned_at"),
                "arrival": arr, "delta_s": delta, "lat": r.get("lat"), "lng": r.get("lng")}
    late = None
    for e in _rows(supabase.table(event_engine.TABLE).select("id, peak_value, started_at, ended_at, metrics, severity")
                   .eq("trip_id", trip["id"]).eq("type", "running_late")):
        s0, s1 = _dt(e["started_at"]), _dt(e.get("ended_at")) or datetime.now(timezone.utc)
        if s0 and s0 - timedelta(minutes=2) <= at <= s1 + timedelta(minutes=2):
            late = {"minutes": e.get("peak_value"), "stop": (e.get("metrics") or {}).get("peak_stop_name"), "event_id": e["id"],
                    "severity": e.get("severity")}
    # the driver and (School) the bus driver, with their phones for "call"
    people = {}
    if trip.get("driver_id"):
        p = _rows(supabase.table("profiles").select("id, name, phone").eq("id", trip["driver_id"]).limit(1))
        if p:
            people["driver"] = p[0]
    if trip.get("assignment_id") and org_module(org_id) == "school":
        a = _rows(supabase.table("assignments").select("bus_driver_id").eq("id", trip["assignment_id"]).limit(1))
        bd = (a[0] if a else {}).get("bus_driver_id")
        if bd:
            b = _rows(supabase.table("bus_drivers").select("id, name, phone").eq("id", bd).limit(1))
            if b:
                people["bus_driver"] = b[0]
    route = None
    if trip.get("route_id"):
        r = _rows(supabase.table("routes").select("id, name, color, geometry, speed_limit_kmh").eq("id", trip["route_id"]).limit(1))
        route = r[0] if r else None
    return {
        "trip": {"id": trip["id"], "trip_no": trip.get("trip_no"), "code": f"TR-{trip['trip_no']}" if trip.get("trip_no") else None,
                 "status": trip.get("status"), "started_at": trip.get("started_at"), "ended_at": trip.get("ended_at")},
        "at": at.isoformat() if at else None,
        "last_stop": stop_out(last), "next_stop": stop_out(nxt), "before_first_stop": not started,
        "stops_total": sum(1 for r in stops if not r.get("removed")),
        "stops_served_by_then": sum(1 for r in stops if not r.get("removed") and _dt((r.get("visit") or {}).get("arrival_time"))
                                    and _dt(r["visit"]["arrival_time"]) <= at),
        "running_late": late,
        "riders": rider_context(org_id, trip, at),
        "people": people,
        "route": route,
        "stops": [{"stop_id": r["stop_id"], "order": r.get("order"), "name": r.get("name"), "lat": r.get("lat"), "lng": r.get("lng"),
                   "served": bool((r.get("visit") or {}).get("arrival_time")), "removed": r.get("removed")} for r in stops],
    }


def actions(event_id: str) -> list:
    return _rows(supabase.table("alert_event_actions").select("id, kind, note, actor_id, actor_name, meta, created_at")
                 .eq("event_id", event_id).order("created_at", desc=False).limit(200))


# ── the page ────────────────────────────────────────────────────────────────
def _period(kind: str, day: Optional[date]) -> tuple[datetime, datetime, date, date]:
    d = day or datetime.now(LOCAL_TZ).date()
    if kind == "week":
        d0 = d - timedelta(days=6)
    else:
        d0 = d
    a = datetime.combine(d0, time.min, tzinfo=LOCAL_TZ)
    b = datetime.combine(d + timedelta(days=1), time.min, tzinfo=LOCAL_TZ)
    return a, b, d0, d


def _events_between(org_id: str, a: datetime, b: datetime, cols: str) -> list:
    out, off = [], 0
    while off < 20000:
        ch = _rows(supabase.table(event_engine.TABLE).select(cols).eq("org_id", org_id)
                   .gte("started_at", a.isoformat()).lt("started_at", b.isoformat())
                   .order("started_at", desc=False).range(off, off + 999))
        out += ch
        if len(ch) < 1000:
            break
        off += 1000
    return out


def digest(org_id: str, kind: str = "day", day: Optional[date] = None) -> dict:
    a, b, d0, d1 = _period(kind, day)
    span = b - a
    cols = ("id, type, severity, status, started_at, ended_at, duration_s, driver_id, vehicle_id, trip_id, lat, lng, "
            "peak_lat, peak_lng, resolution, resolved_at, is_read, message_en, message_ar")
    evs = [e for e in _events_between(org_id, a, b, cols) if e.get("resolution") not in EXCLUDED]
    prev = [e for e in _events_between(org_id, a - span, a, "id, severity, type, resolution")
            if e.get("resolution") not in EXCLUDED]
    sev = Counter(e["severity"] for e in evs)
    psev = Counter(e["severity"] for e in prev)
    attention = [e for e in evs if e["severity"] in ("red", "yellow")]
    by_type = Counter(e["type"] for e in attention)
    open_ = [e for e in attention if not e.get("resolution")]
    handled = [e for e in attention if e.get("resolution") == "handled"]
    ttr = sorted(((_dt(e["resolved_at"]) - _dt(e["started_at"])).total_seconds() for e in handled
                  if e.get("resolved_at") and e.get("started_at")))
    # trips + distance in the period (the trip summary keeps the distance)
    trips = _rows(supabase.table("trips").select("id, driver_id, summary, is_test").eq("org_id", org_id)
                  .gte("started_at", a.isoformat()).lt("started_at", b.isoformat()).limit(5000))
    trips = [t for t in trips if not t.get("is_test")]
    km_by_driver = defaultdict(float)
    trips_by_driver = Counter()
    for t in trips:
        km = (t.get("summary") or {}).get("distance_km") if isinstance(t.get("summary"), dict) else None
        if km:
            km_by_driver[t.get("driver_id")] += float(km)
        trips_by_driver[t.get("driver_id")] += 1
    total_km = sum(km_by_driver.values())
    # drivers that need a look: red counts 3, yellow 1, per 100 km when the distance is known
    per = defaultdict(lambda: {"red": 0, "yellow": 0, "speeding": 0, "open": 0})
    for e in attention:
        p = per[e.get("driver_id")]
        p[e["severity"]] += 1
        if e["type"] == "speeding":
            p["speeding"] += 1
        if not e.get("resolution"):
            p["open"] += 1
    names = {}
    dids = [x for x in set(per) | set(trips_by_driver) if x]
    if dids:
        names = {r["id"]: r.get("name") for r in _rows(supabase.table("profiles").select("id, name").in_("id", dids))}
    drivers = []
    for did in dids:
        p = per.get(did, {"red": 0, "yellow": 0, "speeding": 0, "open": 0})
        km = km_by_driver.get(did) or 0.0
        weight = p["red"] * 3 + p["yellow"]
        drivers.append({"driver_id": did, "name": names.get(did), "trips": trips_by_driver.get(did, 0), "km": round(km, 1),
                        **p, "score": weight, "per_100km": round(weight / km * 100, 2) if km >= 5 else None})
    drivers.sort(key=lambda x: (-x["score"], -(x["per_100km"] or 0)))
    # places: red/yellow alerts within ~300 m of each other
    spots: list = []
    for e in attention:
        lat, lng = where(e)
        if lat is None:
            continue
        for s in spots:
            if _hav(lat, lng, s["lat"], s["lng"]) <= HOTSPOT_RADIUS_M:
                s["count"] += 1
                s["types"][e["type"]] += 1
                s["drivers"].add(e.get("driver_id"))
                s["red"] += e["severity"] == "red"
                s["ids"].append(e["id"])
                break
        else:
            spots.append({"lat": lat, "lng": lng, "count": 1, "types": Counter([e["type"]]), "drivers": {e.get("driver_id")},
                          "red": int(e["severity"] == "red"), "ids": [e["id"]]})
    places = [{"lat": s["lat"], "lng": s["lng"], "count": s["count"], "red": s["red"], "drivers": len(s["drivers"]),
               "type": s["types"].most_common(1)[0][0], "type_label": type_label(s["types"].most_common(1)[0][0]),
               "type_label_ar": type_label(s["types"].most_common(1)[0][0], "ar"), "event_id": s["ids"][0]}
              for s in spots if s["count"] >= 2]
    places.sort(key=lambda x: (-x["count"], -x["red"]))
    ongoing = _rows(supabase.table(event_engine.TABLE).select("id, severity").eq("org_id", org_id).eq("status", "ongoing")
                    .in_("severity", ["red", "yellow"]).limit(500))
    return {
        "kind": kind, "from": d0.isoformat(), "to": d1.isoformat(),
        "counts": {"red": sev.get("red", 0), "yellow": sev.get("yellow", 0), "green": sev.get("green", 0)},
        "previous": {"red": psev.get("red", 0), "yellow": psev.get("yellow", 0)},
        "by_type": [{"type": t, "label": type_label(t), "label_ar": type_label(t, "ar"), "count": n,
                     "red": sum(1 for e in attention if e["type"] == t and e["severity"] == "red")}
                    for t, n in by_type.most_common()],
        "open": len(open_), "open_red": sum(1 for e in open_ if e["severity"] == "red"), "handled": len(handled),
        "median_handle_s": ttr[len(ttr) // 2] if ttr else None,
        "ongoing": len(ongoing), "ongoing_red": sum(1 for e in ongoing if e.get("severity") == "red"),
        "trips": len(trips), "km": round(total_km, 1),
        "per_100km": round((sev.get("red", 0) * 3 + sev.get("yellow", 0)) / total_km * 100, 2) if total_km >= 5 else None,
        "drivers": [d for d in drivers if d["score"] > 0][:6],
        "places": places[:5],
    }


# ── getting quieter: "not useful" + false alarms → a gentler rule ──────────
STEP = {"speeding": {"value": 5, "minutes": 2}, "off_route": {"value": 500, "minutes": 3}, "long_stop": {"minutes": 5},
        "connection_lost": {"minutes": 5}, "gps_lost": {"minutes": 3}, "trip_not_started": {"minutes": 5},
        "wrong_way": {"value": 300, "minutes": 3}, "short_stop": {"value": 15}, "stop_missed": {"value": 15},
        "stop_arrival": {"value": 5}, "stop_departure": {"value": 1}, "running_late": {"value": 5}}


def _quieter(type_: str, level: str, rules: dict) -> Optional[dict]:
    """One step gentler for `level` of `type_` (red raised too when needed)."""
    cur = (rules.get(type_) or {})
    lv = dict(cur.get(level) or {})
    step = STEP.get(type_, {})
    bounds = event_engine.RULE_BOUNDS.get(type_, {})
    new = {}
    for k in ("value", "minutes"):
        v = lv.get(k)
        if v is None or k not in step or k not in bounds:
            continue
        nv = max(float(v) * 1.5, float(v) + step[k]) if k == "value" else float(v) + step[k]
        nv = min(bounds[k][1], round(nv))
        if nv != v:
            new[k] = nv
    if not new:
        return None
    patch = {level: new}
    if level == "yellow":
        red = dict(cur.get("red") or {})
        rp = {}
        for k, v in new.items():
            if red.get(k) is not None and red[k] < v:
                rp[k] = v
        if rp:
            patch["red"] = rp
    return patch


def _would_reach(e: dict, rule: dict, type_: Optional[str] = None, level: str = "red", extra: Optional[dict] = None) -> bool:
    m = e.get("metrics") or {}
    v = m.get("peak_sustained")
    if v is None:
        v = e.get("peak_value")
    mins = float(e.get("duration_s") or 0) / 60.0
    graded = type_ in event_engine.GRADED and event_engine.graded_enabled()
    if graded and level == "red" and m.get("at_yellow_s") is not None:
        mins = float(m["at_yellow_s"]) / 60.0  # red by time counts only the time at the yellow magnitude
    hit_v = rule.get("value") is not None and v is not None and float(v) >= float(rule["value"])
    hit_m = rule.get("minutes") is not None and mins >= float(rule["minutes"])
    hit_cap = False
    if graded and type_ == "speeding" and level == "red":
        cap = (extra or {}).get("cap_kmh")
        top = m.get("top_speed") if m.get("top_speed") is not None else e.get("peak_value")
        hit_cap = cap is not None and top is not None and float(top) >= float(cap)  # the bus cap stays red
    return hit_v or hit_m or hit_cap


def tuning(org_id: str, days: int = 30) -> list:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    acts = _rows(supabase.table("alert_event_actions").select("event_id, kind, meta, created_at").eq("org_id", org_id)
                 .in_("kind", ["not_useful", "false_alarm"]).gte("created_at", since.isoformat()).limit(5000))
    if not acts:
        return []
    by = defaultdict(lambda: {"not_useful": 0, "false_alarm": 0, "events": set()})
    for a in acts:
        m = a.get("meta") or {}
        t, lv = m.get("type"), m.get("severity")
        if not t or lv not in ("yellow", "red"):
            continue
        k = (t, lv)
        by[k][a["kind"]] += 1
        by[k]["events"].add(a["event_id"])
    rules = event_engine.org_rules(org_id)
    out = []
    for (t, lv), c in by.items():
        n = len(c["events"])
        if n < 3 or t not in event_engine.DEFAULT_RULES:
            continue
        patch = _quieter(t, lv, rules)
        if not patch:
            continue
        evs = _rows(supabase.table(event_engine.TABLE).select("id, severity, peak_value, duration_s, metrics")
                    .eq("org_id", org_id).eq("type", t).eq("severity", lv).gte("started_at", since.isoformat()).limit(2000))
        new_rule = {**(rules.get(t, {}).get(lv) or {}), **patch[lv]}
        quiet = sum(1 for e in evs if not _would_reach(e, new_rule, t, lv, (rules.get(t) or {}).get("extra")))
        out.append({"type": t, "label": type_label(t), "label_ar": type_label(t, "ar"), "severity": lv,
                    "marked": n, "not_useful": c["not_useful"], "false_alarm": c["false_alarm"],
                    "current": rules.get(t, {}).get(lv), "suggested": new_rule, "patch": {t: patch},
                    "last_days": days, "alerts_at_level": len(evs), "would_be_quieter": quiet})
    out.sort(key=lambda x: -x["marked"])
    return out
