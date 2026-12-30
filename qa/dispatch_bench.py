"""Proves the dispatch engine on a real day.

    python qa/dispatch_bench.py <data folder> [--out <folder>] [--only day,factors,changes,…] [--effort 1.0] [--limit 150]

The data belongs to a client and stays outside the repo. The folder holds
  *-reference.json            sites, zones, drivers, trips
  *-actual-assignments.json   what the company really assigned, reserved zones, guessed hours, overnight areas
  engine-bench.json           (here or in --out) which site to run, the far zones, and how the company spells each zone
Everything this script prints about real people also goes only to --out.

Sections: day (the result and five printed days), factors (slower traffic), changes (a driver drops out, another is late),
break (plans broken on purpose), company (the checker on the company's own plan), yesterday, fair, scale (both sites, 200 invented drivers)."""

from __future__ import annotations

import argparse
import copy
import glob
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fleet-management"))
import dispatch_engine as de                                              # noqa: E402
from dispatch_engine.board import Board                                   # noqa: E402
from dispatch_engine.travel import along                                  # noqa: E402
from dispatch_engine.words import clock                                   # noqa: E402

LOG = None


def say(*a) -> None:
    text = " ".join(str(x) for x in a)
    print(text, flush=True)
    if LOG:
        LOG.write(text + "\n")
        LOG.flush()


def head(text: str) -> None:
    say("\n" + "═" * 100 + "\n" + text + "\n" + "═" * 100)


# ── the real day as input ───────────────────────────────────────────────────
def read(folder: str, out: str) -> dict:
    def one(pattern: str, *places: str) -> dict:
        for p in places:
            got = sorted(glob.glob(os.path.join(p, pattern)))
            if got:
                with open(got[0], encoding="utf-8") as f:
                    return json.load(f)
        raise SystemExit(f"no {pattern} in {' or '.join(places)}")
    return {"ref": one("*-reference.json", folder), "act": one("*-actual-assignments.json", folder), "cfg": one("engine-bench.json", folder, out)}


def site_part(data: dict, name: str, sid: str, reserve: bool = True) -> tuple:
    site = data["ref"]["sites"][name]
    held = set(data["act"]["reserved_zones"].get(name, [])) if reserve else set()
    ids = {z["name"]: f"{sid}z{i + 1:02d}" for i, z in enumerate(site["zones"])}
    zones = [{"id": ids[z["name"]], "name": z["name"], "lat": z["approx_centre"][0], "lng": z["approx_centre"][1], "far": z["name"] in data["cfg"]["far_zones"],
              "reserved": z["name"] in held} for z in site["zones"]]
    trips = []
    for e in site["expected"]:
        m = e["shift_hour"] * 60
        if e["direction"] == "out" and e["plan_day"] == "sheet day" and e["shift_hour"] < 3:
            m += 1440                                      # after midnight, still this plan day
        for c in range(e["trips"]):
            n = e["riders"] // e["trips"] + (c < e["riders"] % e["trips"])
            trips.append({"id": f"{e['direction']}-{m:04d}-{'+'.join(ids[z] for z in e['zones'])}-{c + 1}", "site": sid, "direction": e["direction"],
                          "zones": [ids[z] for z in e["zones"]], "shift_min": m, "riders": n, "name": "+".join(e["zones"])})
    at = site["approx_location"]
    return {"id": sid, "name": site["name_ar"], "lat": at[0], "lng": at[1]}, zones, trips


def real_day(data: dict, **settings) -> dict:
    site, zones, trips = site_part(data, data["cfg"]["site"], "s1")
    buses: dict = {}
    drivers = []
    for i, d in enumerate(data["ref"]["drivers"]):
        buses.setdefault(d["bus_no"], {"id": f"b{d['bus_no']}", "name": d["bus_no"]})
        a, b = d["work_from_min"], d["work_to_min"]
        if a is None:
            g = data["act"]["hours_guess_for_drivers_without_hours"][d["name"]]
            a, b = g["first_shift_hour"] * 60, g["last_shift_hour"] * 60
        at = data["act"]["overnight_areas_approx"].get(d["sleeps_in"] or "")
        # last night's drivers: at 03:00 they are taken to be at the site, on duty since their usual start
        drivers.append({"id": f"d{i + 1:02d}", "name": d["name"], "bus": f"b{d['bus_no']}", "car_only": d["car_only"],
                        "home": {"lat": at[0], "lng": at[1], "name": d["sleeps_in"]} if at else None, "windows": de.windows_for_day(a, b, place="s1")})
    return {"sites": [site], "zones": zones, "drivers": drivers, "buses": list(buses.values()), "trips": trips, "settings": settings}


# ── reading a plan ──────────────────────────────────────────────────────────
def morning(t: dict) -> bool:
    return t["direction"] == "out" and t["shift_min"] < 540


def line(day: dict, plan: de.DayPlan) -> dict:
    trip = {t["id"]: t for t in day["trips"]}
    got = [x.trip for d in plan.duties for x in d.trips]
    home = {d["id"]: d["home"] for d in day["drivers"]}
    b = Board(de.DayInput.from_json(day))
    km = [b.tr.km(f"home:{d.driver}", b.o[b.at[d.trips[0].trip]]) for d in plan.duties if home[d.driver] and d.leave_home_min is not None]
    back = [b.tr.km(b.d[b.at[d.trips[-1].trip]], f"home:{d.driver}") for d in plan.duties if home[d.driver] and d.back_home_min is not None]
    s = plan.summary
    return {"covered": s["covered"], "daytime": sum(not morning(trip[t]) for t in got), "of": s["trips"], "violations": len(plan.check["problems"]),
            "empty_km": s["empty_km"], "trip_km": s["trip_km"], "waiting_h": round(s["waiting_min"] / 60, 1), "longest_h": round(s["longest_day_min"] / 60, 1),
            "over_soft": s["days_over_soft"], "over_soft_h": round(sum(max(0, d.length_min - 840) for d in plan.duties) / 60, 1),
            "home_first_km": round(sum(km) / max(1, len(km)), 1), "home_last_km": round(sum(back) / max(1, len(back)), 1),
            "external": f"{s['external_buses']}+{s['external_cars']} (at least {plan.external['at_least']})", "with_delay": s["suggested_with_delay"],
            "seconds": plan.solver["seconds"], "reproducible": plan.solver["reproducible"], "stages": plan.solver["covered_after"]}


def print_duty(day: dict, d: de.result.Duty) -> None:
    trip = {t["id"]: t for t in day["trips"]}
    who = next(x for x in day["drivers"] if x["id"] == d.driver)
    ar = lambda m: clock(m)[0]                                            # noqa: E731
    say(f"\n■ {who['name']} — باص {d.bus[1:]} — المبيت: {(who['home'] or {}).get('name', 'غير معروف')} — ورديات {who['windows'][d.window]['from_shift']} إلى {who['windows'][d.window]['to_shift']}")
    say(f"  من {ar(d.start_min)} إلى {ar(d.end_min)}، طول اليوم {d.length_min / 60:.1f} س، {len(d.trips)} رحلات، فارغ {d.empty_km:.0f} كم، انتظار {d.waiting_min} د، أطول مدة بلا راحة {d.longest_stretch_min / 60:.1f} س"
        + (f"، يخرج {ar(d.leave_home_min)}" if d.leave_home_min is not None else "") + (f"، يعود {ar(d.back_home_min)}" if d.back_home_min is not None else ""))
    for x in d.trips:
        t = trip[x.trip]
        say(f"   {ar(x.start_min):>9} → {ar(x.end_min):>9}  {'وصول' if t['direction'] == 'in' else 'انصراف'} {ar(t['shift_min'])[:-2].removesuffix(':٠٠')}{ar(t['shift_min'])[-1]}  {t['name']} ({t['riders']})"
            f"  | فارغ {x.drive_min} د، انتظار {x.wait_min} د، احتياطي {'—' if x.spare_min is None else x.spare_min} د | {x.why['ar']}")


def plan_for(day: dict, out: str, name: str) -> de.DayPlan:
    p = de.plan_day(day)
    with open(os.path.join(out, f"{name}.json"), "w", encoding="utf-8") as f:
        json.dump({"day": day, "plan": p.to_json()}, f, ensure_ascii=False, indent=1)
    return p


def last_plan(day: dict, out: str, name: str) -> tuple:
    path = os.path.join(out, f"{name}.json")
    if not os.path.exists(path):
        p = plan_for(day, out, name)
        return day, p.to_json()
    with open(path, encoding="utf-8") as f:
        x = json.load(f)
    return x["day"], x["plan"]


# ── the sections ────────────────────────────────────────────────────────────
def day_section(data: dict, o) -> None:
    head("THE REAL DAY")
    day = real_day(data, time_limit_s=o.limit, effort=o.effort)
    res = {z["id"] for z in day["zones"] if z["reserved"]}
    act = [t for t in day["trips"] if not res & set(t["zones"])]
    say(f"trips {len(day['trips'])}, without the reserved zones {len(act)}, of them from 07:00 to 02:59 {sum(not morning(t) for t in act)}, drivers {len(day['drivers'])}")
    p = plan_for(day, o.out, "day")
    for k, v in line(day, p).items():
        say(f"  {k:15} {v}")
    say("  warnings:", {c: sum(w["code"] == c for w in p.warnings) for c in sorted({w["code"] for w in p.warnings})}, " notes of the checker:",
        {c: sum(w["code"] == c for w in p.check["notes"]) for c in sorted({w["code"] for w in p.check["notes"]})})
    again = de.plan_day(day)
    say("  same plan when run again:", [d["trips"] for d in again.to_json()["duties"]] == [d["trips"] for d in p.to_json()["duties"]])
    say("  the shape of the days: ", shape(Board(de.DayInput.from_json(day)), p.to_json()["duties"]))
    x = company_day(data)
    say("  the company's, same count:", shape(x["board"], x["duties"]))
    shared = [b for b in sorted({d["bus"] for d in day["drivers"]}) if sum(x["bus"] == b for x in day["drivers"]) > 1]
    pick = [d for d in p.duties if d.bus == sorted(shared)[0]]
    night = next(x for x in day["drivers"] if len(x["windows"]) > 1 and x["bus"] not in shared)
    pick += [d for d in p.duties if d.driver == night["id"]]
    rest = [d for d in p.duties if d.bus not in shared and len(day["drivers"][int(d.driver[1:]) - 1]["windows"]) == 1]
    pick += sorted(rest, key=lambda d: -len(d.trips))[:2]
    for d in sorted(pick, key=lambda d: (d.bus, d.start_min)):
        print_duty(day, d)
    for w in p.warnings:
        say("  !", w["ar"])
    if o.all_days:
        for d in p.duties:
            if d not in pick:
                print_duty(day, d)
    say("\nleft open, with the reason:")
    for u in p.uncovered[:: max(1, len(p.uncovered) // 12)]:
        t = next(t for t in day["trips"] if t["id"] == u.trip)
        say("  ", t["direction"], clock(t["shift_min"])[1], t["name"], "—", u.why["ar"])


def on_the_road(day: dict, plan: dict, f: float) -> dict:
    """Every driver keeps his order of trips and leaves at the time written, or as soon as he gets there."""
    b = Board(de.DayInput.from_json({**day, "settings": {**day["settings"], "drive_factor": f, "margin_min": 0}}))
    out = {"on time": 0, "1-10 min late": 0, "11-30": 0, "more": 0, "riders arrive after the shift began": 0}
    for d in plan["duties"]:
        free = last = None
        for x in d["trips"]:
            i = b.at[x["trip"]]
            t = x["start_min"] if free is None else max(x["start_min"], free + b.tr.minutes(b.d[last], b.o[i], free) + b.st.turnaround_min)
            people = min(b.trips[i].riders, b.st.board_max_riders) * (b.st.board_min if b.trips[i].direction == "in" else b.st.drop_min)
            free, last = t + along(b.tr, b.places[i], t) + people, i
            shift = b.trips[i].shift_min
            late = free - (shift - b.st.arrive_before_min) if b.trips[i].direction == "in" else t - (shift + b.st.leave_after_max)
            out["on time" if late <= 0.5 else "1-10 min late" if late <= 10 else "11-30" if late <= 30 else "more"] += 1
            out["riders arrive after the shift began"] += b.trips[i].direction == "in" and free > shift
    return out


def factors_section(data: dict, o) -> None:
    head("SLOWER TRAFFIC")
    rows = {}
    for f in (1.0, 1.1, 1.2):
        day = real_day(data, time_limit_s=o.limit, effort=o.effort, drive_factor=f)
        rows[f] = line(day, plan_for(day, o.out, f"factor-{f}"))
        say(f, rows[f])
    day = real_day(data, time_limit_s=o.limit, effort=o.effort, margin_min=5)
    say("1.0 with a margin of 5 minutes before every trip:", line(day, plan_for(day, o.out, "margin-5")))
    say("\nthe same plans on the road, when the traffic is slower than the plan thought:")
    for name in ("factor-1.0", "margin-5", "factor-1.1"):
        day, plan = last_plan(None, o.out, name)
        for f in (1.0, 1.1, 1.2, 1.3):
            say(f"  {name:10} driven at {f}:", on_the_road(day, plan, f))


def show_change(day: dict, c: de.Change, seconds: float) -> None:
    trip = {t.id: t for t in (*de.DayInput.from_json(day).trips, *c.day.trips)}
    name = {d["id"]: d["name"] for d in day["drivers"]}
    say(f"  {seconds:.1f} s, status {c.status},", c.summary)
    for m in c.moves:
        t = trip[m["trip"]]
        a, z = m["from"], m["to"]
        say(f"   {m['kind']:7} {t.direction} {clock(t.shift_min)[1]:>8} {t.name}: {name[a['driver']] + ' ' + clock(a['start_min'])[1] if a else '—'} → "
            f"{name[z['driver']] + ' ' + clock(z['start_min'])[1] if z else m['kind']} | {m['ar']}"
            + (f" ← اقتراح: {m['suggestion']['why']['ar']}" if m.get("suggestion") else ""))
    for w in c.warnings:
        say("   !", w["ar"])


def changes_section(data: dict, o) -> None:
    head("CHANGES DURING THE DAY (the difference only)")
    day, plan = last_plan(None, o.out, "day")
    busy = max((d for d in plan["duties"] if d["start_min"] > 360 and d["leave_home_min"] is not None), key=lambda d: (len(d["trips"]), d["driver"]))
    say(f"\n1) 6:00 AM, this driver excuses himself: {busy['driver']} with {len(busy['trips'])} trips")
    t = time.time()
    c = de.replan(day, plan, {"kind": "driver_absent", "driver": busy["driver"]}, 360)
    show_change(day, c, time.time() - t)
    fresh = de.plan_day({**day, "drivers": [{**d, "absent": d["id"] == busy["driver"]} for d in day["drivers"]]})
    old = {x["trip"]: d["driver"] for d in plan["duties"] for x in d["trips"]}
    moved = sum(old.get(x.trip) not in (None, d.driver, busy["driver"]) for d in fresh.duties for x in d.trips)
    say(f"   for comparison, a whole new plan without him covers {fresh.summary['covered']} and gives {moved} trips of other drivers to someone else")
    p2 = c.plan.to_json()
    # the driver with the least room before one of his next trips, while he is on the road
    late, x = min(((d, n) for d in p2["duties"] if d["window"] == 0 and 360 < d["start_min"] < 540 for n in range(2, len(d["trips"]))),
                  key=lambda v: (v[0]["trips"][v[1]]["spare_min"] + v[0]["trips"][v[1] - 1]["wait_min"], v[0]["driver"], v[1]))
    now = late["trips"][x - 1]["start_min"] + 5
    say(f"\n2) {clock(now)[1]}, {late['driver']} is on the road and says he is 25 minutes late")
    t = time.time()
    c2 = de.replan(c.day, p2, {"kind": "driver_late", "driver": late["driver"], "minutes": 25}, now)
    show_change(day, c2, time.time() - t)
    bus = max((d for d in c2.plan.duties if d.start_min > 900 and d.trips), key=lambda d: len(d.trips))
    say(f"\n3) 9:00 PM, bus {bus.bus} breaks down")
    t = time.time()
    c3 = de.replan(c2.day, c2.plan, {"kind": "bus_broken", "bus": bus.bus}, 1260)
    show_change(day, c3, time.time() - t)
    res = {z["id"] for z in day["zones"] if z["reserved"]}
    new = {**next(t for t in day["trips"][60:] if not res & set(t["zones"])), "id": "extra-1", "shift_min": 660, "direction": "out", "riders": 2}
    gone = plan["duties"][5]["trips"][1]["trip"]
    move = next(x["trip"] for d in plan["duties"][6:] for x in d["trips"] if 700 < x["start_min"] < 1000)
    shift = next(t["shift_min"] for t in day["trips"] if t["id"] == move)
    say(f"\n4) at 6:00 AM, on the first plan: one trip is added, {gone} is cancelled and {move} moves by an hour")
    t = time.time()
    c4 = de.replan(day, plan, [{"kind": "trips_added", "trips": [new]}, {"kind": "trips_removed", "trips": [gone]},
                               {"kind": "trip_moved", "trip": move, "shift_min": shift + 60}], 360)
    show_change(day, c4, time.time() - t)
    a = plan["duties"][6]
    given = a["trips"][len(a["trips"]) // 2]["trip"]
    z = de.candidates(day, plan, given)["cannot"][0]["driver"]
    say(f"\n5) the evening before, the admin drags {given} from {a['driver']} to {z}, who has no room for it")
    t = time.time()
    c5 = de.replan(day, plan, {"kind": "trip_given", "trip": given, "driver": z})
    show_change(day, c5, time.time() - t)
    say("\nwho could take one trip:")
    asked, slow, had = [], [], {x["trip"]: d["driver"] for d in plan["duties"] for x in d["trips"]}
    for tid in [*list(had)[::5], *(u["trip"] for u in plan["uncovered"][::8])]:
        t = time.time()
        asked.append((tid, de.candidates(day, plan, tid)))
        slow.append(time.time() - t)
    say(f"  asked for {len(asked)} trips, slowest answer {max(slow):.2f} s; trips that at least one other driver could take: {sum(len(r['best']) + r['also'] > (t in had) for t, r in asked)}")
    asked.sort(key=lambda x: -len(x[1]["best"]) - x[1]["also"])
    for tid, r in [asked[0], asked[1], next(x for x in asked if x[0] not in had)]:
        say(f"  {tid} (now {had.get(tid, 'open')}), {r['also']} more could")
        for b in r["best"]:
            say(f"     {b['driver']} {clock(b['start_min'])[1]} {b['empty_km']:+} km, day {b['length_min'] / 60:.1f} h{' (has it)' if b['now'] else ''}{' moves ' + str(len(b['also_moves'])) + ' other trips' if b['also_moves'] else ''}: {b['ar']} / {b['en']}")
        for b in r["cannot"][:6]:
            say(f"     ✗ {b['driver']}: {b['ar']} / {b['en']}")


def break_section(data: dict, o) -> None:
    head("PLANS BROKEN ON PURPOSE")
    day, plan = last_plan(None, o.out, "day")
    trip = {t["id"]: t for t in day["trips"]}
    who = {d["id"]: d for d in day["drivers"]}
    ok = de.check_plan(day, plan)
    say("the plan as it is:", "clean" if ok["ok"] else ok["problems"][:3])
    D = lambda p, f: next(d for d in p["duties"] if f(d))                               # noqa: E731
    big = lambda t: trip[t["trip"]]["riders"] > 2                                       # noqa: E731
    car = next(d["id"] for d in day["drivers"] if d["car_only"])
    plain = lambda d: len(who[d["driver"]]["windows"]) == 1 and not who[d["driver"]]["car_only"] and len(d["trips"]) > 4        # noqa: E731
    bus2 = next(b for b in sorted({d["bus"] for d in day["drivers"]}) if sum(x["bus"] == b for x in day["drivers"]) > 1)

    def move(p, a, i, b):
        x = a["trips"].pop(i)
        b["trips"] = sorted([*b["trips"], x], key=lambda t: t["start_min"])
        return x

    def later(p, dd):
        a, b = dd["trips"][1:3]
        a["start_min"] = b["start_min"] - (a["end_min"] - a["start_min"]) - 1
        a["end_min"] = b["start_min"] - 1

    def at(x, start):
        x["end_min"] += start - x["start_min"]
        x["start_min"] = start

    def rest(p, dd):
        n = next(d for d in p["duties"] if d["driver"] == dd["driver"] and d["window"] == 1)
        at(n["trips"][0], dd["trips"][-1]["end_min"] + 200)

    def bus_clash(p, dd):
        n = min((d for d in p["duties"] if d["bus"] == bus2 and d["driver"] != dd["driver"] and d["start_min"] > dd["start_min"]), key=lambda d: d["start_min"])
        at(n["trips"][0], dd["trips"][-1]["end_min"] - 10)

    def handover(p, dd):
        n = min((d for d in p["duties"] if d["bus"] == bus2 and d["driver"] != dd["driver"] and d["start_min"] > dd["start_min"]), key=lambda d: d["start_min"])
        at(n["trips"][0], dd["trips"][-1]["end_min"] + 5)

    night = lambda d: d["window"] == 0 and len(who[d["driver"]]["windows"]) == 2        # noqa: E731
    first = next(t for d in plan["duties"] for t in d["trips"])["trip"]
    res = {z["id"] for z in day["zones"] if z["reserved"]}
    held = next(t["id"] for t in day["trips"] if set(t["zones"]) & res)
    cases = [
        ("one trip given to two drivers", "trip_twice", lambda p, y: D(p, plain)["trips"].append(dict(p["duties"][-1]["trips"][0]))),
        ("two trips at once for one driver", "two_places", lambda p, y: at(D(p, plain)["trips"][2], D(p, plain)["trips"][1]["start_min"] + 5)),
        ("the next trip starts before he can be there", "cannot_reach", lambda p, y: later(p, D(p, plain))),
        ("a bus trip for the driver with a car", "needs_bus", lambda p, y: move(p, D(p, plain), next(i for i, t in enumerate(D(p, plain)["trips"]) if big(t)), D(p, lambda d: d["driver"] == car))),
        ("a trip leaves 15 minutes too late", "start_window", lambda p, y: at(D(p, plain)["trips"][-1], p["trips"][D(p, plain)["trips"][-1]["trip"]]["latest_start"] + 15)),
        ("a trip before his hours", "before_hours", lambda p, y: move(p, D(p, night), 0, D(p, plain))),
        ("a trip after his hours", "after_hours", lambda p, y: move(p, D(p, lambda d: d["window"] == 1), -1, D(p, plain))),
        ("an absent driver", "driver_absent", lambda p, y: who_(y, D(p, plain)["driver"]).update(absent=True)),
        ("a driver away in the afternoon", "driver_absent", lambda p, y: who_(y, D(p, plain)["driver"]).update(away=[[900, 1100]])),
        ("a bus in maintenance", "bus_out", lambda p, y: next(b for b in y["buses"] if b["id"] == D(p, plain)["bus"]).update(out=[[None, None]])),
        ("a bus smaller than the riders", "too_many", lambda p, y: next(b for b in y["buses"] if b["id"] == D(p, plain)["bus"]).update(seats=2)),
        ("a driver without a bus", "no_vehicle", lambda p, y: who_(y, D(p, plain)["driver"]).update(bus=None)),
        ("another bus is written", "wrong_bus", lambda p, y: D(p, plain).update(bus=next(b["id"] for b in y["buses"] if b["id"] != D(p, plain)["bus"]))),
        ("a day longer than allowed", "too_long", lambda p, y: y["settings"].update(hard_length_min=600, soft_length_min=600)),
        ("too little rest between two duties", "short_rest", lambda p, y: rest(p, D(p, night))),
        ("he starts before his last duty lets him rest", "short_rest", lambda p, y: who_(y, D(p, plain)["driver"]).update(last_duty_end=120)),
        ("a running duty that is not free yet", "not_free_yet", lambda p, y: who_(y, D(p, night)["driver"])["windows"][0]["running"].update(free_from=400)),
        ("a shared bus with two drivers at once", "bus_two_places", lambda p, y: bus_clash(p, D(p, lambda d: d["bus"] == bus2 and d["start_min"] > 300))),
        ("a shared bus handed over in 5 minutes", "bus_handover", lambda p, y: handover(p, D(p, lambda d: d["bus"] == bus2 and d["start_min"] > 300))),
        ("a locked trip given to someone else", "lock_moved", lambda p, y: y.update(locks=[{"trip": first, "driver": car}])),
        ("a trip of a reserved zone", "reserved_given", lambda p, y: D(p, plain)["trips"].append({"trip": held, "start_min": 700, "end_min": 760})),
        ("a trip that disappeared", "trip_lost", lambda p, y: D(p, plain)["trips"].pop()),
        ("a wrong number in the summary", "wrong_count", lambda p, y: p["summary"].update(covered=p["summary"]["covered"] + 3)),
        ("a trip shorter than it can be", "wrong_times", lambda p, y: D(p, plain)["trips"][0].update(end_min=D(p, plain)["trips"][0]["end_min"] - 10)),
        ("a trip nobody ordered", "unknown_trip", lambda p, y: D(p, plain)["trips"].append({"trip": "ghost", "start_min": 600, "end_min": 640})),
        ("a driver nobody knows", "unknown_driver", lambda p, y: D(p, plain).update(driver="ghost")),
        ("a working period that does not exist", "wrong_window", lambda p, y: D(p, plain).update(window=3)),
    ]
    caught = 0
    for name, code, spoil in cases:
        p, y = copy.deepcopy(plan), copy.deepcopy(day)
        spoil(p, y)
        c = de.check_plan(y, p)
        hit = not c["ok"] and any(x["code"] == code for x in c["problems"])
        caught += hit
        say(f"  {'caught' if hit else 'MISSED'}  {name:48} {code:16} all: {sorted({x['code'] for x in c['problems']})}")
    say(f"{caught} of {len(cases)} caught")
    say("\nbad input:")
    for name, spoil in [("a trip with 12 riders", lambda y: y["trips"][0].update(riders=12)), ("an unknown zone", lambda y: y["trips"][0].update(zones=["zz"])),
                        ("hours that end before they start", lambda y: y["drivers"][0].update(windows=[{"from_shift": 1140, "to_shift": 600}])),
                        ("text instead of a time", lambda y: y["trips"][3].update(shift_min="9:00")), ("a misspelt field", lambda y: y["drivers"][2].update(carOnly=True)),
                        ("the same trip twice", lambda y: y["trips"].append(dict(y["trips"][0])))]:
        y = copy.deepcopy(day)
        spoil(y)
        try:
            de.plan_day(y)
            say("  ACCEPTED", name)
        except de.InputError as e:
            say(f"  refused  {name}: {e}")


def who_(day: dict, did: str) -> dict:
    return next(d for d in day["drivers"] if d["id"] == did)


def company_day(data: dict) -> dict:
    """The company's own plan as duties: each driver leaves as early as the rules allow and drives the trips he was given."""
    day = real_day(data)
    words = data["cfg"]["line_words"]
    zid = {z["name"]: z["id"] for z in day["zones"]}
    who = {d["name"]: d for d in day["drivers"]}
    free = {t["id"]: t for t in day["trips"]}
    mine: dict = {}
    lost, merged, given = [], 0, 0
    for a in data["act"]["assignments"]:
        if not a["trial_driver"]:
            continue
        m = a["shift_hour"] * 60 + (1440 if a["after_midnight"] else 0)
        want, got = {zid[z] for z in words[a["line_as_written"]]}, []
        while want:
            same = [t for t in free.values() if t["direction"] == a["direction"] and t["shift_min"] == m and want & set(t["zones"])]
            if not same:
                break
            t = max(same, key=lambda t: (len(want & set(t["zones"])), -len(t["zones"]), t["id"]))
            got.append(free.pop(t["id"]))
            want -= set(t["zones"])
        if not got:
            lost.append(a)
            continue
        if len(got) > 1:                                   # they put two of our trips in one vehicle
            merged += 1
            got = [{**got[0], "id": "+".join(t["id"] for t in got), "zones": sorted({z for t in got for z in t["zones"]}), "riders": sum(t["riders"] for t in got),
                    "name": "+".join(t["name"] for t in got)}]
        given += 1
        mine.setdefault(who[a["driver"]]["id"], []).append(got[0])
    crowded = [t for ts in mine.values() for t in ts if t["riders"] > 9]
    day["trips"] = [*free.values(), *(t for ts in mine.values() for t in ts if t["riders"] <= 9)]
    b = Board(de.DayInput.from_json(day))
    duties, links = [], []
    for did, ts in mine.items():
        d = who_(day, did)
        for w, win in enumerate(d["windows"]):
            lo, hi = (0, 700) if len(d["windows"]) == 2 and w == 0 else (700, 2000) if len(d["windows"]) == 2 else (0, 2000)
            c = b.order([b.at[t["id"]] for t in ts if t["riders"] <= 9 and lo <= t["shift_min"] < hi])
            t, rows = None, []
            for n, i in enumerate(c):
                if n:
                    links.append((b.e[c[n - 1]] + b.T[c[n - 1]][i] - b.l[i], did, c[n - 1], i))
                t = b.e[i] if t is None else max(b.e[i], t + b.T[c[n - 1]][i])
                rows.append({"trip": b.trips[i].id, "start_min": t, "end_min": t + b.busy[i]})
            if rows:
                duties.append({"driver": did, "window": w, "bus": d["bus"], "trips": rows})
    return {"day": day, "board": b, "duties": duties, "links": links, "lost": lost, "crowded": crowded, "given": given, "merged": merged}


def shape(b: Board, duties: list) -> dict:
    """What a day looks like, counted the same way for any plan: [(driver, window, trips, starts)]."""
    first, last, empty, wait, hours = [], [], 0.0, 0.0, []
    slot = {(s.driver.id, s.w): s for s in b.slots}
    for d in duties:
        s, c, at = slot[d["driver"], d["window"]], [b.at[t["trip"]] for t in d["trips"]], [t["start_min"] for t in d["trips"]]
        if s.home and not s.running:
            first.append(b.sk[s.i][c[0]])
        if s.home and not s.window.goes_on:
            last.append(b.ek[s.i][c[-1]])
        empty += sum(b.K[x][y] for x, y in zip(c, c[1:]))
        wait += sum(max(0, t2 - t1 - b.T[x][y]) for x, y, t1, t2 in zip(c, c[1:], at, at[1:]))
        hours.append((at[-1] + b.busy[c[-1]] - (s.ready if s.running else at[0]) + s.worked) / 60)
    n = sum(len(d["trips"]) for d in duties)
    avg = lambda x: round(sum(x) / max(1, len(x)), 1)                                   # noqa: E731
    return {"trips": n, "km from the overnight place to the first trip": avg(first), "km from the last trip back": avg(last), "empty km between trips": round(empty),
            "per trip": round(empty / n, 1), "waiting min per trip": round(wait / n, 1), "average day h": avg(hours), "longest h": round(max(hours), 1),
            "days over 14 h": sum(h > 14 for h in hours)}


def company_section(data: dict, o) -> None:
    head("THE CHECKER ON THE COMPANY'S OWN PLAN (travel times are estimates: this is about our rules, not about them)")
    x = company_day(data)
    day, b, duties, links, lost, crowded = (x[k] for k in ("day", "board", "duties", "links", "lost", "crowded"))
    say(f"lines given to our drivers {x['given'] + len(lost)}, found in the sheet's trips {x['given']}, two trips in one vehicle {x['merged']}, not found {len(lost)}, more than 9 riders together {len(crowded)}")
    for a in lost:
        say("   not found:", a["direction"], a["shift_hour"], a["line_as_written"], a["driver"])
    for t in crowded:
        say("   more than 9:", t["name"], t["riders"])
    say("their day:", shape(b, duties))
    c = de.check_plan(day, {"duties": duties})
    name = {d["id"]: d["name"] for d in day["drivers"]}
    tn = {t["id"]: f"{t['direction']} {clock(t['shift_min'])[1]} {t['name']} ({t['riders']})" for t in day["trips"]}
    codes = sorted({x["code"] for x in c["problems"]})
    say("each driver leaves as early as the rules allow and drives the trips he was given:", {k: sum(x["code"] == k for x in c["problems"]) for k in codes},
        "notes:", {k: sum(x["code"] == k for x in c["notes"]) for k in sorted({x["code"] for x in c["notes"]})})
    for x in c["problems"]:
        say(f"   {x['code']:13} {name[x['driver']]}: {' then '.join(tn[i] for i in x['trips'][-2:])} {x['facts']}")
    for x in c["notes"]:
        say(f"   note {x['code']:9} {name[x['driver']]} {x['facts']}")
    late = [x[0] for x in links]
    say(f"\nhand-overs between two trips: {len(late)}. Possible by our estimate {sum(x <= 0 for x in late)}, need 1–10 min {sum(0 < x <= 10 for x in late)}, "
        f"11–20 min {sum(10 < x <= 20 for x in late)}, more {sum(x > 20 for x in late)}")
    for f in (0.9, 0.8, 0.7, 0.6):
        b2 = Board(de.DayInput.from_json({**day, "settings": {"drive_factor": f}}))
        n = [b2.e[i] + b2.T[i][j] - b2.l[j] for _x, _d, i, j in links]
        say(f"   if the drives were {f} of the estimate: possible {sum(x <= 0 for x in n)}, 1–10 min {sum(0 < x <= 10 for x in n)}, more {sum(x > 10 for x in n)}")


def yesterday_section(data: dict, o) -> None:
    head("YESTERDAY'S PLAN AS A REFERENCE")
    day, plan = last_plan(None, o.out, "day")
    trip = {t["id"]: t for t in day["trips"]}
    past = [{"site": t["site"], "direction": t["direction"], "zones": t["zones"], "shift_min": t["shift_min"], "driver": d["driver"]}
            for d in plan["duties"] for x in d["trips"] for t in [trip[x["trip"]]]]
    rnd = random.Random(7)
    new = copy.deepcopy(day)
    new["trips"] = [t for t in day["trips"] if rnd.random() > 0.15]        # tomorrow 15% of the trips are gone and as many are new
    for n, t in enumerate(rnd.sample(new["trips"], round(len(day["trips"]) * 0.15))):
        new["trips"].append({**t, "id": f"new-{n}", "shift_min": t["shift_min"] + (60 if t["shift_min"] < 1380 else -60)})
    for name, y in (("without it", []), ("with it", past)):
        p = plan_for({**new, "yesterday": y}, o.out, "tomorrow")
        same = {(tuple(sorted(t["zones"])), t["direction"], t["shift_min"], t["driver"]) for t in past}
        t2 = {t["id"]: t for t in new["trips"]}
        could = sum(any((tuple(sorted(t["zones"])), t["direction"], t["shift_min"], d["id"]) in same for d in day["drivers"]) for t in new["trips"])
        kept = sum((tuple(sorted(t2[x.trip]["zones"])), t2[x.trip]["direction"], t2[x.trip]["shift_min"], d.driver) in same for d in p.duties for x in d.trips)
        say(f"  {name:11} covered {p.summary['covered']}, with yesterday's driver {kept} of the {could} trips that were there yesterday, empty {p.summary['empty_km']} km, longest {p.summary['longest_day_min'] / 60:.1f} h, check {p.status}")


def fair_section(data: dict, o) -> None:
    head("FAIR SHARING")
    day, plan = last_plan(None, o.out, "day")
    own = {}
    for d in plan["duties"]:
        own[d["driver"]] = own.get(d["driver"], 0) + d["points"]
    say("  trips of each driver (a far zone counts as two):", dict(sorted(own.items())))
    busy = [d["id"] for d in day["drivers"] if len(d["windows"]) == 1][:4]
    hist = [{"driver": d["id"], "points": 65 if d["id"] in busy else 45, "days": 5} for d in day["drivers"] if len(d["windows"]) == 1]
    p = de.plan_day({**day, "history": hist})
    new = {}
    for d in p.duties:
        new[d.driver] = new.get(d.driver, 0) + d.points
    say(f"  when {', '.join(busy)} did 13 a day and the others 9 in the last 5 days: {({d: (own.get(d), new.get(d)) for d in busy})} (before, now), covered {p.summary['covered']}, check {p.status}")


def scale_section(data: dict, o) -> None:
    head("BOTH SITES, 200 INVENTED DRIVERS")
    rnd = random.Random(11)
    sites, zones, trips = [], [], []
    for n, name in enumerate(sorted(data["ref"]["sites"])):
        s, z, t = site_part(data, name, f"s{n + 1}", reserve=False)
        sites.append(s), zones.extend(z), trips.extend(t)
    drivers, buses = [], []
    for i in range(200):
        z = rnd.choice(zones)
        kind = rnd.random()
        a = rnd.choice([360, 420, 480, 480, 540, 540]) if kind < 0.75 else rnd.choice([1140, 1140, 1380])
        b = a + rnd.choice([660, 720, 720, 780]) if kind < 0.75 else rnd.choice([1980, 2040, 1680])
        buses.append({"id": f"b{i}", "name": str(1000 + i)})
        drivers.append({"id": f"d{i:03d}", "name": f"Driver {i + 1}", "bus": f"b{i}", "car_only": rnd.random() < 0.12,
                        "home": {"lat": z["lat"] + rnd.uniform(-0.02, 0.02), "lng": z["lng"] + rnd.uniform(-0.02, 0.02)},
                        "windows": de.windows_for_day(a, b, place=rnd.choice(["s1", "s2"]))})
    day = {"sites": sites, "zones": zones, "drivers": drivers, "buses": buses, "trips": trips, "settings": {"time_limit_s": o.limit, "effort": o.effort}}
    t = time.time()
    p = plan_for(day, o.out, "scale")
    say(f"{len(trips)} trips, {len(drivers)} drivers, everything in {time.time() - t:.0f} s")
    say(line(day, p))
    n = [d.points for d in p.duties]
    per: dict = {}
    for d in p.duties:
        per[d.driver] = per.get(d.driver, 0) + d.points
    say(f"drivers with work {len(per)}, trips each: most {max(per.values())}, least {min(per.values())}, average {sum(n) / len(per):.1f}; check {p.status}")
    times = []
    for d in p.duties[::25]:
        t = time.time()
        r = de.candidates(day, p, d.trips[0].trip)
        times.append(time.time() - t)
    say(f"candidates with 200 drivers: slowest of {len(times)} calls {max(times):.2f} s; last answer has {len(r['best'])} best, {r['also']} more, {len(r['cannot'])} cannot")
    busy = max(p.duties, key=lambda d: len(d.trips))
    t = time.time()
    c = de.replan(day, p, {"kind": "driver_absent", "driver": busy.driver}, 300)
    say(f"replan with 200 drivers, one with {len(busy.trips)} trips drops out: {time.time() - t:.1f} s,", c.status, c.summary)


SECTIONS = {"day": day_section, "factors": factors_section, "changes": changes_section, "break": break_section, "company": company_section,
            "yesterday": yesterday_section, "fair": fair_section, "scale": scale_section}


def main() -> None:
    global LOG
    a = argparse.ArgumentParser()
    a.add_argument("data")
    a.add_argument("--out")
    a.add_argument("--only", default=",".join(SECTIONS))
    a.add_argument("--effort", type=float, default=1.0)
    a.add_argument("--limit", type=float, default=150.0)
    a.add_argument("--all-days", action="store_true")
    o = a.parse_args()
    o.out = o.out or o.data
    data = read(o.data, o.out)
    for name in o.only.split(","):
        with open(os.path.join(o.out, f"bench-{name}.txt"), "w", encoding="utf-8") as LOG:
            SECTIONS[name](data, o)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
