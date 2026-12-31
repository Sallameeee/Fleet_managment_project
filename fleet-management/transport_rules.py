"""TRANSPORT MODULE — the rules of a day's plan (pure functions, no database).

check(...)      what is wrong with a day: each problem has a code, a severity and
                the facts behind it. The dispatcher decides: a warning can be
                accepted; only what is truly impossible (one driver or bus in two
                places at once) stands in the way of publishing that trip.
  stop   impossible: driver_twice, bus_twice
  empty  nobody / no bus: no_driver, no_bus
  warn   everything else (accepted with one tap, kept in the row's `ack`)

suggest(...)    who could take a line, best first, always with the reasons.
distribute(...) the optional "fill for me" tool: a proposal, never applied here.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Callable, Optional

from dispatch_engine.travel import speed

# Egyptian professional licences: the biggest bus each may drive (seats)
LICENCE_SEATS = {"third": 17, "second": 26, "first": 200, "private": 9}
STOP, EMPTY, WARN = "stop", "empty", "warn"


def km_between(a: Optional[dict], b: Optional[dict]) -> Optional[float]:
    if not a or not b or a.get("lat") is None or b.get("lat") is None:
        return None
    r = 6371.0
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lng"] - a["lng"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def drive_min(a: Optional[dict], b: Optional[dict], minute: float = 600) -> Optional[float]:
    """Rough minutes to drive between two places at that time of day: road
    distance = 1.35 × straight line, speed by distance and rush hour."""
    km = km_between(a, b)
    if km is None:
        return None
    road = km * 1.35
    if a.get("area") or b.get("area"):                   # to or from a work site's zone: the engine's estimate, so that both say the same
        return road / speed(minute) * 60.0 if road > 0.25 else 0.0
    h = (minute % 1440) / 60.0
    rush = 6.5 <= h <= 9.5 or 15 <= h <= 19
    v = 22.0 if road < 6 else 30.0 if road < 20 else 46.0
    v *= 0.85 if rush else 1.15
    return max(2.0, road / v * 60.0) if road > 0.25 else 0.0


def end_min(r: dict) -> float:
    return r["depart_min"] + r["duration_min"]


def overlaps(a: dict, b: dict) -> bool:
    return a["depart_min"] < end_min(b) and b["depart_min"] < end_min(a)


def live(r: dict) -> bool:
    return r.get("status") == "planned"


def own_hours(d: Optional[dict]) -> Optional[tuple]:
    """(first, last) shift hour the office wrote for this driver."""
    d = d or {}
    a, b = d.get("work_start_min"), d.get("work_end_max") if d.get("work_end_max") is not None else d.get("work_end_min")
    return (a, b) if a is not None and b is not None and b > a else None


def day_limit(d: Optional[dict], general: float, soft: float = 0) -> float:
    """How long this driver's day may be: the company's rule, or his own hours when the office wrote them. Those are the hours of
    the shifts he serves, so the road to the first and back from the last come on top, up to the company's longest usual day (`soft`)."""
    h = own_hours(d)
    return max(float(h[1] - h[0]), min(h[1] - h[0] + 240.0, soft)) if h else general


def by_night(d: Optional[dict], cut: float) -> bool:
    """His duty goes on past the end of the plan day: one day holds the end of last night's duty and the start of tonight's."""
    h = own_hours(d)
    return bool(h) and (h[0] < cut or h[1] >= 1440 + cut)


def check(rows: list, *, day: date, drivers: dict, vehicles: dict, lines: dict, driver_off: Callable, vehicle_off: Callable,
          pref: Callable, place: Callable, settings: dict, prev_last: Optional[dict] = None, next_first: Optional[dict] = None) -> dict:
    """{row_id: [issue, …]} for one day. prev_last / next_first: {driver_id: minutes
    relative to this day's midnight} of the neighbouring days (rest)."""
    out: dict = {r["id"]: [] for r in rows}
    prev_last, next_first = prev_last or {}, next_first or {}
    turn = float(settings.get("turnaround_min") or 0)
    rest = float(settings.get("rest_hours") or 0) * 60
    longest = float(settings.get("day_hours") or 0) * 60
    soft, cut = float((settings.get("dispatch") or {}).get("soft_hours") or 0) * 60, float((settings.get("sheet") or {}).get("cutoff_min") or 0)
    for r in rows:
        if not live(r):
            continue
        if r.get("outside"):                             # a vehicle from outside the company has it
            continue
        add = out[r["id"]].append
        base = r.get("base") or {}
        if not r.get("driver_id"):
            why = driver_off(base.get("driver_id"), day) if base.get("driver_id") else None
            add({"code": "no_driver", "sev": EMPTY, "usual": base.get("driver_id"), **(why or {})})
        own_car = r.get("vehicle_kind") == "car" and (not r.get("driver_id") or (drivers.get(r["driver_id"]) or {}).get("private_car"))
        if not r.get("vehicle_id") and not own_car:      # one or two people in the driver's own car need no bus
            why = vehicle_off(base.get("vehicle_id"), day) if base.get("vehicle_id") else None
            add({"code": "no_bus", "sev": EMPTY, "usual": base.get("vehicle_id"), **(why or {})})
        d, v = drivers.get(r.get("driver_id")), vehicles.get(r.get("vehicle_id"))
        if r.get("driver_id"):
            off = driver_off(r["driver_id"], day, end_min(r))
            if off:
                add({"code": "driver_off", "sev": WARN, **off})
            exp = (d or {}).get("licence_expiry")
            if exp and exp < day.isoformat():
                add({"code": "driver_licence", "sev": WARN, "on": exp})
            cap = LICENCE_SEATS.get((d or {}).get("licence_type") or "")
            if cap and v and (v.get("seats") or 0) > cap:
                add({"code": "licence_class", "sev": WARN, "type": d["licence_type"], "seats": v["seats"]})
            p = pref(r["driver_id"], r.get("line_id"), r.get("client_id"))
            if p and p["kind"] in ("never", "avoid"):
                add({"code": f"pref_{p['kind']}", "sev": WARN, "note": p.get("note"), "on": "line" if p.get("line_id") else "client"})
        if r.get("vehicle_id"):
            off = vehicle_off(r["vehicle_id"], day, end_min(r))
            if off:
                add({"code": "bus_off", "sev": WARN, **off})
            exp = (v or {}).get("licence_expiry")
            if exp and exp < day.isoformat():
                add({"code": "bus_licence", "sev": WARN, "on": exp})
            seats = (v or {}).get("seats")
            want = max([x for x in (r.get("expected"), r.get("min_seats")) if x is not None], default=None)
            if seats is not None and want is not None and seats < want:
                add({"code": "bus_small", "sev": WARN, "seats": seats, "want": want, "expected": r.get("expected")})
    for key, twice, tight in (("driver_id", "driver_twice", "driver_tight"), ("vehicle_id", "bus_twice", "bus_tight")):
        by: dict = {}
        for r in rows:
            if live(r) and r.get(key):
                by.setdefault(r[key], []).append(r)
        for who, rs in by.items():
            rs.sort(key=lambda r: (r["depart_min"], r["id"]))
            for i, a in enumerate(rs):
                hit = False
                for b in rs[i + 1:]:
                    if overlaps(a, b):
                        out[a["id"]].append({"code": twice, "sev": STOP, "other": b["id"]})
                        out[b["id"]].append({"code": twice, "sev": STOP, "other": a["id"]})
                        hit = True
                    elif key == "driver_id" and a.get("site_id") and a.get("shift_min") is not None and (a["site_id"], a["direction"], a["shift_min"]) == (b.get("site_id"), b["direction"], b.get("shift_min")):
                        out[b["id"]].append({"code": "driver_same_hour", "sev": WARN, "other": a["id"]})          # the second group would wait for the first
                if hit or i + 1 >= len(rs):
                    continue
                b = rs[i + 1]
                gap = b["depart_min"] - end_min(a)
                off = 1 if a.get("site_id") else 0       # the length of a work site's trip is written in whole minutes, rounded up
                go = drive_min((place(a) or {}).get("last"), (place(b) or {}).get("first"), end_min(a) - off)
                need = (go if go is not None else 0) + turn
                if gap + off < need - 0.5:
                    if key == "vehicle_id" and a.get("driver_id") and a.get("driver_id") == b.get("driver_id"):
                        continue                      # the same pair: said once, on the driver
                    out[b["id"]].append({"code": tight, "sev": WARN, "other": a["id"], "gap": round(gap), "need": round(need),
                                         "known": go is not None})
            night = key == "driver_id" and by_night(drivers.get(who), cut)
            limit = day_limit(drivers.get(who), longest, soft)
            if key == "driver_id" and limit and len(rs) > 1:
                at = next((i for i in range(1, len(rs)) if rs[i]["depart_min"] - end_min(rs[i - 1]) >= rest), len(rs)) if night and rest else len(rs)
                for part in (rs[:at], rs[at:]):
                    last = max(part, key=end_min, default=None)
                    if last and end_min(last) - part[0]["depart_min"] > limit + 0.5:
                        out[last["id"]].append({"code": "driver_long", "sev": WARN, "hours": round((end_min(last) - part[0]["depart_min"]) / 60)})
            if key == "driver_id" and rest and not night:
                first, last = rs[0], max(rs, key=end_min)
                if who in prev_last and first["depart_min"] - prev_last[who] < rest - 0.5:
                    out[first["id"]].append({"code": "driver_rest", "sev": WARN, "hours": round((first["depart_min"] - prev_last[who]) / 60, 1),
                                             "side": "before"})
                if who in next_first and 1440 + next_first[who] - end_min(last) < rest - 0.5:
                    out[last["id"]].append({"code": "driver_rest", "sev": WARN,
                                            "hours": round((1440 + next_first[who] - end_min(last)) / 60, 1), "side": "after"})
    for r in rows:
        ack = set(r.get("ack") or [])
        for i in out[r["id"]]:
            if i["sev"] == WARN and i["code"] in ack:
                i["ok"] = True
        out[r["id"]].sort(key=lambda i: {STOP: 0, EMPTY: 1, WARN: 2}[i["sev"]])
    return {k: v for k, v in out.items() if v}


def needs(issues: list) -> bool:
    """Does this trip still need the dispatcher?"""
    return any(not i.get("ok") for i in issues or [])


def counts(rows: list, issues: dict) -> dict:
    out = {"total": 0, "ready": 0, "need": 0, "empty": 0, "impossible": 0, "cancelled": 0}
    for r in rows:
        if r["status"] == "cancelled":
            out["cancelled"] += 1
            continue
        out["total"] += 1
        if r["status"] == "merged":
            out["ready"] += 1
            continue
        iss = issues.get(r["id"]) or []
        if needs(iss):
            out["need"] += 1
            out["empty"] += any(i["sev"] == EMPTY for i in iss)
            out["impossible"] += any(i["sev"] == STOP for i in iss)
        else:
            out["ready"] += 1
    return out


# ── who could take these trips ──────────────────────────────────────────────
def _fit(mine: list, take: list, place: Callable, turn: float) -> tuple:
    """Can someone whose day is `mine` also do `take`? ('free' | 'tight' | 'busy', facts)"""
    worst = "free"
    facts: dict = {}
    for t in take:
        before = [m for m in mine if end_min(m) <= t["depart_min"]]
        after = [m for m in mine if m["depart_min"] >= end_min(t)]
        clash = [m for m in mine if overlaps(m, t)]
        if clash:
            return "busy", {"other": clash[0]["id"]}
        for a, b in ([(max(before, key=end_min), t)] if before else []) + ([(t, min(after, key=lambda m: m["depart_min"]))] if after else []):
            off = 1 if a.get("site_id") else 0               # as in check()
            go = drive_min((place(a) or {}).get("last"), (place(b) or {}).get("first"), end_min(a) - off)
            gap = b["depart_min"] - end_min(a)
            if gap + off < (go or 0) + turn - off / 2:
                worst = "tight"
                facts = {"other": a["id"] if b is t else b["id"], "gap": round(gap), "need": round((go or 0) + turn)}
    return worst, facts


def _duty(row: dict, rows: list) -> list:
    """The line's trips that are in the same situation (same driver slot empty): one person usually takes the whole line."""
    if not row.get("line_id"):                            # a trip of its own (a work site's sheet, an extra one)
        return [row]
    return [r for r in rows if live(r) and r.get("line_id") == row.get("line_id") and r.get("driver_id") == row.get("driver_id")] or [row]


def suggest(take: list, rows: list, *, day: date, drivers: dict, vehicles: dict, driver_off: Callable, vehicle_off: Callable, pref: Callable,
            place: Callable, settings: dict, fam: Optional[dict] = None, load: Optional[dict] = None, rating: Optional[dict] = None,
            prev_last: Optional[dict] = None, limit: int = 3, need_bus: Optional[bool] = None) -> list:
    """Free drivers for `take` (trips of one line), best first, each with a bus and
    reasons [{code, …}]. Impossible or forbidden people never appear."""
    if not take:
        return []
    fam, load, rating, prev_last = fam or {}, load or {}, rating or {}, prev_last or {}
    turn = float(settings.get("turnaround_min") or 0)
    rest = float(settings.get("rest_hours") or 0) * 60
    longest = float(settings.get("day_hours") or 0) * 60
    ids = {t["id"] for t in take}
    line_id, client_id = take[0].get("line_id"), take[0].get("client_id")
    first = min(take, key=lambda t: t["depart_min"])
    want = max([x for t in take for x in (t.get("expected"), t.get("min_seats")) if x is not None], default=0)
    by_d: dict = {}
    by_v: dict = {}
    for r in rows:
        if live(r) and r["id"] not in ids:
            by_d.setdefault(r.get("driver_id"), []).append(r)
            by_v.setdefault(r.get("vehicle_id"), []).append(r)
    kept = {t.get("vehicle_id") for t in take} - {None}
    bus_now = next(iter(kept)) if len(kept) == 1 and all(t.get("vehicle_id") for t in take) else None
    if need_bus:
        bus_now = None
    over = max(map(end_min, take), default=0)
    loads = [load.get(d, 0) for d in drivers]
    mean = sum(loads) / len(loads) if loads else 0

    def bus_for(d: dict) -> tuple:
        """The bus this driver would use: the line's own, theirs, or the smallest free one that fits."""
        def ok(vid):
            v = vehicles.get(vid)
            return bool(v) and not vehicle_off(vid, day, over) and (v.get("seats") or 0) >= want \
                and _fit(by_v.get(vid, []), take, place, turn)[0] != "busy"
        if bus_now and ok(bus_now):
            return bus_now, "line"
        own = d.get("own_bus") or d.get("usual_vehicle_id")
        if own and ok(own):
            return own, "own"
        frees = [v for v in vehicles.values() if v["id"] not in by_v and ok(v["id"])]
        if frees:
            return min(frees, key=lambda v: (v.get("seats") or 0, str(v["no"])))["id"], "spare"
        return bus_now, "none"

    out = []
    for did, d in drivers.items():
        if driver_off(did, day, over):
            continue
        p = pref(did, line_id, client_id)
        if p and p["kind"] == "never":
            continue
        fit, facts = _fit(by_d.get(did, []), take, place, turn)
        if fit == "busy":
            continue
        why: list = []
        score = 0.0
        mine = by_d.get(did, [])
        if not mine:
            score += 30
            why.append({"code": "free"})
        elif fit == "free":
            score += 18
            why.append({"code": "free_then", "trips": len(mine)})
        else:
            score -= 25
            why.append({"code": "tight", **facts})
        n = (fam.get(line_id) or {}).get(did, 0)
        if n:
            score += 12 + min(n, 20)
            why.append({"code": "knows_line", "times": n})
        if p and p["kind"] == "prefer":
            score += 25
            why.append({"code": "preferred", "note": p.get("note")})
        if p and p["kind"] == "avoid":
            score -= 40
            why.append({"code": "avoid", "note": p.get("note")})
        if did in prev_last and rest and first["depart_min"] - prev_last[did] < rest:
            score -= 30
            why.append({"code": "short_rest", "hours": round((first["depart_min"] - prev_last[did]) / 60, 1)})
        whole = max(end_min(t) for t in [*mine, *take]) - min(t["depart_min"] for t in [*mine, *take])
        most = day_limit(d, longest, float((settings.get("dispatch") or {}).get("soft_hours") or 0) * 60)
        if most and mine and whole > most:
            score -= 32
            why.append({"code": "long_day", "hours": round(whole / 60)})
        home = {"lat": d.get("home_lat"), "lng": d.get("home_lng")} if d.get("home_lat") is not None else None
        km = km_between(home, (place(first) or {}).get("first"))
        if km is not None and not mine:
            score += max(-12.0, 10.0 - km * 0.8)
            if km < 8:
                why.append({"code": "near_home", "km": round(km * 1.35, 1)})
        extra = load.get(did, 0) - mean
        score -= max(-6.0, min(8.0, extra * 0.5))
        if extra <= -3:
            why.append({"code": "fewer_trips", "trips": load.get(did, 0)})
        rt = rating.get(did)
        if rt is not None:
            score += (rt - 80) * 0.35
            if rt >= 90:
                why.append({"code": "rating", "score": round(rt)})
        exp = d.get("licence_expiry")
        if exp and exp < day.isoformat():
            score -= 45
            why.append({"code": "licence_expired", "on": exp})
        vid, how = bus_for(d)
        v = vehicles.get(vid)
        cap = LICENCE_SEATS.get(d.get("licence_type") or "")
        if v and cap and (v.get("seats") or 0) > cap:
            continue
        if how == "own":
            score += 6
            why.append({"code": "own_bus", "vehicle_id": vid})
        elif how == "spare":
            score -= 3
            why.append({"code": "spare_bus", "vehicle_id": vid})
        elif how == "none" and not vid:
            score -= 20
            why.append({"code": "no_bus_free"})
        out.append({"driver_id": did, "vehicle_id": vid, "bus": how, "fit": fit, "score": round(score, 1), "why": why})
    out.sort(key=lambda c: (-c["score"], drivers[c["driver_id"]]["name"]))
    return out[:limit]


def suggest_bus(take: list, rows: list, *, day: date, vehicles: dict, vehicle_off: Callable, place: Callable, settings: dict,
                limit: int = 3) -> list:
    ids = {t["id"] for t in take}
    turn = float(settings.get("turnaround_min") or 0)
    want = max([x for t in take for x in (t.get("expected"), t.get("min_seats")) if x is not None], default=0)
    by_v: dict = {}
    for r in rows:
        if live(r) and r["id"] not in ids and r.get("vehicle_id"):
            by_v.setdefault(r["vehicle_id"], []).append(r)
    out = []
    for vid, v in vehicles.items():
        if vehicle_off(vid, day, max(map(end_min, take), default=0)) or (v.get("seats") or 0) < want:
            continue
        fit, _f = _fit(by_v.get(vid, []), take, place, turn)
        if fit == "busy":
            continue
        out.append({"vehicle_id": vid, "fit": fit, "spare": (v.get("seats") or 0) - want, "used": len(by_v.get(vid, []))})
    out.sort(key=lambda c: (c["fit"] != "free", c["used"] > 0, c["spare"], str(vehicles[c["vehicle_id"]]["no"])))
    return out[:limit]


# ── the optional "fill for me" tool ─────────────────────────────────────────
def _hungarian(cost: list) -> list:
    """Minimum-cost assignment, rows <= columns. Returns the column of each row."""
    n, m = len(cost), len(cost[0]) if cost else 0
    INF = float("inf")
    u, v, p, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv, used = [INF] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            row, ui = cost[i0 - 1], u[i0]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = row[j - 1] - ui - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            p[j0] = p[way[j0]]
            j0 = way[j0]
    out = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


def distribute(rows: list, target: set, **kw) -> list:
    """Proposals [{ids, driver_id, vehicle_id, why, score}] for the trips in
    `target` (not locked). Everyone else keeps what they have."""
    free = [r for r in rows if r["id"] in target and live(r) and not r.get("locked")]
    if not free:
        return []
    ids = {r["id"] for r in free}
    base = [{**r, "driver_id": None, "vehicle_id": None if kw.get("clear_buses") else r.get("vehicle_id")} if r["id"] in ids else r for r in rows]
    kw.pop("clear_buses", None)
    duties: dict = {}
    for r in base:
        if r["id"] in ids:
            duties.setdefault(r.get("line_id") or r["id"], []).append(r)
    keys = sorted(duties, key=lambda k: min(r["depart_min"] for r in duties[k]))
    cands = {k: {c["driver_id"]: c for c in suggest(duties[k], base, limit=10_000, **kw)} for k in keys}
    people = sorted({d for c in cands.values() for d in c})
    done: dict = {}
    if people:
        BIG = 10_000.0
        rows_k = keys[: len(people)] if len(keys) > len(people) else keys
        cost = [[(200.0 - cands[k][p]["score"]) if p in cands[k] else BIG for p in people] for k in rows_k]
        for k, j in zip(rows_k, _hungarian(cost)):
            if j >= 0 and people[j] in cands[k]:
                done[k] = cands[k][people[j]]
    # buses: nobody shares one; then the lines left over go to people who still have room in their day
    out = []
    state = [dict(r) for r in base]
    at_ = {r["id"]: r for r in state}

    def put(k, c):
        for r in duties[k]:
            at_[r["id"]].update(driver_id=c["driver_id"], vehicle_id=c.get("vehicle_id") or at_[r["id"]].get("vehicle_id"))
        out.append({"ids": [r["id"] for r in duties[k]], "line_id": duties[k][0].get("line_id"), "driver_id": c["driver_id"],
                    "vehicle_id": c.get("vehicle_id"), "why": c["why"], "score": c["score"], "fit": c["fit"]})
    for k in sorted(done, key=lambda k: -done[k]["score"]):
        again = next((c for c in suggest([at_[r["id"]] for r in duties[k]], state, limit=10_000, **kw)
                      if c["driver_id"] == done[k]["driver_id"]), None)
        if again:
            put(k, again)
    placed = {tuple(o["ids"]) for o in out}
    for k in keys:
        if tuple(r["id"] for r in duties[k]) in placed:
            continue
        c = suggest([at_[r["id"]] for r in duties[k]], state, limit=1, **kw)
        if c:
            put(k, c[0])
    return out


def rest_edges(rows: list) -> tuple:
    """({driver: last minute}, {driver: first minute}) of a day's planned trips."""
    last: dict = {}
    first: dict = {}
    for r in rows:
        if live(r) and r.get("driver_id"):
            last[r["driver_id"]] = max(last.get(r["driver_id"], -1e9), end_min(r))
            first[r["driver_id"]] = min(first.get(r["driver_id"], 1e9), r["depart_min"])
    return last, first


__all__ = ["check", "suggest", "suggest_bus", "distribute", "counts", "needs", "drive_min", "km_between", "timedelta"]
