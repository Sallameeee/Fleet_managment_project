"""TRANSPORT MODULE — lines, their trips (runs) and the road between their stops.

A run's stops live in an ordinary `routes` row, so the driver app's navigation,
the stop logic, speed limits and the trip page work on it unchanged. When the
stops of a run change, a NEW route is written and the run points to it: trips
already driven keep the route they were driven on.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import date
from typing import Optional

import mapbox_eta
import transport_core as tc
import transport_rules as rules
from database import supabase

log = logging.getLogger("transport_lines")
DWELL_MIN = 1


def directions(points: list, *, steps: bool = False) -> Optional[dict]:
    """The road through the points [(lat, lng)]: {coords, km, legs: [{s, m}]}, or None
    without a Mapbox token / on any error (callers then fall back to estimates)."""
    if len(points) < 2 or not mapbox_eta.token():
        return None
    coords: list = []
    legs: list = []
    km = 0.0
    try:
        for i in range(0, len(points) - 1, 24):
            part = points[i:i + 25]
            if len(part) < 2:
                break
            if not mapbox_eta._count_call():
                return None
            xy = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in part)
            q = urllib.parse.urlencode({"access_token": mapbox_eta.token(), "geometries": "geojson", "overview": "full", "continue_straight": "true"})
            with urllib.request.urlopen(f"https://api.mapbox.com/directions/v5/mapbox/driving/{xy}?{q}", timeout=12) as r:
                data = json.loads(r.read().decode("utf-8"))
            rt = (data.get("routes") or [None])[0]
            if data.get("code") != "Ok" or not rt:
                return None
            c = [[round(x, 6), round(y, 6)] for x, y in rt["geometry"]["coordinates"]]
            coords += c if not coords else c[1:]
            legs += [{"s": float(g["duration"]), "m": float(g["distance"])} for g in rt["legs"]]
            km += rt["distance"] / 1000.0
    except Exception as exc:
        log.warning("directions failed: %s", str(exc)[:160])
        return None
    return {"coords": coords, "km": round(km, 2), "legs": legs}


def leg_minutes(stops: list, road: Optional[dict], depart: int) -> list:
    """Minutes after departure at which the bus reaches each stop (first = 0)."""
    out = [0.0]
    t = 0.0
    for i in range(1, len(stops)):
        if road and i - 1 < len(road["legs"]):
            h = ((depart + t) % 1440) / 60.0
            busy = 1.35 if 6.5 <= h <= 9.5 or 15 <= h <= 19 else 1.15       # Mapbox's free-flow time → a bus in Cairo at that hour
            t += road["legs"][i - 1]["s"] / 60.0 * busy
        else:
            t += rules.drive_min(stops[i - 1], stops[i], depart + t) or 5
        out.append(t)
        t += DWELL_MIN
    return out


def preview(stops: list, depart: int) -> dict:
    """What the line editor draws: the road, the length, the time at each stop."""
    road = directions([(s["lat"], s["lng"]) for s in stops])
    mins = leg_minutes(stops, road, depart)
    fixed = [s.get("at_min") if s.get("at_min") is not None else None for s in stops]
    return {"geometry": {"type": "LineString", "coordinates": road["coords"]} if road else None, "km": road["km"] if road else None,
            "minutes": [round(f if f is not None else m) for f, m in zip(fixed, mins)], "duration_min": max(5, round(mins[-1])), "road": bool(road)}


def _clock(depart: int, m: float) -> str:
    return tc.hm(depart + m) + ":00"


def write_route(org_id: str, name: str, stops: list, depart: int, *, geometry: Optional[dict] = None, km: Optional[float] = None,
                active: bool = True) -> dict:
    """A new route with its stops. stops: [{name, lat, lng, at_min (after departure), dwell_min?}]"""
    dur = int(max([5] + [round(s.get("at_min") or 0) for s in stops]))
    r = supabase.table("routes").insert({"org_id": org_id, "name": name[:160], "geometry": geometry, "total_km": km, "est_minutes": dur,
                                         "start_time": _clock(depart, 0), "is_active": active}).execute().data[0]
    if stops:
        rows = [{"route_id": r["id"], "name": tc.clean(s["name"])[:120] or f"محطة {i + 1}", "stop_order": i + 1, "lat": s["lat"], "lng": s["lng"],
                 "dwell_minutes": int(s.get("dwell_min") if s.get("dwell_min") is not None else (0 if i in (0, len(stops) - 1) else DWELL_MIN)),
                 "arrival_time": _clock(depart, s.get("at_min") or 0)} for i, s in enumerate(stops)]
        r["stops"] = supabase.table("route_stops").insert(rows).execute().data
    return r


def _clean_stops(stops: list) -> list:
    out = []
    for s in stops or []:
        try:
            lat, lng = float(s["lat"]), float(s["lng"])
        except (KeyError, TypeError, ValueError):
            raise tc.bad("كل محطة تحتاج إلى مكان على الخريطة.", "Every stop needs a place on the map.")
        if not (21.5 <= lat <= 32.0 and 24.5 <= lng <= 37.0):
            raise tc.bad(f"المحطة «{s.get('name')}» خارج مصر.", f"The stop “{s.get('name')}” is outside Egypt.")
        out.append({"name": tc.clean(s.get("name")), "lat": lat, "lng": lng, "at_min": s.get("at_min"), "dwell_min": s.get("dwell_min")})
    return out


def _same_stops(a: list, b: list) -> bool:
    return len(a) == len(b) and all(x["name"] == y["name"] and abs(x["lat"] - y["lat"]) < 1e-6 and abs(x["lng"] - y["lng"]) < 1e-6
                                    and (y.get("at_min") is None or round(x["at_min"]) == round(y["at_min"])) for x, y in zip(a, b))


def stops_of(route_id: Optional[str], start: Optional[str] = None) -> list:
    if not route_id:
        return []
    ss = tc.rows(supabase.table("route_stops").select("id, name, lat, lng, stop_order, arrival_time, dwell_minutes").eq("route_id", route_id).order("stop_order"))
    return _timed(ss, start)


def stops_many(route_ids: list) -> dict:
    """The stops of many routes at once: {route_id: stops}."""
    got: dict = {}
    ids = sorted({r for r in route_ids if r})
    for i in range(0, len(ids), 80):
        for s in tc.all_rows(lambda part=ids[i:i + 80]: supabase.table("route_stops").select("route_id, id, name, lat, lng, stop_order, arrival_time, dwell_minutes")
                             .in_("route_id", part).order("route_id").order("stop_order").order("id")):
            got.setdefault(s["route_id"], []).append(s)
    return {k: _timed(v) for k, v in got.items()}


def _timed(ss: list, start: Optional[str] = None) -> list:
    if not ss:
        return []
    t0 = tc.parse_time((start or ss[0]["arrival_time"] or "00:00")[:5]) or 0
    out = []
    for s in ss:
        a = tc.parse_time(s["arrival_time"][:5]) if s.get("arrival_time") else None
        out.append({"id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"], "at_min": ((a - t0) % 1440) if a is not None else 0,
                    "dwell_min": s.get("dwell_minutes")})
    return out


LINE_FIELDS = ("client_id", "name", "days", "min_seats", "expected", "price", "shift_id", "default_driver_id", "default_vehicle_id", "notes", "active")


def save_line(refs: tc.Refs, body: dict, who: dict, line_id: Optional[str] = None, *, see_price: bool = True) -> dict:
    """Create or edit a line with its runs. Only what is given changes."""
    org = refs.org_id
    old = refs.lines.get(line_id) if line_id else None
    tc.need(line_id is None or old is not None, 404, "Line not found.")
    f = {k: body[k] for k in LINE_FIELDS if k in body}
    if not see_price:
        f.pop("price", None)
    if "name" in f:
        f["name"] = tc.clean(f["name"])
    if not old and not f.get("name"):
        raise tc.bad("اكتب اسم الخط.", "Give the line a name.")
    for k, pool in (("client_id", refs.clients), ("default_driver_id", refs.drivers), ("default_vehicle_id", refs.vehicles)):
        tc.need(not f.get(k) or f[k] in pool, 400, f"Unknown {k}.")
    if "days" in f:
        f["days"] = sorted({int(x) for x in f["days"] if 0 <= int(x) <= 6})
    code = tc.clean(body.get("code") or "") or (old or {}).get("code") or next_code(refs)
    if any(x["code"].lower() == code.lower() and x["id"] != line_id and not x.get("archived_at") for x in refs.lines.values()):
        raise tc.bad(f"الكود {code} مستخدم لخط آخر.", f"Code {code} is already used by another line.", 409)
    f["code"] = code
    now = tc.now_utc().isoformat()
    if old and any(k in f and f[k] != old.get(k) for k in ("default_driver_id", "default_vehicle_id")):
        f["defaults_at"] = now
    if old:
        line = supabase.table("tr_lines").update({**f, "updated_at": now}).eq("id", line_id).eq("org_id", org).execute().data[0]
    else:
        line = supabase.table("tr_lines").insert({**f, "org_id": org, "created_by": who.get("id")}).execute().data[0]
    if "runs" in body:
        _save_runs(refs, line, body["runs"] or [])
    tc.forget(org)
    return line


def next_code(refs: tc.Refs) -> str:
    n = max([int(m.group(1)) for x in refs.lines.values() if (m := re.fullmatch(r"L-?(\d+)", x["code"], re.I))], default=0) + 1
    return f"L-{n:03d}"


def _save_runs(refs: tc.Refs, line: dict, runs: list) -> None:
    org = refs.org_id
    old = {r["id"]: r for r in refs.runs_of.get(line["id"], [])}
    keep = set()
    for r in runs:
        tc.need(r.get("direction") in ("in", "out"), 400, "Bad direction.")
        dep = r.get("depart_min")
        if not isinstance(dep, int) or not 0 <= dep < 1800:
            raise tc.bad("اكتب وقت الانطلاق.", "Give the departure time.")
        cur = old.get(r.get("id"))
        f = {"direction": r["direction"], "depart_min": dep, "active": r.get("active", True), "expected": r.get("expected"),
             "default_driver_id": r.get("default_driver_id") if r.get("default_driver_id") in refs.drivers else None,
             "default_vehicle_id": r.get("default_vehicle_id") if r.get("default_vehicle_id") in refs.vehicles else None}
        route_id = (cur or {}).get("route_id")
        if "stops" in r or not route_id:
            stops = _clean_stops(r.get("stops") or [])
            have = stops_of(route_id) if route_id else []
            moved = cur and cur["depart_min"] != dep
            if not route_id or not _same_stops(have, stops) or (moved and any(s.get("at_min") is None for s in stops)):
                road = directions([(s["lat"], s["lng"]) for s in stops]) if len(stops) > 1 else None
                mins = leg_minutes(stops, road, dep) if stops else []
                for s, m in zip(stops, mins):
                    s["at_min"] = round(s["at_min"]) if s.get("at_min") is not None else round(m)
                nr = write_route(org, f"{line['name']} ({'ذهاب' if r['direction'] == 'in' else 'عودة'})", stops, dep,
                                 geometry={"type": "LineString", "coordinates": road["coords"]} if road else None, km=road["km"] if road else None)
                if route_id:
                    supabase.table("routes").update({"is_active": False}).eq("id", route_id).eq("org_id", org).execute()
                route_id = nr["id"]
                _queue_road(route_id, bool(road))
                f["duration_min"] = int(r.get("duration_min") or max([s["at_min"] for s in stops] or [60]) or 60)
        if r.get("duration_min"):
            f["duration_min"] = max(5, min(480, int(r["duration_min"])))
        f["route_id"] = route_id
        if cur:
            supabase.table("tr_runs").update(f).eq("id", cur["id"]).eq("org_id", org).execute()
            keep.add(cur["id"])
            if cur.get("route_id") != route_id:
                supabase.table("tr_trips").update({"route_id": route_id, "duration_min": f.get("duration_min") or cur["duration_min"]}) \
                    .eq("org_id", org).eq("run_id", cur["id"]).gte("plan_date", tc.today().isoformat()).is_("trip_id", "null").execute()
        else:
            supabase.table("tr_runs").insert({**f, "org_id": org, "line_id": line["id"]}).execute()
    for i in old:
        if i not in keep:
            supabase.table("tr_runs").update({"active": False}).eq("id", i).eq("org_id", org).execute()


def _queue_road(route_id: str, has_line: bool) -> None:
    """Speed limits and turn-by-turn for the new road, in the background (shared builders)."""
    if not has_line:
        return
    try:
        import route_guidance
        import speed_profile
        speed_profile.schedule_build(route_id, "transport line")
        route_guidance.schedule_build(route_id, "transport line")
    except Exception as exc:
        log.info("road build not queued: %s", str(exc)[:120])


def line_detail(refs: tc.Refs, line_id: str) -> dict:
    line = refs.lines.get(line_id)
    tc.need(line is not None, 404, "Line not found.")
    runs = [r for r in refs.runs_of.get(line_id, []) if r["active"]]
    ids = [r["route_id"] for r in runs if r.get("route_id")]
    geo = {g["id"]: g for g in tc.rows(supabase.table("routes").select("id, geometry, total_km, start_time").in_("id", ids))} if ids else {}
    return {**line, "runs": [{**r, "stops": stops_of(r.get("route_id"), (geo.get(r.get("route_id")) or {}).get("start_time")),
                              "geometry": (geo.get(r.get("route_id")) or {}).get("geometry"), "km": (geo.get(r.get("route_id")) or {}).get("total_km")}
                             for r in sorted(runs, key=lambda r: r["depart_min"])]}


# ── a place written in a cell ───────────────────────────────────────────────
_NUM = r"(-?\d{1,2}\.\d{3,})"


def parse_place(v) -> Optional[tuple]:
    """'30.0711, 31.0219' or a Google Maps link that contains the point."""
    t = tc.en_digits(str(v or ""))
    for p in (r"!3d" + _NUM + r"!4d" + _NUM, r"@" + _NUM + r"," + _NUM, r"(?:q|query|ll|destination)=" + _NUM + r"(?:,|%2C)" + _NUM,
              r"^\s*" + _NUM + r"\s*[,،;\s]\s*" + _NUM):
        m = re.search(p, t)
        if m:
            a, b = float(m.group(1)), float(m.group(2))
            if 21.5 <= a <= 32 and 24.5 <= b <= 37:
                return a, b
            if 21.5 <= b <= 32 and 24.5 <= a <= 37:
                return b, a
    return None


def upcoming(org_id: str, *, driver_id: Optional[str] = None, vehicle_id: Optional[str] = None, d_from: Optional[date] = None) -> list:
    q = supabase.table("tr_trips").select("id, plan_date, line_id, run_id, direction, depart_min, status, pub, trip_id, driver_id, vehicle_id") \
        .eq("org_id", org_id).gte("plan_date", (d_from or tc.today()).isoformat()).eq("status", "planned")
    q = q.eq("driver_id", driver_id) if driver_id else q.eq("vehicle_id", vehicle_id)
    return tc.rows(q.order("plan_date").order("depart_min").limit(800))
