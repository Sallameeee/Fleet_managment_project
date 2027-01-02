"""The independent check of a plan.

On purpose this file imports nothing from the rest of the package and repeats what
it needs (the drive estimate, the trip times): if the solver misunderstands a rule,
the same mistake must not be able to hide here. It reads the raw input and the
finished plan, both as plain dicts, and works everything out again.

check(day, plan) -> {"ok": bool, "problems": [...], "notes": [...]}
  problems  a rule is broken; the plan must not be used as it is
  notes     true and worth saying, but a person may accept it: a long day, a trip a
            person locked outside the driver's hours, a far hand-over
Each entry: {"code", "driver", "bus", "trips", "facts", "ar", "en"}.
"""

from __future__ import annotations

from math import hypot

DEFAULTS = {"arrive_before_min": 30, "arrive_early_max": 20, "leave_after_max": 30, "turnaround_min": 3, "margin_min": 0, "handover_min": 15,
            "handover_far_km": 5, "soft_length_min": 840, "hard_length_min": 960, "rest_min": 480, "car_max_riders": 2, "car_driver_max_riders": 0, "vehicle_max_riders": 9,
            "arrival_after_end_min": 60, "board_min": 4, "drop_min": 3, "board_max_riders": 4, "drive_factor": 1.0}
TOL = 0.02                              # rounding of decimals, in minutes

TEXT = {
    "unknown_trip": ("رحلة في الخطة غير موجودة في البيانات", "the plan has a trip that is not in the input"),
    "unknown_driver": ("سائق في الخطة غير موجود في البيانات", "the plan has a driver who is not in the input"),
    "trip_twice": ("الرحلة معطاة مرتين", "the trip is given twice"),
    "trip_lost": ("الرحلة لا تظهر في الخطة، لا مغطاة ولا غير مغطاة", "the trip is nowhere in the plan, neither given nor left open"),
    "reserved_given": ("الرحلة من منطقة محجوزة لشخص آخر", "the trip is in a zone reserved to someone else"),
    "driver_absent": ("السائق غائب", "the driver is absent"),
    "no_vehicle": ("السائق ليس معه باص", "the driver has no bus"),
    "bus_out": ("الباص في الصيانة وقت الرحلة", "the bus is out of service at that time"),
    "wrong_bus": ("الباص المكتوب ليس باص هذا السائق", "the bus written is not this driver's bus"),
    "needs_bus": ("عدد الركاب يحتاج باصًا، والسائق معه سيارة", "the riders need a bus and the driver has a car"),
    "too_many": ("عدد الركاب أكبر من المقاعد", "more riders than seats"),
    "start_window": ("موعد التحرك خارج الموعد المسموح للرحلة", "the start is outside the time allowed for the trip"),
    "before_hours": ("الرحلة قبل ساعات السائق", "the trip is before the driver's hours"),
    "after_hours": ("الرحلة بعد ساعات السائق", "the trip is after the driver's hours"),
    "only_given": ("ساعات السائق غير مكتوبة، ولم يختره أحد لهذه الرحلة", "the driver has no hours written and nobody chose him for this trip"),
    "wrong_window": ("الرحلة في فترة عمل غير موجودة", "the trip is in a working period that does not exist"),
    "same_hour": ("مجموعتان في الساعة نفسها من الموقع نفسه مع سائق واحد", "two groups of the same hour and the same site with one driver"),
    "not_his_area": ("مكتوب في صفحة السائق أنه لا يذهب إلى هذه المنطقة", "it is written on the driver's page that he does not go to this area"),
    "two_places": ("السائق في مكانين في وقت واحد", "the driver is in two places at once"),
    "cannot_reach": ("السائق لا يلحق بداية الرحلة", "the driver cannot reach the start in time"),
    "not_free_yet": ("السائق لم ينته بعد من عمله السابق", "the driver is not free yet from the work before this plan"),
    "too_long": ("مدة العمل أطول من الحد الأقصى", "the duty is longer than the limit"),
    "short_rest": ("الراحة بين فترتي العمل أقل من المطلوب", "too little rest between two duties"),
    "bus_two_places": ("باص واحد مع سائقين في وقت واحد", "one bus is with two drivers at once"),
    "bus_handover": ("الوقت لا يكفي لتسليم الباص", "too little time to hand the bus over"),
    "lock_moved": ("تغيرت رحلة ثبتها شخص", "a trip that a person locked was changed"),
    "wrong_times": ("الأوقات المكتوبة لا تطابق مدة الرحلة", "the times written do not match the length of the trip"),
    "outside_two": ("سيارة خارجية في مكانين في وقت واحد", "a vehicle from outside is in two places at once"),
    "outside_reach": ("سيارة خارجية لا تلحق بداية الرحلة", "a vehicle from outside cannot reach the start in time"),
    "outside_long": ("يوم سيارة خارجية أطول من الحد الأقصى", "the day of a vehicle from outside is longer than the limit"),
    "outside_size": ("عدد الركاب لا يناسب السيارة الخارجية", "the riders do not fit the vehicle from outside"),
    "outside_missing": ("رحلة بلا سائق ولا تظهر في أي سيارة خارجية", "a trip has no driver and is in no vehicle from outside"),
    "wrong_count": ("العدد المكتوب في الملخص غير صحيح", "a number in the summary is wrong"),
    "long_day": ("يوم العمل أطول من المدة المفضلة", "the duty is longer than preferred"),
    "handover_far": ("مكان تسليم الباص بعيد عن بداية السائق التالي", "the bus is handed over far from where the next driver starts"),
}
A_PERSON_MAY = {"start_window", "before_hours", "after_hours", "same_hour", "not_his_area"}       # a locked trip may break these


def _speed(minute: float) -> float:
    h = (minute % 1440) / 60
    if 7.5 <= h < 10.5 or 14.5 <= h < 19.5:
        return 36.0
    return 46.0 if 6 <= h < 23 else 58.0


class _Roads:
    def __init__(self, day: dict, factor: float):
        self.factor, self.xy, self.rows = factor, {}, {}
        for p in [*day.get("sites", []), *day.get("zones", [])]:
            if p.get("lat") is not None:
                self.xy[p["id"]] = (p["lat"], p["lng"])
        for r in day.get("travel") or []:
            self.rows[r["from"], r["to"]] = r

    def km(self, a: str, b: str) -> float:
        if a == b:
            return 0.0
        r = self.rows.get((a, b))
        if r and r.get("km") is not None:
            return r["km"]
        if a in self.xy and b in self.xy:
            return 1.35 * hypot(111 * (self.xy[a][0] - self.xy[b][0]), 96 * (self.xy[a][1] - self.xy[b][1]))
        return r["minutes"] * 46 / 60 if r else float("inf")

    def go(self, a: str, b: str, at: float) -> float:
        if a == b:
            return 0.0
        r = self.rows.get((a, b))
        if not r:
            return self.km(a, b) / _speed(at) * 60 * self.factor
        for f, t, m in r.get("by_time") or []:
            if f <= at % 1440 < t:
                return m * self.factor
        return r["minutes"] * self.factor

    def changes(self, pairs: list) -> list:
        out = {0.0}
        for p in pairs:
            r = self.rows.get(p)
            for x in ([y % 1440 for f, t, _m in r.get("by_time") or [] for y in (f, t)] if r else (360, 450, 630, 870, 1170, 1380)):
                out.add(float(x))
        return sorted(out)


def _facts(roads: _Roads, s: dict, t: dict) -> dict:
    """What the raw trip means: where it starts and ends, how long it takes, when it may start."""
    zs = sorted(t["zones"], key=lambda z: (-roads.km(z, t["site"]), z))
    path = [*zs, t["site"]] if t["direction"] == "in" else [t["site"], *zs[::-1]]
    legs = list(zip(path, path[1:]))
    people = min(t["riders"], s["board_max_riders"]) * (s["board_min"] if t["direction"] == "in" else s["drop_min"])

    def allowed(length: float) -> tuple:
        if t.get("earliest_start") is not None:
            return t["earliest_start"], t["latest_start"]
        if t["direction"] == "out":
            return t["shift_min"], t["shift_min"] + s["leave_after_max"]
        latest = t["shift_min"] - s["arrive_before_min"] - length
        return latest - s["arrive_early_max"], latest
    if t.get("duration_min") is not None:
        length = t["duration_min"]
    else:
        cuts = roads.changes(legs)
        for drive in sorted({sum(roads.go(a, b, c) for a, b in legs) for c in cuts}):
            length = drive + people
            lo, hi = allowed(length)
            when = [lo] + [c + 1440 * k for k in range(-2, 4) for c in cuts if lo < c + 1440 * k <= hi]
            if all(sum(roads.go(a, b, w) for a, b in legs) <= drive + 1e-9 for w in when):
                break
    lo, hi = allowed(length)
    return {"from": path[0], "to": path[-1], "length": length, "lo": lo, "hi": hi}


def check(day: dict, plan: dict) -> dict:
    s = {**DEFAULTS, **{k: v for k, v in (day.get("settings") or {}).items() if k in DEFAULTS}}
    roads = _Roads(day, s["drive_factor"])
    trips = {t["id"]: t for t in day.get("trips", [])}
    drivers = {d["id"]: d for d in day.get("drivers", [])}
    buses = {b["id"]: b for b in day.get("buses", [])}
    zones = {z["id"]: z for z in day.get("zones", [])}
    locks = {k["trip"]: k for k in day.get("locks") or []}
    held = {t for t, k in locks.items() if k.get("driver")}
    waits = {t for t, k in locks.items() if k.get("open")}
    outside = {t for t, k in locks.items() if not k.get("driver")} - waits
    other = {i for i, t in trips.items() if t.get("other")}       # not this plan's trips: they only keep their driver busy
    reserved = {i for i, t in trips.items() if any(zones[z].get("reserved") for z in t["zones"])}
    never = {(a["driver"], a["zone"]) for a in day.get("areas") or [] if a.get("set") == "never"}
    problems: list = []
    notes: list = []

    def say(code: str, *, driver=None, bus=None, ids=(), note=False, **facts) -> None:
        ar, en = TEXT[code]
        ids = [i for i in ids if i]
        if code in A_PERSON_MAY and ids and all(i in held for i in ids):
            note = True
        (notes if note else problems).append({"code": code, "driver": driver, "bus": bus, "trips": ids, "locked": bool(ids) and all(i in held for i in ids),
                                              "facts": {k: round(v, 1) if isinstance(v, float) else v for k, v in facts.items()}, "ar": ar, "en": en})

    f = {i: _facts(roads, s, t) for i, t in trips.items()}
    seen: dict = {}
    work: dict = {}                                       # (driver, window) -> [(start, trip)]
    for duty in plan.get("duties", []):
        did = duty.get("driver")
        d = drivers.get(did)
        for x in duty.get("trips", []):
            tid, start = x["trip"], x["start_min"]
            t = trips.get(tid)
            if t is None:
                say("unknown_trip", driver=did, ids=[tid])
                continue
            if tid in seen:
                say("trip_twice", driver=did, ids=[tid], other=seen[tid])
            seen[tid] = did
            if d is None:
                say("unknown_driver", driver=did, ids=[tid])
                continue
            if tid in reserved:
                say("reserved_given", driver=did, ids=[tid])
            if x.get("end_min") is not None and not -TOL <= x["end_min"] - start - f[tid]["length"] < 1 + TOL:
                say("wrong_times", driver=did, ids=[tid], written=x["end_min"] - start, real=f[tid]["length"])
            work.setdefault((did, duty.get("window", 0)), []).append((start, tid))

            if d.get("absent") or any((b is None or start < b) and (a is None or start + f[tid]["length"] > a) for a, b in d.get("away") or []):
                say("driver_absent", driver=did, ids=[tid])
            if d.get("only_given") and tid not in held:
                say("only_given", driver=did, ids=[tid])
            bus = buses.get(d.get("bus"))
            if bus is None and not d.get("car_only"):
                say("no_vehicle", driver=did, ids=[tid])
            if duty.get("bus") != d.get("bus"):
                say("wrong_bus", driver=did, bus=duty.get("bus"), ids=[tid], own=d.get("bus"))
            if any((did, z) in never for z in t["zones"]):
                say("not_his_area", driver=did, ids=[tid])
            if d.get("car_only") and t["riders"] > max(s["car_max_riders"], s["car_driver_max_riders"]):
                say("needs_bus", driver=did, ids=[tid], riders=t["riders"])
            seats = min([s["vehicle_max_riders"], *([bus["seats"]] if bus and bus.get("seats") is not None else [])])
            if t["riders"] > seats:
                say("too_many", driver=did, bus=d.get("bus"), ids=[tid], riders=t["riders"], seats=seats)
            for a, b in (bus or {}).get("out") or []:
                if (b is None or start < b) and (a is None or start + f[tid]["length"] > a):
                    say("bus_out", driver=did, bus=bus["id"], ids=[tid])
            if not f[tid]["lo"] - 1 < start < f[tid]["hi"] + TOL:
                say("start_window", driver=did, ids=[tid], start=start, earliest=f[tid]["lo"], latest=f[tid]["hi"],
                    minutes=start - f[tid]["hi"] if start > f[tid]["hi"] else start - f[tid]["lo"])

    for tid, k in locks.items():
        if k.get("driver") and tid not in reserved:
            if seen.get(tid) != k["driver"]:
                say("lock_moved", driver=k["driver"], ids=[tid], now=seen.get(tid))
            elif k.get("start_min") is not None and any(abs(st - k["start_min"]) > 1 for w in work.values() for st, i in w if i == tid):
                say("lock_moved", driver=k["driver"], ids=[tid], start=k["start_min"])
        elif not k.get("driver") and tid in seen:
            say("lock_moved", driver=seen[tid], ids=[tid], now=seen[tid])

    if "uncovered" in plan:
        listed = [u["trip"] for u in plan["uncovered"]] + list(plan.get("reserved", [])) + list(plan.get("outside", []))
        for tid in trips:
            if tid not in seen and tid not in listed and tid not in other:
                say("trip_lost", ids=[tid])
        for tid in listed:
            if tid in seen:
                say("trip_twice", driver=seen[tid], ids=[tid], other="listed as not covered")
        n = plan.get("summary") or {}
        real = {"trips": len(set(trips) - reserved - outside - other), "covered": len(set(seen) - other), "uncovered": len(plan["uncovered"]), "reserved": len(reserved)}
        for k, v in real.items():
            if k in n and n[k] != v:
                say("wrong_count", what=k, written=n[k], real=v)

    # the vehicles from outside: one person drives each of them, so its day is worked out like a driver's
    if "vehicles" in (plan.get("external") or {}):
        inside: set = set()
        for n, v in enumerate(plan["external"]["vehicles"], 1):
            rows = sorted((x["start_min"], x["trip"]) for x in v["trips"])
            for start, tid in rows:
                if tid not in trips:
                    say("unknown_trip", ids=[tid], vehicle=n)
                    continue
                if tid in seen or tid in inside:
                    say("trip_twice", ids=[tid], vehicle=n)
                if tid in reserved:
                    say("reserved_given", ids=[tid], vehicle=n)
                inside.add(tid)
                if trips[tid]["riders"] > (s["car_max_riders"] if v.get("kind") == "car" else s["vehicle_max_riders"]):
                    say("outside_size", ids=[tid], vehicle=n, riders=trips[tid]["riders"])
                if not f[tid]["lo"] - 1 < start < f[tid]["hi"] + TOL:
                    say("start_window", ids=[tid], vehicle=n, start=start, earliest=f[tid]["lo"], latest=f[tid]["hi"])
            rows = [x for x in rows if x[1] in trips]
            for (s1, i1), (s2, i2) in zip(rows, rows[1:]):
                over = s1 + f[i1]["length"]
                need = roads.go(f[i1]["to"], f[i2]["from"], over) + s["turnaround_min"] + s["margin_min"]
                if s2 < over - TOL:
                    say("outside_two", ids=[i1, i2], vehicle=n, ends=over, next_start=s2)
                elif s2 < over + need - TOL:
                    say("outside_reach", ids=[i1, i2], vehicle=n, has=s2 - over, needs=need)
            length = max((st + f[i]["length"] for st, i in rows), default=0) - min((st for st, _i in rows), default=0)
            if s["hard_length_min"] is not None and length > s["hard_length_min"] + 1:
                say("outside_long", ids=[i for _s, i in rows], vehicle=n, hours=length / 60, limit=s["hard_length_min"] / 60)
        for tid in sorted(({u["trip"] for u in plan.get("uncovered") or []} | outside) - inside - reserved - other):
            if tid in trips:
                say("outside_missing", ids=[tid])

    # nobody has two groups of one hour: the same site, the same way, the same shift hour
    group: dict = {}
    for (did, _w), rows in work.items():
        for _start, tid in rows:
            t = trips[tid]
            group.setdefault((did, t["site"], t["direction"], t["shift_min"]), []).append(tid)
    for (did, _site, way, shift), ids in group.items():
        if len(ids) > 1:
            say("same_hour", driver=did, ids=ids, shift=shift, direction=way)

    # each duty: hours, order, reach, length
    spans: dict = {}
    for (did, w), rows in work.items():
        d = drivers[did]
        rows.sort()
        wins = d.get("windows") or []
        if not isinstance(w, int) or not 0 <= w < len(wins):
            say("wrong_window", driver=did, ids=[i for _s, i in rows], window=w)
            continue
        win = wins[w]
        a, b = win["from_shift"], win["to_shift"]
        a = a[0] if isinstance(a, (list, tuple)) else a
        b = b[1] if isinstance(b, (list, tuple)) else b
        for _st, i in rows:
            sh, late = trips[i]["shift_min"], 0 if win.get("end_exact") or trips[i]["direction"] == "out" else s["arrival_after_end_min"]
            # a day driver's first hour is that of his first arrival: a morning departure may be one hour before it
            if sh < a - (60 if trips[i]["direction"] == "out" and sh < 720 and not win.get("running") else 0):
                say("before_hours", driver=did, ids=[i], shift=sh, starts=a)
            if sh > b + late:
                say("after_hours", driver=did, ids=[i], shift=sh, ends=b)
        run = win.get("running")
        begin = rows[0][0]
        worked = 0.0
        if run:
            begin, worked = run["free_from"], run["worked_min"]
            first, need = rows[0][1], 0.0
            if run.get("place") and run["place"] != f[first]["from"]:
                need = roads.go(run["place"], f[first]["from"], begin) + s["margin_min"]
            elif run.get("lat") is not None:
                roads.xy["*"] = (run["lat"], run["lng"])
                need = roads.go("*", f[first]["from"], begin) + s["margin_min"]
            if rows[0][0] < begin + need - TOL:
                say("not_free_yet", driver=did, ids=[first], start=rows[0][0], free=begin + need)
        for (s1, i1), (s2, i2) in zip(rows, rows[1:]):
            over = s1 + f[i1]["length"]
            drive = roads.go(f[i1]["to"], f[i2]["from"], over)
            need = drive + s["turnaround_min"] + s["margin_min"]
            if s2 < over - TOL:
                say("two_places", driver=did, ids=[i1, i2], ends=over, next_start=s2)
            elif s2 < over + need - TOL:
                say("cannot_reach", driver=did, ids=[i1, i2], has=s2 - over, needs=need, short=over + need - s2)
        end = max(st + f[i]["length"] for st, i in rows)
        length = end - begin + worked
        ids = [i for _s, i in rows]
        if s["hard_length_min"] is not None and length > s["hard_length_min"] + 1:
            say("too_long", driver=did, ids=ids, hours=length / 60, limit=s["hard_length_min"] / 60)
        elif length > s["soft_length_min"] + TOL:
            say("long_day", driver=did, ids=ids, note=True, hours=length / 60, limit=s["soft_length_min"] / 60)
        spans[did, w] = (rows[0][0], end, rows[0][1], rows[-1][1])

    for did, d in drivers.items():
        mine = sorted((spans[k], k[1]) for k in spans if k[0] == did)
        was = d.get("last_duty_end")
        if mine and was is not None and not (d["windows"][mine[0][1]].get("running")) and mine[0][0][0] < was + s["rest_min"] - TOL:
            say("short_rest", driver=did, ids=[mine[0][0][2]], hours=(mine[0][0][0] - was) / 60, needs=s["rest_min"] / 60)
        for (x, _w1), (y, _w2) in zip(mine, mine[1:]):
            if y[0] < x[1] - TOL:
                say("two_places", driver=did, ids=[x[3], y[2]], ends=x[1], next_start=y[0])
            elif y[0] < x[1] + s["rest_min"] - TOL:
                say("short_rest", driver=did, ids=[x[3], y[2]], hours=(y[0] - x[1]) / 60, needs=s["rest_min"] / 60)

    by_bus: dict = {}
    for (did, _w), span in spans.items():
        if drivers[did].get("bus"):
            by_bus.setdefault(drivers[did]["bus"], []).append((span, did))
    for bus, rows in by_bus.items():
        rows.sort()
        for (x, d1), (y, d2) in zip(rows, rows[1:]):
            if d1 == d2:
                continue
            p, q = f[x[3]]["to"], f[y[2]]["from"]
            need = s["handover_min"] + roads.go(p, q, x[1] + s["handover_min"])
            if y[0] < x[1] - TOL:
                say("bus_two_places", driver=d2, bus=bus, ids=[x[3], y[2]], other=d1, ends=x[1], next_start=y[0])
            elif y[0] < x[1] + need - TOL:
                say("bus_handover", driver=d2, bus=bus, ids=[x[3], y[2]], other=d1, has=y[0] - x[1], needs=need)
            elif roads.km(p, q) > s["handover_far_km"]:
                say("handover_far", driver=d2, bus=bus, ids=[x[3], y[2]], note=True, other=d1, km=roads.km(p, q), minutes=y[0] - x[1])
    return {"ok": not problems, "problems": problems, "notes": notes}
