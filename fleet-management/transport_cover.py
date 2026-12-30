"""TRANSPORT MODULE — covering a line.

For a trip nobody will drive, every honest way out, ranked together:

  driver   someone who is free then: where they are now, when they can be at the
           first stop, with which bus.
  merge    a bus already on a nearby line takes these stops on its way (or two
           buses share them): the extra time and distance, the new time at every
           stop of both lines, whether either becomes late, whether the seats
           are enough.
  swap     when nobody makes it in time: a driver of a later line goes now, and
           someone who can still make THAT line takes it.

What is unknown is said to be unknown (no position, no passenger count), never
assumed. Nothing is applied here without the dispatcher's tap (`apply`), and a
merge can be taken back until the bus reaches the first added stop.
"""

from __future__ import annotations

import json
import logging
import math
import time
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

import mapbox_eta
import transport_core as tc
import transport_engine as eng
import transport_lines as lines
import transport_live as live
import transport_msgs as msgs
import transport_plan as tp
import transport_rules as rules
from database import supabase

log = logging.getLogger("transport_cover")

READY_MIN = 4                # from "go" to the wheels turning
SAME_PLACE_KM = 0.3
MAX_DETOUR_MIN = 25
BUSY, FREE = 1.35, 1.15      # Mapbox's free-flow minutes → a bus in Cairo at that hour


def busy(minute: float) -> float:
    h = (minute % 1440) / 60
    return BUSY if 6.5 <= h <= 9.5 or 15 <= h <= 19 else FREE


def matrix(sources: list, dest: dict) -> list:
    """Minutes with live traffic from each place to one place; None where unknown."""
    out: list = [None] * len(sources)
    if not sources or not mapbox_eta.token():
        return out
    for i in range(0, len(sources), 9):
        part = sources[i:i + 9]
        if not mapbox_eta._count_call():
            return out
        xy = ";".join(f"{p['lng']:.6f},{p['lat']:.6f}" for p in part + [dest])
        q = urllib.parse.urlencode({"access_token": mapbox_eta.token(), "destinations": str(len(part)), "sources": ";".join(map(str, range(len(part))))})
        try:
            with urllib.request.urlopen(f"https://api.mapbox.com/directions-matrix/v1/mapbox/driving-traffic/{xy}?{q}", timeout=8) as r:
                data = json.loads(r.read().decode())
            for j, row in enumerate(data.get("durations") or []):
                if row and row[0] is not None:
                    out[i + j] = row[0] / 60.0 * 1.12           # a bus is a little slower than the cars around it
        except Exception as exc:
            log.info("matrix: %s", str(exc)[:120])
    return out


# ── where someone is ────────────────────────────────────────────────────────
def whereabouts(refs: tc.Refs, did: str, vid: Optional[str], rows: list, now: datetime, day: date, upto: float) -> dict:
    """The best known place of a driver with their bus: {lat, lng, src, at, free_at?}. src 'none' = nobody knows."""
    mine = [r for r in rows if r.get("driver_id") == did and r["status"] == "planned" and rules.end_min(r) <= upto + 30]
    last = max(mine, key=rules.end_min) if mine else None
    lv = eng.by_row(last["id"]) if last else None
    if lv is not None:
        v = lv.view(now)
        end = (refs.place(last.get("route_id")) or {}).get("last")
        if end and v.get("end_eta"):
            return {"lat": end["lat"], "lng": end["lng"], "src": "trip", "free_at": v["end_eta"], "row_id": last["id"], "at": v["at"]}
    p = eng.position(vid, 30)
    if p:
        return {"lat": p["lat"], "lng": p["lng"], "src": "bus", "at": p["at"].isoformat()}
    q = eng.driver_position(did, 45)
    if q:
        return {"lat": q[0], "lng": q[1], "src": "phone", "at": q[2].isoformat()}
    if last is not None and not last.get("ended_at") and rules.end_min(last) > tc.minute_of(day, now):
        end = (refs.place(last.get("route_id")) or {}).get("last")
        if end:
            return {"lat": end["lat"], "lng": end["lng"], "src": "plan", "free_at": tc.at(day, rules.end_min(last)).isoformat(), "row_id": last["id"]}
    d = refs.drivers.get(did) or {}
    if d.get("home_lat") is not None:
        return {"lat": d["home_lat"], "lng": d["home_lng"], "src": "home"}
    return {"src": "none"}


def _own_bus(refs: tc.Refs, did: str, row: dict, rows: list, day: date, want: int) -> tuple:
    """(bus, how) a stand-in would bring: their own when it is free and fits, else the line's, else the smallest spare."""
    turn = float(tc.settings(refs.org_id)["turnaround_min"])
    by: dict = {}
    for r in rows:
        if r["status"] == "planned" and r["id"] != row["id"] and r.get("vehicle_id"):
            by.setdefault(r["vehicle_id"], []).append(r)

    def ok(vid):
        v = refs.vehicles.get(vid)
        return v and not refs.vehicle_off(vid, day) and (v.get("seats") or 0) >= want and rules._fit(by.get(vid, []), [row], refs.ends, turn)[0] != "busy"
    own = (refs.drivers.get(did) or {}).get("usual_vehicle_id")
    today_bus = next((r["vehicle_id"] for r in sorted(rows, key=lambda r: abs(r["depart_min"] - row["depart_min"])) if r.get("driver_id") == did and r.get("vehicle_id") and r["status"] == "planned" and r["id"] != row["id"]), None)
    for vid in (today_bus, own):
        if vid and ok(vid):
            return vid, "own"
    if row.get("vehicle_id") and ok(row["vehicle_id"]):
        return row["vehicle_id"], "line"
    frees = [v for v in refs.vehicles.values() if v["id"] not in by and ok(v["id"])]
    if frees:
        return min(frees, key=lambda v: (v.get("seats") or 0, str(v["no"])))["id"], "spare"
    return None, "none"


def _drivers(refs: tc.Refs, d: tp.Day, row: dict, now: datetime, limit: int = 8) -> list:
    """Free drivers with a real arrival time where a position is known."""
    rows = list(d.rows.values())
    first = (refs.place(row.get("route_id")) or {}).get("first")
    want = max([x for x in (row.get("expected"), row.get("min_seats")) if x is not None], default=0)
    dep = tc.at(d.day, row["depart_min"])
    cands = [c for c in rules.suggest([row], rows, limit=40, **tp.kw(refs, d)) if c["driver_id"] != row.get("driver_id")]
    gone = live.called_off(rows)
    cands = [c for c in cands if (row.get("cover") or {}).get("from_driver_id") != c["driver_id"] and c["driver_id"] not in gone]
    out = []
    for c in cands:
        vid, how = _own_bus(refs, c["driver_id"], row, rows, d.day, want)
        v = refs.vehicles.get(vid) or {}
        cap = rules.LICENCE_SEATS.get((refs.drivers[c["driver_id"]].get("licence_type") or ""))
        if cap and (v.get("seats") or 0) > cap:
            continue
        w = whereabouts(refs, c["driver_id"], vid if how == "own" else None, rows, now, d.day, row["depart_min"])
        o = {"kind": "driver", "driver_id": c["driver_id"], "vehicle_id": vid, "bus": how, "from": w, "fit": c["fit"], "seats": v.get("seats"),
             "why": [x for x in c["why"] if x["code"] not in ("own_bus", "spare_bus", "no_bus_free", "near_home")]}
        if w["src"] != "none" and first:
            o["rough"] = rules.drive_min(w, first, tc.minute_of(d.day, now)) or 0
        out.append(o)
    out.sort(key=lambda o: (o.get("rough") is None, o.get("rough") or 0))
    known = [o for o in out if o.get("rough") is not None][:9]
    got = matrix([{"lat": o["from"]["lat"], "lng": o["from"]["lng"]} for o in known], first) if known and first else []
    for o, m in zip(known, got):
        o["live"] = m is not None
        o["rough"] = m if m is not None else o["rough"]
    for o in out:
        go = o.pop("rough", None)
        bus_leg = 0.0
        if go is not None and o["bus"] in ("line", "spare"):     # they must reach the bus first
            b = eng.position(o["vehicle_id"], 24 * 60)
            if b and first:
                bus_leg = (rules.drive_min(o["from"], b, tc.minute_of(d.day, now)) or 0) + (rules.drive_min(b, first, tc.minute_of(d.day, now)) or 0)
                go, o["live"] = max(go, bus_leg), False
            else:
                go = None                                        # nobody knows where that bus is
                o["bus_place_unknown"] = True
        if go is None or o["from"]["src"] == "home" and (dep - now).total_seconds() < 0:
            o.update(eta_min=None, late_min=None, ready_at=None)
        else:
            t0 = max(now, eng._dt(o["from"].get("free_at")) or now) + timedelta(minutes=READY_MIN)
            ready = t0 + timedelta(minutes=go)
            o.update(eta_min=round((ready - now).total_seconds() / 60), ready_at=ready.isoformat(), late_min=max(0, round((ready - dep).total_seconds() / 60)),
                     km=round((rules.km_between(o["from"], first) or 0) * 1.35, 1))
        o["cost"] = _driver_cost(refs, d, row, o)
    out.sort(key=lambda o: o["cost"])
    return out[:limit]


def _driver_cost(refs: tc.Refs, d: tp.Day, row: dict, o: dict) -> float:
    codes = {x["code"]: x for x in o["why"]}
    c = 0.0
    if o["late_min"] is None:
        c += 14 + (8 if (row["depart_min"] - tc.minute_of(d.day)) < 45 else 0)
    else:
        c += 3.0 * o["late_min"] + 0.18 * o["eta_min"]
    c += {"own": 0, "line": 5, "spare": 8, "none": 40}[o["bus"]]
    c += 30 if "avoid" in codes else 0
    c -= 10 if "preferred" in codes else 0
    c -= 4 if "knows_line" in codes else 0
    c += 12 if o["fit"] == "tight" else 0
    c += 8 if "free_then" in codes else 0                    # he works again later: a driver in reserve comes first
    c += 15 if "licence_expired" in codes else 0
    c += 8 if "short_rest" in codes else 0
    c += 22 if "long_day" in codes else 0
    rt = tp.insights(refs.org_id, d.day)["rating"].get(o["driver_id"])
    c -= (rt - 80) * 0.12 if rt is not None else 0
    return round(c, 1)


def _near(a: dict, b: dict) -> bool:
    km = rules.km_between(a, b)
    return km is not None and km < SAME_PLACE_KM


# ── a nearby line takes the stops ───────────────────────────────────────────
def _stops(refs: tc.Refs, route_id: str) -> list:
    return [s for s in lines.stops_of(route_id) if s.get("lat") is not None]


def _seq(refs: tc.Refs, d: tp.Day, h: dict, now: datetime) -> Optional[dict]:
    """The helper's remaining stops with their expected times, and where it starts from."""
    ss = _stops(refs, h["route_id"])
    if len(ss) < 2:
        return None
    lv = eng.by_row(h["id"])
    out = [{"name": s["name"], "lat": s["lat"], "lng": s["lng"], "of": "own", "plan": h["depart_min"] + s["at_min"], "id": s.get("id")} for s in ss]
    if lv is None:
        if h.get("trip_id") or h.get("ended_at") or h.get("outcome"):
            return None
        return {"stops": out, "k": 0, "here": None, "delay": 0.0}
    v = lv.view(now)
    k = v["done_n"] or 0
    if k >= len(out) or v["lat"] is None or v["lost"]:
        return None
    return {"stops": out, "k": k, "here": {"lat": v["lat"], "lng": v["lng"]}, "delay": max(0.0, (v["delay_s"] or 0) / 60)}


def _place_in(seq: list, start: Optional[dict], adds: list, direction: str, minute: float) -> Optional[list]:
    """Put the added stops where they cost least. seq = the helper's remaining stops; the added
    line's own order of ends is kept: people are picked up before their site, dropped after it."""
    cur = list(seq)
    pick, site = (adds[:-1], adds[-1]) if direction == "in" else (adds[1:], adds[0])

    def leg(a, b):
        return rules.drive_min(a, b, minute) or 0.0

    def same(x):
        return next((i for i, s in enumerate(cur) if s["of"] == "own" and not s.get("both") and _near(s, x)), None)

    def best(x, lo, hi):
        top = None
        for i in range(lo, hi + 1):
            a = cur[i - 1] if i > 0 else start
            b = cur[i] if i < len(cur) else None
            c = (leg(a, x) if a else 0) + (leg(x, b) if b else 0) - (leg(a, b) if a and b else 0)
            if i == 0 and start is None:
                c += 6                                       # the driver would have to begin somewhere else
            if top is None or c < top[0]:
                top = (c, i)
        return top[1]
    if direction == "in":
        at = same(site)
        if at is None:
            i = best(site, max(1, len(cur) - 1), len(cur))
            cur.insert(i, site)
            at = i
        else:
            cur[at] = {**cur[at], "both": True, "plan_u": site["plan"]}
        for x in pick:
            j = same(x)
            if j is not None and j < at:
                cur[j] = {**cur[j], "both": True, "plan_u": x["plan"]}
                continue
            i = best(x, 0, at)
            cur.insert(i, x)
            at += 1
    else:
        at = same(site)
        if at is None:
            i = best(site, 0, min(1, len(cur)))
            cur.insert(i, site)
            at = i
        else:
            cur[at] = {**cur[at], "both": True, "plan_u": site["plan"]}
        for x in pick:
            j = same(x)
            if j is not None and j > at:
                cur[j] = {**cur[j], "both": True, "plan_u": x["plan"]}
                continue
            cur.insert(best(x, at + 1, len(cur)), x)
    return cur


def _times(new: list, old: list, start: Optional[dict], begin: float, before: list, road: Optional[dict], old_road: Optional[dict], passes=None) -> list:
    """Minutes (of the plan day) at every stop of the new order. The line's own timetable is the measure: between two
    of its stops the map only says how much longer the way becomes, so a stop that lies on the road costs its standing time."""
    lead = [start] if start is not None else []

    def legs(path, rd):
        if rd and len(rd.get("legs") or []) >= len(path) - 1:
            return [x["s"] / 60 for x in rd["legs"]]
        return [rules.drive_min(a, b, begin) or 3 for a, b in zip(path, path[1:])]
    ln, lo = legs(lead + new, road), legs(lead + old, old_road)
    own_at = {id_of(s): i for i, s in enumerate(old)}
    off = len(lead)
    t, last_own, f = begin, -1 if lead else None, busy(begin)
    out = [begin] if not lead else []
    if not lead and new[0]["of"] == "own":
        last_own = 0
    i = 0 if lead else 1
    while i < len(new):
        j = i
        while j < len(new) and new[j]["of"] != "own":
            j += 1
        hop = [ln[x - 1 + off] for x in range(i, min(j + 1, len(new)))]          # the legs up to the next own stop
        nxt = own_at[id_of(new[j])] if j < len(new) else None
        if nxt is not None and last_own is not None:
            plan = before[nxt] - (before[last_own] if last_own >= 0 else begin)
            on_way = j > i and passes and passes([lead[0] if last_own < 0 else old[last_own], *new[i:j], new[j]])
            base = sum(hop) if on_way else sum(lo[last_own + off:nxt + off])
            f = max(0.75, min(2.2, plan / base)) if base > 1 and plan > 0 else busy(t)
            if j == i:
                hop, f = [max(0.0, plan)], 1.0
        for n, leg in enumerate(hop):
            s = new[i + n]
            t += leg * f + (1.0 if i + n > 0 and new[i + n - 1]["of"] == "added" else 0)
            due = s.get("plan") if s["of"] == "added" else s.get("plan_u")
            if due is not None and t < due - 3 and i + n < len(new) - 1:
                t = due - 3                                  # people are not there earlier than that
            out.append(t)
        if nxt is not None:
            last_own = nxt
        i = j + 1
    return out


def _along(coords: list, ps: list, near_m: float = 170) -> bool:
    """Do these points lie on this road, one after the other in its direction?"""
    kx, ky = 111_320.0 * math.cos(math.radians(ps[0]["lat"])), 111_320.0
    seg, i = [(a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky) for a, b in zip(coords, coords[1:])], 0
    for p in ps:
        x, y, best = p["lng"] * kx, p["lat"] * ky, None
        for k in range(i, len(seg)):
            ax, ay, bx, by = seg[k]
            dx, dy = bx - ax, by - ay
            u = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ((dx * dx + dy * dy) or 1)))
            off = math.hypot(x - ax - u * dx, y - ay - u * dy)
            if off <= near_m and (best is None or off < best[0]):
                best = (off, k)
            elif best and off > near_m * 2:
                break
        if best is None:
            return False
        i = best[1]
    return True


def id_of(s: dict) -> tuple:
    return s.get("id") or s["name"], round(s["lat"], 5), round(s["lng"], 5)


def _merge(refs: tc.Refs, d: tp.Day, u: dict, h: dict, adds: list, now: datetime, *, road: bool = True) -> Optional[dict]:
    q = _seq(refs, d, h, now)
    if q is None:
        return None
    left = q["stops"][q["k"]:]
    m = tc.minute_of(d.day, now)
    if q["k"] >= len(q["stops"]) - (1 if h["direction"] == "in" else 0) and h["direction"] == "in":
        return None
    new = _place_in(left, q["here"], adds, u["direction"], h["depart_min"])
    path = ([q["here"]] if q["here"] else []) + new
    old_path = ([q["here"]] if q["here"] else []) + left
    pts = lambda ps: [(p["lat"], p["lng"]) for p in ps]
    r = lines.directions(pts(path)) if road else None
    r0 = lines.directions(pts(old_path)) if r else None
    # when the helper's remaining stops would be reached without the change
    before = [s["plan"] + q["delay"] for s in left]
    if q["here"]:
        before = [max(b, m + 0.5) for b in before]
    begin = m if q["here"] else h["depart_min"]
    own_road = eng.road_of(refs.org_id, h["route_id"])[3]
    off_road: list = []

    def passes(ps: list) -> bool:
        """These points lie along the line's own road, in this order: the bus goes by them anyway."""
        ok = bool(own_road) and _along(own_road, ps)
        off_road.append(not ok)
        return ok
    t_new = _times(new, left, {**q["here"], "of": "x"} if q["here"] else None, begin, before, r, r0, passes)
    same_road = bool(off_road) and not any(off_road)
    tl = []
    j = 0
    for s, t in zip(new, t_new):
        own = s["of"] == "own"
        row = {"name": s["name"], "lat": s["lat"], "lng": s["lng"], "of": "both" if s.get("both") else s["of"], "new": round(t, 1)}
        if own:
            row["was"] = round(s["plan"], 1)
            row["before"] = round(before[j], 1)
            j += 1
        if s.get("both"):
            row["was_added"] = round(s["plan_u"], 1)
        elif not own:
            row["was"] = round(s["plan"], 1)
        tl.append(row)
    late_min = float(tc.settings(refs.org_id)["late_min"])
    end_h = next(x for x in reversed(tl) if x["of"] in ("own", "both"))
    if h["direction"] == "in":
        own_late = end_h["new"] - end_h["was"]
        ends = [x for x in tl if x["of"] in ("added", "both")]
        add_late = ends[-1]["new"] - (ends[-1].get("was_added") if ends[-1]["of"] == "both" else ends[-1]["was"])
    else:
        own_late = max((x["new"] - x["was"] for x in tl if x["of"] in ("own", "both")), default=0)
        add_late = max((x["new"] - (x.get("was_added") if x["of"] == "both" else x["was"]) for x in tl if x["of"] in ("added", "both")), default=0)
    pick_late = max((x["new"] - (x.get("was_added") if x["of"] == "both" else x["was"]) for x in tl if x["of"] in ("added", "both")), default=0)
    extra = end_h["new"] - end_h["before"]
    km_new = r["km"] if r else sum((rules.km_between(a, b) or 0) * 1.35 for a, b in zip(path, path[1:]))
    km_old = sum((rules.km_between(a, b) or 0) * 1.35 for a, b in zip(old_path, old_path[1:]))
    if r and r0:
        km_old = km_new if same_road else r0["km"]
    v = refs.vehicles.get(h.get("vehicle_id")) or {}
    cap, own_n = v.get("seats"), h.get("expected")
    free = cap - own_n if cap is not None and own_n is not None else None
    return {"plan_id": h["id"], "line_id": h.get("line_id"), "name": refs.row_name(h), "driver_id": h["driver_id"], "vehicle_id": h["vehicle_id"], "running": q["here"] is not None, "done_n": q["k"],
            "timeline": tl, "added": len([x for x in tl if x["of"] in ("added", "both")]), "extra_min": max(0, round(extra)), "extra_km": max(0.0, round(km_new - km_old, 1)),
            "own_late_min": round(own_late), "added_late_min": round(add_late), "pickup_late_min": round(pick_late), "own_late": own_late > late_min + 0.5, "added_late": add_late > late_min + 0.5,
            "seats": {"cap": cap, "own": own_n, "free": free}, "coords": r["coords"] if r else [[p["lng"], p["lat"]] for p in path], "road": bool(r)}


def _mergeable(refs: tc.Refs, d: tp.Day, u: dict, now: datetime) -> tuple:
    """Lines worth looking at: same direction, near in time and place. (rows, hidden because clients do not share buses)"""
    m = tc.minute_of(d.day, now)
    pu = refs.place(u.get("route_id")) or {}
    if not pu.get("first"):
        return [], 0
    out, hidden = [], 0
    uc = refs.clients.get(u.get("client_id")) or {}
    for h in d.rows.values():
        if h["id"] == u["id"] or h["status"] != "planned" or not h.get("driver_id") or not h.get("vehicle_id") or h["direction"] != u["direction"] or h.get("ended_at") or h.get("outcome"):
            continue
        if not h.get("trip_id") and h["depart_min"] < m - 5:
            continue                                         # it has not left either: no help there
        if not -70 <= h["depart_min"] - u["depart_min"] <= 45 or rules.end_min(h) < m + 5:
            continue
        ph = refs.place(h.get("route_id")) or {}
        if not ph.get("first"):
            continue
        site_u, site_h = (pu["last"], ph["last"]) if u["direction"] == "in" else (pu["first"], ph["first"])
        far_u = pu["first"] if u["direction"] == "in" else pu["last"]
        far_h = ph["first"] if u["direction"] == "in" else ph["last"]
        apart = rules.km_between(site_u, site_h)
        if apart is None or apart > 9:
            continue
        # the stops must lie on the way: the farther end of the helper is behind (or beside) the uncovered line's
        a, b, c = rules.km_between(far_h, far_u) or 0, rules.km_between(far_u, site_h) or 0, rules.km_between(far_h, site_h) or 0
        if a + b > c * 1.45 + 6:
            continue
        if h.get("client_id") != u.get("client_id"):
            hc = refs.clients.get(h.get("client_id")) or {}
            if not (uc.get("allow_mixing") and hc.get("allow_mixing")):
                hidden += 1
                continue
        out.append(((a + b - c) + apart, h))
    out.sort(key=lambda x: x[0])
    return [h for _, h in out[:10]], hidden


def _merges(refs: tc.Refs, d: tp.Day, u: dict, now: datetime) -> tuple:
    adds = [{"name": s["name"], "lat": s["lat"], "lng": s["lng"], "of": "added", "plan": u["depart_min"] + s["at_min"], "i": i} for i, s in enumerate(_stops(refs, u["route_id"]))]
    if len(adds) < 2:
        return [], 0
    hs, hidden = _mergeable(refs, d, u, now)
    need = u.get("expected")
    rough = []
    for h in hs:
        got = _merge(refs, d, u, h, adds, now, road=False)
        if got and got["extra_min"] <= MAX_DETOUR_MIN * 1.4:
            rough.append((got, h))
    rough.sort(key=lambda x: _merge_cost(need, [x[0]]))
    out = []
    jobs = {str(i): (lambda h=h: _merge(refs, d, u, h, adds, now)) for i, (_, h) in enumerate(rough[:4])}
    full = [x for x in (tc.parallel(**jobs) if jobs else {}).values() if x]
    for g in full:
        if g["extra_min"] <= MAX_DETOUR_MIN:
            out.append(_option(u, need, [g]))
    enough = [o for o in out if o["seats_ok"] is not False and not o["any_late"]]
    if not enough and len(rough) >= 2:
        out += _split(refs, d, u, adds, [h for _, h in rough[:4]], now, need)
    return out, hidden


def _split(refs: tc.Refs, d: tp.Day, u: dict, adds: list, hs: list, now: datetime, need: Optional[int]) -> list:
    """Two buses share the stops: the first part of the line to one, the rest to the other."""
    pick = adds[:-1] if u["direction"] == "in" else adds[1:]
    site = adds[-1] if u["direction"] == "in" else adds[0]
    if len(pick) < 2:
        return []
    best = None
    for a in hs:
        for b in hs:
            if a["id"] == b["id"]:
                continue
            for cut in {len(pick) // 2, max(1, len(pick) // 3), max(1, 2 * len(pick) // 3)}:
                if not 0 < cut < len(pick):
                    continue
                pa, pb = pick[:cut], pick[cut:]
                xa = pa + [site] if u["direction"] == "in" else [site] + pa
                xb = pb + [site] if u["direction"] == "in" else [site] + pb
                ga, gb = _merge(refs, d, u, a, xa, now, road=False), _merge(refs, d, u, b, xb, now, road=False)
                if not ga or not gb:
                    continue
                c = _merge_cost(need, [ga, gb])
                if best is None or c < best[0]:
                    best = (c, a, xa, b, xb)
    if best is None:
        return []
    got = tc.parallel(a=lambda: _merge(refs, d, u, best[1], best[2], now), b=lambda: _merge(refs, d, u, best[3], best[4], now))
    if not got["a"] or not got["b"] or max(got["a"]["extra_min"], got["b"]["extra_min"]) > MAX_DETOUR_MIN:
        return []
    return [_option(u, need, [got["a"], got["b"]])]


def _seats_ok(need: Optional[int], parts: list) -> Optional[bool]:
    free = [p["seats"]["free"] for p in parts]
    if need is None or any(f is None for f in free):
        return None
    return sum(max(0, f) for f in free) >= need


def _merge_cost(need: Optional[int], parts: list) -> float:
    c = 4.0 + (6 if len(parts) > 1 else 0)
    ok = _seats_ok(need, parts)
    c += 10 if ok is None else 0 if ok else 60
    for p in parts:
        c += 0.45 * p["extra_min"] + 3.0 * max(0, p["added_late_min"] - 3) + 3.5 * max(0, p["own_late_min"] - 5) + 0.8 * max(0, p["pickup_late_min"] - 5)
        c += 12 * (p["own_late"] + p["added_late"])
    return round(c, 1)


def _option(u: dict, need: Optional[int], parts: list) -> dict:
    ok = _seats_ok(need, parts)
    return {"kind": "merge", "parts": parts, "need": need, "seats_ok": ok, "any_late": any(p["own_late"] or p["added_late"] for p in parts),
            "extra_min": max(p["extra_min"] for p in parts), "extra_km": round(sum(p["extra_km"] for p in parts), 1),
            "late_min": max(0, max(p["added_late_min"] for p in parts)), "cost": _merge_cost(need, parts)}


# ── nobody makes it: a driver of a later line goes now ──────────────────────
def _swaps(refs: tc.Refs, d: tp.Day, u: dict, frees: list, now: datetime) -> list:
    m = tc.minute_of(d.day, now)
    first = (refs.place(u.get("route_id")) or {}).get("first")
    if not first:
        return []
    want = max([x for x in (u.get("expected"), u.get("min_seats")) if x is not None], default=0)
    rows = list(d.rows.values())
    near = []
    for h in rows:
        if h["id"] == u["id"] or h["status"] != "planned" or h.get("trip_id") or not h.get("driver_id") or not h.get("vehicle_id") or h.get("locked"):
            continue
        if not 30 <= h["depart_min"] - max(m, u["depart_min"]) <= 180 or refs.driver_off(h["driver_id"], d.day):
            continue
        v = refs.vehicles.get(h["vehicle_id"]) or {}
        if (v.get("seats") or 0) < want:
            continue
        p = refs.pref(h["driver_id"], u.get("line_id"), u.get("client_id"))
        if p and p["kind"] in ("never", "avoid"):
            continue
        others = [r for r in rows if r.get("driver_id") == h["driver_id"] and r["id"] != h["id"] and r["status"] == "planned"]
        if rules._fit(others, [u], refs.ends, 5)[0] == "busy":
            continue
        w = whereabouts(refs, h["driver_id"], h["vehicle_id"], rows, now, d.day, u["depart_min"])
        if w["src"] == "none" or w.get("free_at"):
            continue
        go = rules.drive_min(w, first, m) or 0
        near.append((go, h, w))
    near.sort(key=lambda x: x[0])
    near = near[:5]
    got = matrix([{"lat": w["lat"], "lng": w["lng"]} for _, _, w in near], first)
    out = []
    dep = tc.at(d.day, u["depart_min"])
    for (go, h, w), g in zip(near, got):
        ready = now + timedelta(minutes=READY_MIN + (g if g is not None else go))
        late = max(0, round((ready - dep).total_seconds() / 60))
        h1 = (refs.place(h.get("route_id")) or {}).get("first")
        for f in _drivers(refs, d, h, now, limit=5):
            if f["driver_id"] in (h["driver_id"], u.get("driver_id")) or f["late_min"] is None or f["late_min"] > 0 or f["bus"] == "none":
                continue
            out.append({"kind": "swap", "driver_id": h["driver_id"], "vehicle_id": h["vehicle_id"], "from": w, "late_min": late, "ready_at": ready.isoformat(),
                        "eta_min": round((ready - now).total_seconds() / 60), "other": {"plan_id": h["id"], "line_id": h.get("line_id"), "name": refs.row_name(h), "depart_min": h["depart_min"],
                        "driver_id": f["driver_id"], "vehicle_id": f["vehicle_id"], "late_min": f["late_min"], "from": f["from"]},
                        "cost": round(3.0 * late + 9 + 0.18 * (go or 0), 1), "why": []})
            break
    return sorted(out, key=lambda o: o["cost"])[:2]


# ── all the ways out, best first ────────────────────────────────────────────
_cache: dict = {}


def options(org_id: str, plan_id: str, *, fresh: bool = False) -> dict:
    refs = tc.refs(org_id)
    row = tc.rows(supabase.table("tr_trips").select("id, plan_date").eq("org_id", org_id).eq("id", plan_id).limit(1))
    tc.need(row, 404, "This trip is not in the plan.")
    day = date.fromisoformat(row[0]["plan_date"])
    eng.load_org(org_id)
    d = tp.get_day(org_id, day)
    u = d.rows[plan_id]
    key = (plan_id, d.revision)
    hit = _cache.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < 25:
        return hit[1]
    now = tc.now_utc()
    m = tc.minute_of(day, now)
    ask = {**u}
    got = tc.parallel(drv=lambda: _drivers(refs, d, ask, now), mrg=lambda: _merges(refs, d, ask, now) if u.get("route_id") else ([], 0))
    opts = got["drv"][:6] + got["mrg"][0]
    good = [o for o in opts if o.get("late_min") == 0 and o.get("seats_ok") is not False]
    if not good:
        try:
            opts += _swaps(refs, d, ask, got["drv"], now)
        except Exception as exc:
            log.warning("swaps %s: %s", plan_id, str(exc)[:160])
    opts.sort(key=lambda o: o["cost"])
    opts = [o for o in opts if o["cost"] < 200][:9]
    rest = _rest_of_day(refs, d, u, m)
    for o in opts:
        if rest and o["kind"] == "driver":
            o["also"] = _takes_too(refs, d, u, o, rest)
    for i, o in enumerate(opts):
        o["key"] = f"{o['kind']}:{o.get('driver_id') or '+'.join(p['plan_id'] for p in o['parts'])}"
        o["best"] = i == 0
        o["reason"] = _reason(o, opts)
    ok = [o for o in opts if o.get("late_min") is not None and o["late_min"] <= float(tc.settings(org_id)["late_min"]) and o.get("seats_ok") is not False]
    out = {"plan_id": plan_id, "day": day.isoformat(), "at": now.isoformat(), "in_min": round(u["depart_min"] - m), "options": opts, "none_in_time": not ok,
           "unknown_places": sum(1 for o in got["drv"] if o["from"]["src"] == "none"), "positions": any(o["from"]["src"] in ("bus", "phone", "trip") for o in got["drv"]),
           "no_mixing": got["mrg"][1], "expected": u.get("expected"), "stops": [{"name": s["name"], "lat": s["lat"], "lng": s["lng"], "min": u["depart_min"] + s["at_min"]} for s in _stops(refs, u["route_id"])] if u.get("route_id") else []}
    if len(_cache) > 300:
        _cache.clear()
    _cache[key] = (time.monotonic(), out)
    return out


def _rest_of_day(refs: tc.Refs, d: tp.Day, u: dict, m: float) -> list:
    """The other trips an absent driver leaves behind today."""
    who = u.get("driver_id")
    away = who and (refs.driver_off(who, d.day) or who in live.called_off(list(d.rows.values())))
    if not away:
        return []
    return sorted((r for r in d.rows.values() if r["id"] != u["id"] and r.get("driver_id") == who and r["status"] == "planned" and not r.get("trip_id") and not r.get("outcome") and r["depart_min"] > max(m, u["depart_min"])),
                  key=lambda r: r["depart_min"])


def _takes_too(refs: tc.Refs, d: tp.Day, u: dict, o: dict, rest: list) -> list:
    """Which of those the same replacement can do as well, with the same bus."""
    turn = float(tc.settings(refs.org_id).get("turnaround_min") or 0)
    on = lambda key, who: [r for r in d.rows.values() if r.get(key) == who and rules.live(r) and r["id"] != u["id"]]
    out = []
    for r in rest:
        mine = [*on("driver_id", o["driver_id"]), u, *out]
        bus = [x for x in on("vehicle_id", o["vehicle_id"]) if x["id"] != r["id"] and x not in rest] + [u, *out]
        if rules._fit(mine, [r], refs.ends, turn)[0] == "free" and rules._fit(bus, [r], refs.ends, turn)[0] != "busy":
            out.append(r)
    return [{"id": r["id"], "line_id": r.get("line_id"), "name": refs.row_name(r), "direction": r["direction"], "depart_min": r["depart_min"]} for r in out]


def _reason(o: dict, opts: list) -> list:
    """Why this one, in codes the screens put into words."""
    r = []
    if o["kind"] == "merge":
        r.append({"code": "on_the_way", "min": o["extra_min"], "km": o["extra_km"]})
        if not o["any_late"]:
            r.append({"code": "both_on_time"})
        if o["seats_ok"]:
            r.append({"code": "seats_ok", "free": sum(p["seats"]["free"] for p in o["parts"]), "need": o["need"]})
    elif o["kind"] == "driver":
        if o["late_min"] == 0:
            r.append({"code": "arrives", "at": o["ready_at"]})
        elif o["late_min"] is not None:
            others = [x["late_min"] for x in opts if x.get("late_min") is not None and x is not o]
            r.append({"code": "least_late" if all(o["late_min"] <= x for x in others) else "late", "min": o["late_min"]})
        else:
            r.append({"code": "place_unknown"})
        if o["bus"] == "own":
            r.append({"code": "with_bus"})
        for c in ("knows_line", "preferred", "rating"):
            r += [x for x in o["why"] if x["code"] == c]
    else:
        r.append({"code": "swap_later"})
    return r


# ── one tap ─────────────────────────────────────────────────────────────────
def _find(org_id: str, plan_id: str, key: str) -> dict:
    got = options(org_id, plan_id)
    o = next((x for x in got["options"] if x["key"] == key), None)
    if o is None:
        got = options(org_id, plan_id, fresh=True)
        o = next((x for x in got["options"] if x["key"] == key), None)
    if o is None:
        raise tc.bad("تغيّر الوضع ولم يعد هذا الحل متاحًا. هذه هي الحلول الآن.", "Things changed and this option is gone. Here are the options now.", 409)
    return o


def apply(org_id: str, plan_id: str, key: str, who: dict, reason: Optional[str] = None, also: bool = True) -> dict:
    o = _find(org_id, plan_id, key)
    refs = tc.refs(org_id)
    r0 = tc.rows(supabase.table("tr_trips").select("plan_date").eq("id", plan_id).limit(1))[0]
    day = date.fromisoformat(r0["plan_date"])
    d = tp.get_day(org_id, day)
    u = d.rows[plan_id]
    now = tc.now_utc()
    why = reason or ("problem" if (u.get("problem") or {}).get("at") else "absent" if refs.driver_off(u.get("driver_id"), day) else "no_driver" if not u.get("driver_id") else "replaced")
    if o["kind"] == "merge":
        return {**_apply_merge(refs, d, u, o, who, why), "kind": "merge"}
    base = {"from_driver_id": u.get("driver_id") or (u.get("base") or {}).get("driver_id"), "from_vehicle_id": u.get("vehicle_id") or (u.get("base") or {}).get("vehicle_id"),
            "reason": why, "by": who.get("name"), "at": now.isoformat()}
    ch = [{"id": u["id"], "set": {"driver_id": o["driver_id"], "vehicle_id": o["vehicle_id"], "problem": _closed(u, now, who)}}]
    covers = {u["id"]: {"kind": "swap" if o["kind"] == "swap" else "driver", **base, "ready_at": o.get("ready_at"), "late_min": o.get("late_min"), "from": o["from"].get("src"),
                        "place": {"lat": o["from"].get("lat"), "lng": o["from"].get("lng")} if o["from"].get("lat") is not None else None}}
    ids = [u["id"]]
    for x in (o.get("also") or []) if also else []:
        if x["id"] in d.rows and not d.rows[x["id"]].get("trip_id"):
            ch.append({"id": x["id"], "set": {"driver_id": o["driver_id"], "vehicle_id": o["vehicle_id"]}})
            covers[x["id"]] = {"kind": "driver", **base}
            ids.append(x["id"])
    if o["kind"] == "swap":
        h = d.rows[o["other"]["plan_id"]]
        ch.append({"id": h["id"], "set": {"driver_id": o["other"]["driver_id"], "vehicle_id": o["other"]["vehicle_id"]}})
        covers[h["id"]] = {"kind": "swap", "from_driver_id": h["driver_id"], "from_vehicle_id": h["vehicle_id"], "reason": "swap", "by": who.get("name"), "at": now.isoformat(), "late_min": 0}
        ids.append(h["id"])
    res = tp.apply(org_id, day, [{**c, "set": {k: v for k, v in c["set"].items() if k != "problem"}} for c in ch], who, scope="day", source="cover", note=why)
    tp._rpc_apply(d, [{"id": i, "set": {"cover": c, **({"problem": ch[0]["set"]["problem"]} if i == u["id"] and ch[0]["set"]["problem"] else {})}} for i, c in covers.items()], who, source="cover", log_it=False)
    pub = tp.publish(org_id, day, who, ids, kind="cover") if d.meta.get("published_at") else None
    _cache.clear()
    return {"kind": o["kind"], "batch": res["batch"], "ids": ids, "revision": d.revision, "told": pub}


def _closed(u: dict, now: datetime, who: dict) -> Optional[dict]:
    p = u.get("problem") or {}
    return {**p, "resolved_at": now.isoformat(), "resolved_by": "office"} if p and not p.get("resolved_at") else (p or None)


def _apply_merge(refs: tc.Refs, d: tp.Day, u: dict, o: dict, who: dict, why: str) -> dict:
    org_id, day, now = refs.org_id, d.day, tc.now_utc()
    mid = str(uuid.uuid4())
    helpers, changes, notes, asg = [], [], [], []
    for p in o["parts"]:
        h = d.rows[p["plan_id"]]
        before = _stops(refs, h["route_id"])
        tl = p["timeline"]
        head = before[:p["done_n"]]
        ss = [{"name": s["name"], "lat": s["lat"], "lng": s["lng"], "at_min": s["at_min"]} for s in head] + \
             [{"name": x["name"], "lat": x["lat"], "lng": x["lng"], "at_min": max(0, round(x["new"] - h["depart_min"]))} for x in tl]
        for a, b in zip(ss, ss[1:]):
            b["at_min"] = max(b["at_min"], a["at_min"])
        coords = p["coords"]
        if head:                                             # the road already driven stays as it was
            old = tc.rows(supabase.table("routes").select("geometry").eq("id", h["route_id"]).limit(1))
            line = ((old[0].get("geometry") if old else None) or {}).get("coordinates") or []
            if line and coords:
                j = min(range(len(line)), key=lambda i: (line[i][0] - coords[0][0]) ** 2 + (line[i][1] - coords[0][1]) ** 2)
                coords = line[:j + 1] + coords
        name = f"{refs.row_name(h)} + {(refs.lines.get(u.get('line_id')) or {}).get('code') or refs.row_name(u)}"
        route = lines.write_route(org_id, name, ss, h["depart_min"], geometry={"type": "LineString", "coordinates": coords}, km=round(sum((rules.km_between({"lng": a[0], "lat": a[1]}, {"lng": b[0], "lat": b[1]}) or 0) for a, b in zip(coords, coords[1:])), 2), active=False)
        dur = max(5, ss[-1]["at_min"])
        added = [{"name": x["name"], "lat": x["lat"], "lng": x["lng"], "was": x.get("was_added") if x["of"] == "both" else x["was"], "new": x["new"], "id": route["stops"][len(head) + i]["id"], "both": x["of"] == "both"}
                 for i, x in enumerate(tl) if x["of"] in ("added", "both")]
        cover = {"kind": "helper", "merge_id": mid, "for": u["id"], "for_line_id": u.get("line_id"), "for_name": refs.row_name(u), "extra_min": p["extra_min"], "extra_km": p["extra_km"], "stops": [a["id"] for a in added],
                 "route_before": h["route_id"], "duration_before": h["duration_min"], "by": who.get("name"), "at": now.isoformat()}
        s = {"route_id": route["id"], "duration_min": dur, "cover": cover}
        if h.get("pub"):
            s["pub"] = {**h["pub"], "route_id": route["id"], "duration_min": dur}
            s["seen_at"] = None
            notes.append({"driver_id": h["driver_id"], "plan_id": h["id"], "kind": "added_stops", "payload": {"stops": [a["name"] for a in added], "extra_min": p["extra_min"]}})
        changes.append({"id": h["id"], "set": s})
        if h.get("assignment_id"):
            asg.append((h["assignment_id"], tp._assignment(refs, d, {**h, **s})))
        helpers.append({"plan_id": h["id"], "line_id": h.get("line_id"), "name": refs.row_name(h), "driver_id": h["driver_id"], "vehicle_id": h["vehicle_id"], "route_before": h["route_id"], "route_after": route["id"],
                        "duration_before": h["duration_min"], "stops": added, "extra_min": p["extra_min"], "extra_km": p["extra_km"], "own_late_min": p["own_late_min"], "added_late_min": p["added_late_min"], "seats": p["seats"]})
    supabase.table("tr_merges").insert({"id": mid, "org_id": org_id, "plan_date": day.isoformat(), "plan_id": u["id"], "helpers": helpers, "created_by": who.get("id"), "created_by_name": who.get("name")}).execute()
    changes.append({"id": u["id"], "set": {"status": "merged", "merge_id": mid, "problem": _closed(u, now, who),
                                           "cover": {"kind": "merged", "merge_id": mid, "into": [h["plan_id"] for h in helpers], "from_driver_id": u.get("driver_id") or (u.get("base") or {}).get("driver_id"),
                                                     "from_vehicle_id": u.get("vehicle_id"), "reason": why, "by": who.get("name"), "at": now.isoformat(), "late_min": o["late_min"]}}})
    res = tp._rpc_apply(d, changes, who, source="merge", note=why)
    for aid, a in asg:
        supabase.table("assignments").update({"route_id": a["route_id"], "start_time": a["start_time"], "end_time": a["end_time"]}).eq("id", aid).execute()
    for h in helpers:
        t = d.rows[h["plan_id"]].get("trip_id")
        if t:
            supabase.table("trips").update({"route_id": h["route_after"]}).eq("id", t).execute()
            eng.follow(t, route_id=h["route_after"])
    if d.meta.get("published_at"):
        msgs.notices(refs, day, notes)
        if notes:
            msgs.push(refs, day, [n["driver_id"] for n in notes], "stops")
            cfg = tc.settings(org_id)["whatsapp"]
            if cfg.get("on_publish") and not cfg.get("only_unconfirmed"):
                per = {n["driver_id"]: [r for r in d.rows.values() if r.get("driver_id") == n["driver_id"] and r["status"] == "planned" and r.get("pub")] for n in notes}
                msgs.whatsapp(refs, day, "change", per, who.get("id"))
        tp.publish(org_id, day, who, [u["id"]], kind="cover")
    _cache.clear()
    return {"merge_id": mid, "ids": [u["id"]] + [h["plan_id"] for h in helpers], "batch": res["batch"], "revision": d.revision}


def can_undo(d: tp.Day, m: dict) -> bool:
    for h in m["helpers"]:
        r = d.rows.get(h["plan_id"]) or {}
        if r.get("ended_at"):
            return False
        lv = eng.by_row(h["plan_id"])
        if lv is not None and any((lv.visits.get(s["id"]) or {}).get("status") in ("visited", "passed") or lv.state.get("inside") == s["id"] for s in h["stops"] if not s.get("both")):
            return False
        if lv is not None and any((lv.visits.get(s["id"]) or {}).get("status") == "visited" for s in h["stops"]):
            return False
    return True


def undo(org_id: str, merge_id: str, who: dict) -> dict:
    refs = tc.refs(org_id)
    got = tc.rows(supabase.table("tr_merges").select("*").eq("org_id", org_id).eq("id", merge_id).eq("status", "active").limit(1))
    tc.need(got, 404, "This merge is no longer active.")
    m = got[0]
    day = date.fromisoformat(m["plan_date"])
    d = tp.get_day(org_id, day)
    if not can_undo(d, m):
        raise tc.bad("وصلت الحافلة إلى المحطات المضافة، فلم يعد التراجع ممكنًا.", "The bus has reached the added stops, so this can no longer be undone.", 409)
    changes, notes = [], []
    for h in m["helpers"]:
        r = d.rows.get(h["plan_id"])
        if not r:
            continue
        s = {"route_id": h["route_before"], "duration_min": h["duration_before"], "cover": None}
        if r.get("pub"):
            s["pub"] = {**r["pub"], "route_id": h["route_before"], "duration_min": h["duration_before"]}
            notes.append({"driver_id": r["driver_id"], "plan_id": r["id"], "kind": "removed_stops", "payload": {"stops": [x["name"] for x in h["stops"]]}})
        changes.append({"id": r["id"], "set": s})
    u = d.rows.get(m["plan_id"])
    if u:
        c = u.get("cover") or {}
        off = refs.driver_off(c.get("from_driver_id"), day)
        changes.append({"id": u["id"], "set": {"status": "planned", "merge_id": None, "cover": {"kind": "undone", "from_driver_id": c.get("from_driver_id"), "reason": c.get("reason")},
                                               "driver_id": None if off or not u.get("driver_id") else u["driver_id"], **tp.reopened(u, u.get("driver_id"))}})
    res = tp._rpc_apply(d, changes, who, source="merge", note="undo")
    supabase.table("tr_merges").update({"status": "undone", "undone_at": tc.now_utc().isoformat(), "undone_by": who.get("id")}).eq("id", merge_id).execute()
    for h in m["helpers"]:
        r = d.rows.get(h["plan_id"]) or {}
        if r.get("assignment_id"):
            a = tp._assignment(refs, d, r)
            supabase.table("assignments").update({"route_id": a["route_id"], "start_time": a["start_time"], "end_time": a["end_time"]}).eq("id", r["assignment_id"]).execute()
        if r.get("trip_id"):
            supabase.table("trips").update({"route_id": h["route_before"]}).eq("id", r["trip_id"]).execute()
            eng.follow(r["trip_id"], route_id=h["route_before"])
    if notes and d.meta.get("published_at"):
        msgs.notices(refs, day, notes)
        msgs.push(refs, day, [n["driver_id"] for n in notes], "change")
    _cache.clear()
    return {"ids": [c["id"] for c in changes], "revision": d.revision, "batch": res["batch"]}


def on_finish(lv, got: dict) -> None:
    """A helper's trip ended: what became of the stops it took from the other line."""
    d = tp.get_day(lv.org, lv.day)
    r = d.rows.get(lv.row_id) or {}
    c = r.get("cover") or {}
    if c.get("kind") != "helper" or not c.get("for"):
        return
    u = d.rows.get(c["for"])
    m = tc.rows(supabase.table("tr_merges").select("*").eq("id", c["merge_id"]).limit(1))
    if not u or not m:
        return
    mine = next((h for h in m[0]["helpers"] if h["plan_id"] == lv.row_id), None)
    if not mine:
        return
    f = dict(u.get("facts") or {})
    served = [s for s in mine["stops"] if (lv.visits.get(s["id"]) or {}).get("status") in ("visited", "passed")]
    ends = [s for s in mine["stops"] if (lv.visits.get(s["id"]) or {}).get("arrival_time")]
    f["stops"] = f.get("stops", 0) + len(mine["stops"])
    f["served"] = f.get("served", 0) + len(served)
    if ends:
        e = ends[-1] if u["direction"] == "in" else ends[0]
        late = (eng._dt(lv.visits[e["id"]]["arrival_time"]) - tc.at(lv.day, e["was"])).total_seconds()
        f["delay_s"] = round(max(late, f.get("delay_s", -1e9)))
        f["end_delay_s"] = f["delay_s"]
    f["by_merge"] = True
    out = "late" if (f.get("delay_s") or 0) > float(tc.settings(lv.org)["late_min"]) * 60 else "done"
    tp.set_fields(lv.org, lv.day, [{"id": u["id"], "set": {"facts": f, "outcome": out, "ended_at": lv.trip.get("ended_at")}}])
