"""TRANSPORT MODULE — the day as it is right now.

`today(org)` is the one payload behind "Today" and the live map: for every trip
of the day where it stands (`state`), for running ones what the engine sees, and
`attention`: the short list of lines that need a person, worst first, each with
one plain reason. Nothing here writes.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
import transport_engine as eng
import transport_itrack as itrack
import transport_plan as tp
import transport_rules as rules

# what makes a line red (nobody will come unless someone acts) … and what only needs an eye
RED = ("no_driver", "no_bus", "absent", "problem", "bus_out", "driver_twice", "bus_twice", "not_started", "will_miss", "breakdown")
ORDER = {k: i for i, k in enumerate(RED + ("unconfirmed", "not_moving", "late", "lost", "unpublished"))}
OVERDUE_MIN = 6


def _prev(rows: list, r: dict, key: str) -> Optional[dict]:
    """What this driver (or bus) does before this trip today."""
    who = r.get(key)
    mine = [x for x in rows if x is not r and x["status"] == "planned" and x.get(key) == who and x["depart_min"] < r["depart_min"]]
    return max(mine, key=lambda x: x["depart_min"]) if mine else None


def arrival_gap(refs: tc.Refs, rows: list, r: dict, now: datetime, day: date) -> Optional[dict]:
    """Can the bus be at the first stop in time? {late_min, from} when it cannot; None when it can or nobody can tell."""
    first = (refs.place(r.get("route_id")) or {}).get("first")
    if not first:
        return None
    dep = tc.at(day, r["depart_min"])
    p = _prev(rows, r, "vehicle_id") or _prev(rows, r, "driver_id")
    lv = eng.by_row(p["id"]) if p else None
    if lv is not None:
        v = lv.view(now)
        end = eng._dt(v.get("end_eta"))
        last = (refs.place(p.get("route_id")) or {}).get("last")
        if end is None:
            return None
        ready = end + timedelta(minutes=2 + (rules.drive_min(last, first, r["depart_min"]) or 0))
        why = "busy"
    else:
        if p and not p.get("ended_at") and not p.get("outcome"):
            return None                                      # its earlier trip has not run yet; that one speaks for itself
        q = eng.position(r.get("vehicle_id"), 20)
        if not q:
            return None
        go = rules.drive_min(q, first, r["depart_min"]) or 0
        if go < 4:
            return None
        ready, why = now + timedelta(minutes=go), "far"
    late = (ready - dep).total_seconds() / 60
    return {"late_min": round(late), "why": why, "ready": ready.isoformat()} if late > 5 else None


def called_off(rows: list) -> dict:
    """Drivers who told us today they are not coming: {driver_id: kind}. Covering one of their trips does not bring
    them back; only their own "it is solved", or the office closing the problem, does."""
    out = {}
    for r in rows:
        p = r.get("problem") or {}
        if p.get("kind") in ("sick", "cannot_come") and p.get("driver_id") and (not p.get("resolved_at") or p.get("resolved_by") == "office"):
            out[p["driver_id"]] = p["kind"]
    return out


def view(lv: eng.Live, now: datetime) -> dict:
    """A running trip, with the vehicle where its own tracking device says it is when that is fresh. Stops and lateness come
    from the driver's app only: when the app is silent they are left out, never guessed from an old place."""
    v = lv.view(now)
    g = itrack.on_map(lv.vehicle_id, now)
    if g and g["fresh"]:
        blind = v["lost"]
        v.update(lat=g["lat"], lng=g["lng"], kmh=g["kmh"], heading=g["heading"], at=g["at"], ago_s=g["ago_s"], source="itrack", gps=g["state"], lost=False)
        if blind:
            v.update(by_gps=True, delay_s=None, end_eta=None, not_moving=False, next={**v["next"], "eta": None} if v["next"] else None)
    return v


def drivers_now(today_rows: list, last_night: list, m: float) -> dict:
    """{vehicle: the row of today's plan that says who drives it}: the trip it should be on, else the next one, else the last."""
    best: dict = {}
    for rows, at in ((today_rows, m), (last_night, m + 1440)):
        for r in rows:
            v, a, b = r.get("vehicle_id"), r["depart_min"], r["depart_min"] + r["duration_min"]
            if not v or not r.get("driver_id") or r["status"] != "planned" or (rows is last_night and b + 15 < at):
                continue
            rank = (0, 0) if a - 30 <= at <= b + 15 else (1, a - at) if a > at else (2, at - b)
            if v not in best or rank < best[v][0]:
                best[v] = (rank, r)
    return {v: r for v, (_, r) in best.items()}


def status_of(r: dict, now_min: float) -> str:
    if r["status"] in ("cancelled", "merged"):
        return r["status"]
    if r.get("outcome"):
        return {"done": "done", "late": "done_late", "missed": "missed"}.get(r["outcome"], r["outcome"])
    if r.get("trip_id") and not r.get("ended_at"):
        return "running"
    return "upcoming"


def look(refs: tc.Refs, d: tp.Day, now: Optional[datetime] = None) -> tuple:
    """(states {row_id: {...}}, attention [...]) for one day."""
    now = now or tc.now_utc()
    m = tc.minute_of(d.day, now)
    cfg = tc.settings(refs.org_id)
    rows = list(d.rows.values())
    iss = tp.issues(refs, d)
    published = bool(d.meta.get("published_at"))
    states: dict = {}
    att: list = []
    away = called_off(rows)

    def add(r, kind, **x):
        att.append({"id": r["id"], "kind": kind, "red": kind in RED, "in_min": round(r["depart_min"] - m), **{k: v for k, v in x.items() if v is not None}})

    for r in rows:
        s = {"s": status_of(r, m)}
        states[r["id"]] = s
        if s["s"] in ("cancelled", "merged", "done", "done_late", "missed"):
            continue
        pub = r.get("pub") or {}
        prob = r.get("problem") or {}
        open_p = prob and not prob.get("resolved_at") and prob.get("driver_id") == r.get("driver_id")
        codes = {i["code"]: i for i in iss.get(r["id"]) or [] if not i.get("ok")}
        if s["s"] == "running":
            lv = eng.by_row(r["id"])
            if lv is None:
                continue
            v = view(lv, now)
            s.update(v)
            late = float(cfg["late_min"])
            s["late"] = bool(v["delay_s"] is not None and v["delay_s"] > (late * 60 if (v["done_n"] or 0) else 300))
            if open_p:
                add(r, "breakdown" if prob.get("kind") in ("breakdown", "accident") else "problem", problem=prob.get("kind"), note=prob.get("note"), since=prob.get("at"))
            elif v["not_moving"]:
                add(r, "not_moving", since=lv.started.isoformat())
            elif v["lost"]:
                add(r, "lost", since=v["at"])
            elif s["late"]:
                add(r, "late", late_min=round(v["delay_s"] / 60), eta=v["end_eta"])
            continue
        if r.get("site_id") and not pub:                     # made from a sheet, not given out through the system: nothing to chase
            s["open"] = True
            continue
        # not started yet
        left = r["depart_min"] - m
        if not published and not pub:
            if not r.get("driver_id") or not r.get("vehicle_id"):
                add(r, "no_driver" if not r.get("driver_id") else "no_bus")
            continue
        if not r.get("driver_id"):
            c = r.get("cover") or {}
            add(r, "no_driver", was=c.get("from_driver_id"), why=c.get("reason"))
        elif not r.get("vehicle_id"):
            add(r, "no_bus")
        elif "driver_off" in codes:
            add(r, "absent", why=codes["driver_off"].get("why"))
        elif open_p:
            add(r, "problem", problem=prob.get("kind"), note=prob.get("note"), since=prob.get("at"))
        elif r["driver_id"] in away:
            add(r, "absent", why=away[r["driver_id"]])
        elif "bus_off" in codes:
            add(r, "bus_out", why=codes["bus_off"].get("why"))
        elif "driver_twice" in codes or "bus_twice" in codes:
            k = "driver_twice" if "driver_twice" in codes else "bus_twice"
            add(r, k, other=codes[k].get("other"))
        elif left < -OVERDUE_MIN:
            add(r, "not_started", late_min=round(-left))
        else:
            gap = arrival_gap(refs, rows, r, now, d.day) if left < 120 else None
            if gap:
                add(r, "will_miss", late_min=gap["late_min"], why=gap["why"])
            elif not pub or tp.dirty(r):
                add(r, "unpublished")
            elif cfg.get("confirm_required") and not r.get("confirmed_at") and left <= float(cfg["unconfirmed_min"]):
                add(r, "unconfirmed", seen=bool(r.get("seen_at")))
        if r.get("confirmed_at"):
            s["ok"] = "confirmed"
        elif r.get("seen_at"):
            s["ok"] = "seen"
        elif pub:
            s["ok"] = "sent"
    att.sort(key=lambda a: (not a["red"], a["in_min"] if a["red"] else ORDER[a["kind"]], a["in_min"]))
    for a in att:
        states[a["id"]]["need"] = a["kind"]
        states[a["id"]]["red"] = a["red"]
    return states, att


def tally(rows: list, states: dict, att: list) -> dict:
    """The sentence at the top of Today, and the day's progress — counted in LINES, the way the office thinks."""
    red = {a["id"] for a in att if a["red"]}
    lines: dict = {}
    for r in rows:
        if r["status"] == "cancelled":
            continue
        lines.setdefault(r.get("line_id") or r["id"], []).append(r)
    need_rows = {a["id"] for a in att}
    out = {"lines": len(lines), "uncovered": 0, "need": 0, "trips": 0, "done": 0, "late": 0, "running": 0, "upcoming": 0, "missed": 0, "confirmed": 0, "to_confirm": 0, "open": 0}
    for rs in lines.values():
        out["uncovered"] += any(r["id"] in red for r in rs)
        out["need"] += any(r["id"] in need_rows for r in rs)
        out["open"] += all(states[r["id"]].get("open") for r in rs)
    out["covered"] = out["lines"] - out["uncovered"] - out["open"]
    for r in rows:
        s = states[r["id"]]["s"]
        if s == "cancelled":
            continue
        out["trips"] += 1
        if s in ("done", "done_late", "merged"):
            out["done"] += 1
            out["late"] += s == "done_late"
        elif s in ("running", "upcoming", "missed"):
            out[s] += 1
            out["late"] += bool(states[r["id"]].get("late"))
        if s == "upcoming":
            out["to_confirm"] += 1
            out["confirmed"] += bool(r.get("confirmed_at"))
    return out


_cache: dict = {}


def today(org_id: str, day: Optional[date] = None) -> dict:
    day = day or tc.today()
    hit = _cache.get((org_id, day))
    d = tp.get_day(org_id, day)
    if hit and time.monotonic() - hit[0] < 2.0 and hit[1]["revision"] == d.revision:
        return hit[1]
    eng.load_org(org_id)
    refs = tc.refs(org_id)
    now = tc.now_utc()
    states, att = look(refs, d, now)
    extra, y = [], None
    if day == tc.today():                                    # last night's trips still on the road
        y = tp.get_day(org_id, day - timedelta(days=1))
        extra = [r for r in y.rows.values() if r.get("trip_id") and not r.get("ended_at") and r["status"] == "planned" and eng.by_row(r["id"])]
        for r in extra:
            states[r["id"]] = {"s": "running", **view(eng.by_row(r["id"]), now)}
    busy = {r["vehicle_id"] for r in list(d.rows.values()) + extra if states[r["id"]]["s"] == "running"}
    parked, gps = [], []
    if y is not None:                                        # today only: the vehicles of the company's tracking account that are not on a trip
        who, linked = drivers_now(list(d.rows.values()), list(y.rows.values()), tc.minute_of(day, now)), itrack.linked(org_id)
        for vid, x in refs.vehicles.items():
            if vid in busy or x.get("status") == "removed":
                continue
            g, p = itrack.on_map(vid, now), eng._pos.get(vid)
            if g or vid in linked:                           # its device is silent: the last place anybody saw it, with its time
                g = g or {"state": "offline", **({"lat": round(p["lat"], 5), "lng": round(p["lng"], 5), "at": p["at"].isoformat(), "ago_s": max(0, round((now - p["at"]).total_seconds()))} if p else {})}
                r = who.get(vid) or {}
                gps.append({"v": vid, "driver_id": r.get("driver_id"), "row": r.get("id"), **{k: z for k, z in g.items() if k != "fresh"}})
    seen = {g["v"] for g in gps}
    for vid in refs.vehicles:
        p = eng._pos.get(vid)
        if p and vid not in busy and vid not in seen and (now - p["at"]).total_seconds() < 3600 * 14:
            parked.append({"v": vid, "lat": round(p["lat"], 5), "lng": round(p["lng"], 5), "at": p["at"].isoformat(), "kmh": round((p["speed"] or 0) * 3.6),
                           "heading": p["heading"], "src": p["source"]})
    out = {"day": day.isoformat(), "now": now.isoformat(), "minute": round(tc.minute_of(day, now)), "revision": d.revision, "published_at": d.meta.get("published_at"),
           "states": states, "attention": att, "sum": tally(list(d.rows.values()), states, att), "parked": parked, "gps": gps,
           "extra": [tp.row_out(r) for r in extra]}
    if len(_cache) > 40:
        _cache.clear()
    _cache[(org_id, day)] = (time.monotonic(), out)
    return out
