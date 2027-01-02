"""TRANSPORT MODULE — the dispatch engine on the company's own saved day.

  build(...)       what is saved -> what the engine reads (dispatch_engine/model.py)
  start(...)       asks for a plan of the day; it is made in the background, one at a time on this server
  revise / back    a person corrects a proposal before applying it, one step at a time, and takes a step back
  change(...)      something happened in the day (a driver is off, late, a bus broke, a person chose): only the difference
  live(...)        the day as it stands now, read like a plan
  candidates(...)  who can take one trip, in a proposal or in the day
  apply / undo     puts a finished plan in the day, or takes it out again: one batch, all of it or nothing

What a person decided for a trip is a lock ("hand"): on the day it is tr_trips.locked, with a driver, with
`outside` (a vehicle from outside the company), or with neither (it waits). No plan ever changes it.
The company, or one plan, may hand out some of its work sites only: the trips of the others are not
touched and not counted, they only keep a driver busy who already has one.

A plan is a proposal kept in tr_dispatch. tr_trips changes only when a person applies one, and only while the
day is still what the plan was made from. Nothing here publishes a plan or tells a driver anything.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import date, timedelta
from typing import Callable, Optional

import dispatch_engine as de
import transport_core as tc
import transport_learn as learn
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
from database import supabase
from dispatch_engine.travel import Travel, trip_times

log = logging.getLogger("transport_dispatch")

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS = ("driver_id", "vehicle_id", "depart_min", "duration_min", "locked", "outside")
EARLY = 20                   # how much before its hour an arrival may reach the site
NOTICE_MIN = 30              # a plan made while the day is running gives nobody a new trip sooner than this
NIGHT = 1080                 # work that starts from this minute on is the night's: a day that only has last night's early departures says nothing about it
LATELY = 14                  # days looked back at: who usually does a trip, and who worked how much
BEAT_S, DEAD_S = 10, 120     # a job says it is alive this often; silent for this long, its server is gone
JOB_S = 900                  # longer than the engine ever takes, its own safety net included
HEAD = "id, plan_date, kind, status, keep, sites, now_min, ask, summary, error, created_at, created_by, created_by_name, started_at, finished_at, applied_at, applied_by_name, batch_id, undone_at"
WORKING = f"{HEAD}, left_out, beat_at, progress"

LEFT = {
    "line": ("رحلة على خط ثابت بلا سائق. المحرك يوزع رحلات المواقع فقط", "a trip of a fixed line without a driver; the engine hands out the trips of work sites only"),
    "no_zone": ("لا توجد منطقة مكتوبة للرحلة", "no zone is written for the trip"),
    "no_point": ("مكان المنطقة أو الموقع غير محدد على الخريطة", "the zone or the site has no place on the map"),
    "no_shift": ("ساعة الوردية غير مكتوبة", "the shift's hour is not written"),
    "no_riders": ("عدد الأشخاص غير مكتوب", "the number of people is not written"),
    "too_many": ("عدد الأشخاص أكبر من سعة عربة واحدة. قسّم الرحلة أولًا", "more people than one vehicle takes; divide the trip first"),
    "too_late": ("فات موعد بدايتها", "it is too late to start it"),
}


# ── what is saved -> what the engine reads ──────────────────────────────────
def clock(org_id: str, day: date) -> tuple:
    """(minute of the plan day, is it over). The minute is None until the day begins."""
    m, cut = tc.minute_of(day), tc.settings(org_id)["sheet"]["cutoff_min"]
    return (None if m < cut else int(m)), m >= 1440 + cut


def engine_settings(cfg: dict) -> dict:
    s, x = cfg["sheet"], cfg["dispatch"]
    return {"arrive_before_min": s["before_min"], "leave_after_max": s["leave_within_min"], "vehicle_max_riders": s["seats"], "car_max_riders": max(0, s["bus_from"] - 1),
            "car_driver_max_riders": x["car_riders"],
            "turnaround_min": cfg["turnaround_min"], "margin_min": x["margin_min"], "handover_min": x["handover_min"], "rest_min": cfg["rest_hours"] * 60,
            "soft_length_min": min(x["soft_hours"], x["hard_hours"]) * 60, "hard_length_min": x["hard_hours"] * 60, "drive_factor": x["drive_pct"] / 100}


def _point(p: Optional[dict]) -> Optional[dict]:
    return {"lat": p["lat"], "lng": p["lng"]} if p and p.get("lat") is not None and p.get("lng") is not None else None


def _missing(refs: tc.Refs, r: dict, cfg: dict) -> Optional[str]:
    """Why the engine cannot be given this trip, or None."""
    site, zones = refs.sites.get(r.get("site_id")), [refs.zones.get(z) for z in r.get("zone_ids") or []]
    if not site:
        return "line"
    if not zones or None in zones:
        return "no_zone"
    if not _point(site) or not all(_point(z) for z in zones):
        return "no_point"
    if r.get("shift_min") is None:
        return "no_shift"
    if not (r.get("expected") or 0) > 0:
        return "no_riders"
    return "too_many" if r["expected"] > cfg["sheet"]["seats"] else None


def _estimates(refs: tc.Refs, r: dict, cfg: dict, wrote: dict) -> tuple:
    """(starts, minutes) the system itself has written for this trip. Anything else was typed by a person, and stays."""
    got = [tuple(x) for x in wrote.get(r["id"], [])]
    points = len({p["name"] for p in r.get("points") or []}) or 1
    got.append(sheet.measure(refs, r["site_id"], r["zone_ids"], r["direction"], r["shift_min"], points, cfg["sheet"]))
    of = (r.get("sheet") or {}).get("of")
    if of:
        u = sheet._union(refs, r["site_id"], of, cfg["sheet"])
        got.append((u["depart"], u["dur"]))
    return {x[0] for x in got}, {x[1] for x in got}


def _hours(d: dict) -> Optional[tuple]:
    a, b = d.get("work_start_min"), d.get("work_end_min")
    if a is None or b is None:
        return None
    hi = lambda k, v: d[k] if d.get(k) is not None else v                                # noqa: E731
    return (a, hi("work_start_max", a)), (b, hi("work_end_max", b))


def _windows(refs: tc.Refs, d: dict, day: date, before: list, cut: int, turn: float, base: Optional[dict]) -> list:
    """His hours as this plan day sees them. A night driver also has the end of last night: where it left him, and since when he has worked.
    base: where he is taken to be when nothing at all is written for last night (the first night)."""
    h = _hours(d)
    if not h:
        return [{"from_shift": cut, "to_shift": cut + 1440}]
    wins = de.windows_for_day(*h, day_start=cut, last_night=not refs.driver_off(d["id"], day - timedelta(days=1)))
    run = wins[0].get("running") if wins else None
    if run:
        since = h[0][0] + (1440 if h[0][0] < cut else 0)
        mine = [r for r in before if r["driver_id"] == d["id"] and r["depart_min"] >= since - 180]
        if mine:
            last = max(mine, key=rules.end_min)
            run["free_from"] = max(cut, rules.end_min(last) - 1440 + turn)
            run["worked_min"] = run["free_from"] - (min(r["depart_min"] for r in mine) - 1440)
            run.update(_point(refs.ends(last).get("last")) or {})
        elif base and not before:
            run.update(base)
    return wins


def _night_before(refs: tc.Refs, day: date, d, cfg: dict) -> tuple:
    """(rows, from_list): who drove what on the day before. A site whose day was not given to drivers in the system is read from the
    company's own list of that day, when there is one: its trips with the driver the company named. Nothing is written into that day."""
    rows = [r for r in d.rows.values() if rules.live(r)]
    given = [r for r in rows if r.get("driver_id")]
    here, out, used = {r.get("site_id") for r in given}, [], set()
    for x in learn.of_day(refs.org_id, day):
        if x["driver_id"] not in refs.drivers or x["site_id"] in here or x["shift_min"] >= 1440 + cfg["sheet"]["cutoff_min"]:
            continue
        zs = set(x["zone_ids"])
        same = [r for r in rows if r["id"] not in used and r.get("site_id") == x["site_id"] and r["direction"] == x["direction"] and r.get("shift_min") == x["shift_min"] and zs & set(r.get("zone_ids") or [])]
        r = max(same, key=lambda r: (len(zs & set(r["zone_ids"])) / len(zs | set(r["zone_ids"])), r["id"]), default=None)
        if r:
            used.add(r["id"])
        else:
            start, dur = sheet.measure(refs, x["site_id"], x["zone_ids"], x["direction"], x["shift_min"], len(zs), cfg["sheet"])
            r = {"id": f"list:{x['id']}", "site_id": x["site_id"], "zone_ids": x["zone_ids"], "direction": x["direction"], "shift_min": x["shift_min"], "depart_min": start, "duration_min": dur, "status": "planned"}
        out.append({**r, "driver_id": x["driver_id"]})
    return given + out, bool(out)


def _window_of(d: dict, minute: float) -> int:
    """Which of a driver's windows a shift belongs to."""
    edge = lambda x, i: x[i] if isinstance(x, (list, tuple)) else x                      # noqa: E731    a pair ("8 or 9") or one number
    far = lambda w: max(edge(w["from_shift"], 0) - minute, minute - edge(w["to_shift"], 1), 0)       # noqa: E731
    return min(range(len(d["windows"])), key=lambda i: (far(d["windows"][i]), i))


def _in_sheet(r: dict) -> tuple:
    """The order the engine reads the trips in. A new upload of the same sheet gives them new ids, so the id comes last."""
    return r["depart_min"], r.get("sheet_key") or "", r["direction"], r.get("shift_min") or 0, r.get("name") or "", r.get("expected") or 0, r["id"]


def scope(refs: tc.Refs, sites: Optional[list] = None) -> Optional[set]:
    """The work sites whose trips are handed out: the ones asked for, or the company's own choice. None = everything."""
    want = tc.settings(refs.org_id)["dispatch"]["sites"] if sites is None else sites
    got = {i for i in want if i in refs.sites and not refs.sites[i].get("archived_at")}
    return got or None


def build(org_id: str, day: date, *, keep: str = "given", now: Optional[int] = None, mode: str = "plan", fresh: bool = False, sites: Optional[list] = None) -> dict:
    """{input, was, left_out, plan, auto, sites, seen}

    keep   'given': a trip that has a driver keeps him; 'locked': only the locked ones do.
    sites  the work sites to hand out (None = what the company chose, [] = all of them)
    mode   'plan'    for a new plan: what stays is a lock
           'as_is'   for a question about the day as it stands: what each driver has is in `plan`
           'change'  the same, and a driver or bus that is off but still has trips is kept in, with the news in `auto`"""
    refs, d = tc.refs(org_id, fresh=fresh), tp.get_day(org_id, day, fresh=fresh)
    after = [r for r in tp.get_day(org_id, day + timedelta(days=1), fresh=fresh).rows.values() if rules.live(r) and r.get("driver_id")]
    cfg = tc.settings(org_id)
    before, listed = _night_before(refs, day - timedelta(days=1), tp.get_day(org_id, day - timedelta(days=1), fresh=fresh), cfg)
    night = [r for r in before if r["depart_min"] >= NIGHT]
    cut, turn = cfg["sheet"]["cutoff_min"], float(cfg["turnaround_min"])
    hand = cfg["dispatch"]["handover_min"]
    wrote = _wrote(org_id, day) if mode == "plan" else {}
    rows = sorted((r for r in d.rows.values() if rules.live(r)), key=_in_sheet)
    here = scope(refs, sites)
    ours = lambda r: here is None or r.get("site_id") in here                                                     # noqa: E731
    rows = [r for r in rows if ours(r) or r.get("driver_id")]                                                     # another site's trip matters only for its driver's time
    begun = lambda r: now is not None and bool(r.get("driver_id")) and r["depart_min"] <= now                    # noqa: E731
    off_d = lambda i: refs.driver_off(i, day)                                                                     # noqa: E731
    off_v = lambda i: refs.vehicle_off(i, day)                                                                    # noqa: E731
    why = {r["id"]: _missing(refs, r, cfg) for r in rows}
    held_zone = lambda r: any((refs.zones.get(z) or {}).get("reserved") for z in r.get("zone_ids") or [])         # noqa: E731
    stays = lambda r: bool(r.get("driver_id")) and (mode != "plan" or keep == "given" or bool(r.get("locked")) or begun(r) or bool(why[r["id"]]) or held_zone(r) or not ours(r))    # noqa: E731

    # the bus each driver has today: the one written on his trips, or his usual one
    bus_of: dict = {}
    for did, p in refs.drivers.items():
        got = {r["vehicle_id"] for r in rows if r.get("driver_id") == did and stays(r) and r.get("vehicle_id") in refs.vehicles}
        fit = {v for v in got if not off_v(v)} or got
        bus_of[did] = next(iter(fit)) if len(fit) == 1 else p.get("own_bus") if p.get("own_bus") in refs.vehicles else None
    working = {r["driver_id"] for r in rows if r.get("driver_id") and stays(r) and not begun(r)}
    auto: list = []
    absent = {i for i in refs.drivers if off_d(i)}
    out_all = {v for v in {*bus_of.values(), *(r.get("vehicle_id") for r in rows)} if v in refs.vehicles and off_v(v)}

    def since(kind: str, key: str, ids) -> dict:             # off from an hour on; a trip that is on the road is finished first
        got = {i: refs.off_since(kind, i, day) for i in ids}
        return {i: max([m, *(rules.end_min(r) for r in rows if r.get(key) == i and begun(r))]) for i, m in got.items() if m is not None}
    part_d = since("driver", "driver_id", [i for i in refs.drivers if i not in absent])
    part_v = since("vehicle", "vehicle_id", [v for v in {*bus_of.values()} if v in refs.vehicles and v not in out_all])
    if mode == "change":                                     # what they have must be given to others, so the engine has to see it first
        auto = [{"kind": "driver_absent", "driver": i} for i in sorted(absent & working)]
        auto += [{"kind": "bus_broken", "bus": v} for v in sorted(out_all) if any(bus_of[i] == v for i in working - absent)]
        absent -= {c["driver"] for c in auto if "driver" in c}
        out_all -= {c["bus"] for c in auto if "bus" in c}
        later = lambda m, k, i: any(r.get(k) == i and stays(r) and not begun(r) and rules.end_min(r) > m for r in rows)       # noqa: E731
        auto += [{"kind": "driver_absent", "driver": i, "from_min": m} for i, m in sorted(part_d.items()) if later(m, "driver_id", i)]
        auto += [{"kind": "bus_broken", "bus": v, "from_min": m} for v, m in sorted(part_v.items()) if later(m, "vehicle_id", v)]
        part_d = {i: m for i, m in part_d.items() if not any(c.get("driver") == i for c in auto)}
        part_v = {v: m for v, m in part_v.items() if not any(c.get("bus") == v for c in auto)}

    # drivers and buses
    end_before, start_after = rules.rest_edges(before)[0], rules.rest_edges(after)[1]
    places = {_place(refs.sites.get(r.get("site_id"))) for r in rows if ours(r)} - {None}
    base = dict(zip(("lat", "lng"), next(iter(places)))) if len(places) == 1 else None
    drivers: dict = {}
    for did, p in sorted(refs.drivers.items()):
        if p["status"] == "removed":
            continue
        wins = _windows(refs, p, day, night, cut, turn, base)
        x = {"id": did, "name": refs.name_on(did, day), "bus": bus_of[did], "car_only": bool(p.get("private_car")), "home": _point({"lat": p.get("home_lat"), "lng": p.get("home_lng")}),
             "absent": did in absent, "away": [[part_d[did], None]] if did in part_d else [], "windows": wins, "only_given": _hours(p) is None}
        if x["home"]:
            x["home"]["name"] = p.get("home_name") or ""
        if wins and not wins[0].get("running") and did in end_before:
            x["last_duty_end"] = end_before[did] - 1440
        if wins and not wins[-1].get("goes_on") and did in start_after:      # tomorrow is already given out: he sleeps before it
            x["away"].append([1440 + start_after[did] - cfg["rest_hours"] * 60, None])
        drivers[did] = x
    buses: dict = {}

    def bus(v: Optional[str]) -> Optional[dict]:
        if v in refs.vehicles and v not in buses:
            b = refs.vehicles[v]
            buses[v] = {"id": v, "name": str(b.get("no") or ""), "seats": b.get("seats"), "out": [[None, None]] if v in out_all else [[part_v[v], None]] if v in part_v else []}
        return buses.get(v)
    for v in sorted({v for v in bus_of.values() if v}):
        bus(v)
    can = lambda i: i in drivers and bool(drivers[i]["windows"]) and i not in absent and (                         # noqa: E731
        bus_of[i] not in out_all if bus_of[i] else drivers[i]["car_only"])

    # trips
    places_of = {s["id"]: {"id": s["id"], "name": s["name"], **_point(s)} for s in refs.sites.values() if _point(s)}
    zones = {z["id"]: {"id": z["id"], "name": z["name"], **_point(z), "far": bool(z.get("far")), "reserved": bool(z.get("reserved"))} for z in refs.zones.values() if _point(z)}
    trips, locks, was, left_out, duties, seen = [], [], {}, [], {}, []
    for r in rows:
        rid, did, vid, miss = r["id"], r.get("driver_id"), r.get("vehicle_id"), why[r["id"]]
        start, dur, end = r["depart_min"], r["duration_min"], rules.end_min(r)
        if did in absent and begun(r):
            continue                                         # it is behind us
        mine = stays(r) and did not in absent and not (did in drivers and bus_of[did] in out_all and not begun(r))
        if miss and not mine:
            if ours(r) and not r.get("outside"):
                left_out.append({"trip": rid, "code": miss, "ar": LEFT[miss][0], "en": LEFT[miss][1]})
            continue
        if not ours(r) and not mine:
            continue
        was[rid] = [did, vid, start, dur, r.get("locked"), r.get("outside")]
        if mine and vid in refs.vehicles and vid != bus_of.get(did) and vid not in out_all:
            bus(vid)["out"].append([start - hand, end + hand])                   # his usual bus stands still, this one is taken
        if mine and (miss or held_zone(r) or not ours(r)):   # not a trip the engine can plan, but his time and his place are used
            a, z = _point(refs.ends(r).get("first")), _point(refs.ends(r).get("last"))
            if a and z and can(did):
                zones[f"from:{rid}"], places_of[f"to:{rid}"] = {"id": f"from:{rid}", "name": r.get("name") or "", **a}, {"id": f"to:{rid}", "name": "", **z}
                trips.append({"id": rid, "site": f"to:{rid}", "direction": "in", "zones": [f"from:{rid}"], "shift_min": end, "riders": 1, "duration_min": dur,
                              "earliest_start": start, "latest_start": start, "name": r.get("name") or "", "other": not ours(r)})
                locks.append({"trip": rid, "driver": did, "start_min": start, "hand": bool(r.get("locked"))})
                duties.setdefault((did, _window_of(drivers[did], end)), []).append((start, rid))
                continue
            del was[rid]
            if ours(r):
                seen.append(rid)
            if did in drivers:
                drivers[did]["away"].append([start - turn - 30, end + turn + 30])
                if bus(bus_of[did]) and bus_of[did] not in out_all:
                    buses[bus_of[did]]["out"].append([start - hand, end + hand])
            continue
        t = {"id": rid, "site": r["site_id"], "direction": r["direction"], "zones": list(r["zone_ids"]), "shift_min": r["shift_min"], "riders": r["expected"], "name": r.get("name") or ""}
        if late_sheet(r, day):
            t["worth"] = cfg["dispatch"]["early_pct"] / 100
        if mode == "plan":
            starts, minutes = _estimates(refs, r, cfg, wrote) if r.get("duration_est") else (set(), set())
            planned = (start, dur) in {tuple(x) for x in wrote.get(rid, [])}
            told = bool(r.get("pub")) or begun(r) or (mine and planned)
            typed = start not in starts
            if told or dur not in minutes:
                t["duration_min"] = dur
            if typed and not mine:
                t.update(earliest_start=start, latest_start=start)
        else:                                                # the day as people see it now, with the times they see
            told = typed = True
            t["duration_min"] = dur
            s = cfg["sheet"]
            lo, hi = (r["shift_min"] - s["before_min"] - dur - EARLY, r["shift_min"] - s["before_min"] - dur) if r["direction"] == "in" else (r["shift_min"], r["shift_min"] + s["leave_within_min"])
            odd = bool(did) and not lo <= start <= hi
        if mine and not can(did):                            # he has no bus here: his trips stay his, and the engine cannot see how
            del was[rid]
            seen.append(rid)
            continue
        trips.append(t)
        if mine:
            duties.setdefault((did, _window_of(drivers[did], r["shift_min"])), []).append((start, rid))
            if mode == "plan" or r.get("locked") or odd or drivers[did]["only_given"]:
                locks.append({"trip": rid, "driver": did, "start_min": start if told or typed else None, "hand": bool(r.get("locked"))})
        elif not did and (r.get("outside") or r.get("locked")):                  # a person gave it to a vehicle from outside, or wants it to wait
            locks.append({"trip": rid, "driver": None, "open": not r.get("outside"), "hand": True})
    s = {**engine_settings(cfg)}
    used = {z for t in trips for z in t["zones"]} | set()
    at = {t["site"] for t in trips}
    inp = {"sites": [x for k, x in places_of.items() if k in at], "zones": [x for k, x in zones.items() if k in used], "buses": list(buses.values()), "drivers": list(drivers.values()),
           "trips": trips, "locks": locks, "settings": s, "label": day.isoformat()}
    if mode != "plan":                                       # a new plan gets them from lately(), with who did what the last time
        inp["areas"] = [a for a in learn.habits(refs, day) if a["driver"] in drivers]
        inp["usual"] = [u for u in learn.usual(refs, day) if u["driver"] in drivers]
    if mode == "plan" and now is not None:
        _in_time(inp, was, left_out, now + NOTICE_MIN)
    if mode != "plan":
        _exact(inp)
    plan = {"duties": [{"driver": k[0], "window": k[1], "trips": [{"trip": i, "start_min": m} for m, i in sorted(v)]} for k, v in sorted(duties.items())]}
    first = [i for i, x in drivers.items() if base and not night and any(w.get("running") for w in x["windows"]) and not x["absent"]]
    return {"input": json.loads(json.dumps(inp)), "was": was, "left_out": left_out, "plan": plan, "auto": auto, "sites": sorted(here) if here else None,
            "seen": {"others": len(seen), "first_night": len(first), "night_from_list": len({r["driver_id"] for r in before}) if listed and night else 0}}


def late_sheet(r: Optional[dict], day: date) -> bool:
    """One of last night's departures, after 3 AM: this day drives it, but it stands in yesterday's sheet and in yesterday's list."""
    d = ((r or {}).get("sheet") or {}).get("date")
    return bool(d) and d < day.isoformat() and r["direction"] == "out"


def _place(p: Optional[dict]) -> Optional[tuple]:
    p = _point(p)
    return (p["lat"], p["lng"]) if p else None


def _exact(inp: dict) -> None:
    """The day keeps whole minutes, rounded up. Where that is our own estimate, the estimate itself is used: a chain that was made
    to fit does not look a few seconds short afterwards."""
    bare = de.DayInput.from_json({**inp, "trips": [{k: v for k, v in t.items() if k != "duration_min"} for t in inp["trips"]], "locks": []})
    tr = Travel(bare)
    for t, x in zip(bare.trips, inp["trips"]):
        got = trip_times(tr, bare.settings, t)[1]
        if 0 < x["duration_min"] - got < 1:
            x["duration_min"] = got


def _in_time(inp: dict, was: dict, left_out: list, first: int) -> None:
    """The day is running: an open trip starts from `first` on, or it is too late for it."""
    day = de.DayInput.from_json(inp)
    tr, held = Travel(day), {k["trip"] for k in inp["locks"]}
    late = set()
    for t, x in zip(day.trips, inp["trips"]):
        if t.id in held:
            continue
        _p, _d, a, b = trip_times(tr, day.settings, t)
        if b < first:
            late.add(t.id)
            was.pop(t.id)
            left_out.append({"trip": t.id, "code": "too_late", "ar": LEFT["too_late"][0], "en": LEFT["too_late"][1]})
        elif a < first:
            x.update(earliest_start=first, latest_start=b)
    inp["trips"] = [x for x in inp["trips"] if x["id"] not in late]


def _wrote(org_id: str, day: date) -> dict:
    """{trip: [[start, minutes]]} that the applied plans of this day have set."""
    out: dict = {}
    for r in tc.rows(supabase.table("tr_dispatch").select("wrote").eq("org_id", org_id).eq("plan_date", day.isoformat()).not_.is_("applied_at", "null").is_("undone_at", "null")):
        for k, v in (r["wrote"] or {}).items():
            out.setdefault(k, []).append(v)
    return out


def lately(org_id: str, day: date, inp: dict) -> dict:
    """{yesterday, history, areas, usual}: who did these trips the last time, how much each driver has worked, where each of them usually drives
    and what his day usually looks like.
    From the company's own lists and from the days of this system (transport_learn.past)."""
    refs, first = tc.refs(org_id), (day - timedelta(days=LATELY)).isoformat()
    got = [r for r in learn.past(org_id, day) if r["day"] >= first]
    last = learn.last_day(got)
    far = {z["id"] for z in refs.zones.values() if z.get("far")}
    points: dict = {}
    days: dict = {}
    for r in got:
        points[r["driver_id"]] = points.get(r["driver_id"], 0) + (2 if far & set(r["zone_ids"]) else 1)
        days.setdefault(r["driver_id"], set()).add(r["day"])
    known = {d["id"] for d in inp["drivers"]}
    return {"yesterday": [{"site": r["site_id"], "direction": r["direction"], "zones": r["zone_ids"], "shift_min": r["shift_min"], "driver": r["driver_id"]} for r in got if last and r["day"] >= last],
            "history": [{"driver": k, "points": v, "days": len(days[k])} for k, v in sorted(points.items()) if k in known],
            "areas": [a for a in learn.habits(refs, day) if a["driver"] in known],
            "usual": [u for u in learn.usual(refs, day) if u["driver"] in known]}


# ── the engine, in a process of its own ─────────────────────────────────────
def ready() -> None:
    if importlib.util.find_spec("ortools") is None:
        raise tc.bad("محرك التوزيع غير مثبت على هذا الخادم.", "The planning engine is not installed on this server.", 503)


class Stopped(Exception):
    pass


def _plain(inp: dict) -> dict:
    """The input without what this module keeps beside it."""
    return {k: v for k, v in inp.items() if k not in ("carried", "after")}


def engine(job: dict, limit_s: float, tick: Optional[Callable] = None, tell: Optional[Callable] = None) -> dict:
    """Runs python -m dispatch_engine. `tick` is called about once a second and may raise Stopped. `tell` gets each new report of how far it is."""
    job = {**job, "day": _plain(job["day"])}
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in ("SUPABASE", "KEY", "TOKEN", "SECRET", "PASSWORD", "DATABASE"))}
    env["PYTHONHASHSEED"] = "0"                              # the same day gives the same plan, in every process
    if tell:
        job["progress"] = os.path.join(tempfile.gettempdir(), f"dispatch-{uuid.uuid4().hex}.json")
    seen = b""
    p = subprocess.Popen([sys.executable, "-m", "dispatch_engine"], cwd=HERE, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    end, data = time.monotonic() + limit_s, json.dumps(job).encode("utf-8")
    try:
        while True:
            try:
                out, err = p.communicate(data, timeout=1)
                break
            except subprocess.TimeoutExpired:
                data = None
                if time.monotonic() > end:
                    raise TimeoutError(f"no answer after {limit_s:.0f} s")
                if tick:
                    tick()
                if tell:
                    try:
                        with open(job["progress"], "rb") as f:
                            new = f.read()
                        if new != seen:
                            seen = new
                            tell(json.loads(new))
                    except (OSError, ValueError):            # nothing said yet, or it is being written: a second later
                        pass
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
        for x in ("", ".new") if tell else ():
            try:
                os.remove(job["progress"] + x)
            except OSError:
                pass
    if p.returncode or not out:
        raise RuntimeError(f"the engine stopped ({p.returncode}): {err.decode('utf-8', 'replace')[-600:]}")
    return json.loads(out.decode("utf-8"))


_queue: deque = deque()
_wake = threading.Condition()
_stop: set = set()
_thread: Optional[threading.Thread] = None


def _enqueue(job_id: str) -> None:
    global _thread
    with _wake:
        _queue.append(job_id)
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_loop, name="transport-dispatch", daemon=True)
            _thread.start()
        _wake.notify()


def _loop() -> None:
    while True:
        with _wake:
            while not _queue:
                _wake.wait()
            job_id = _queue[0]
        try:
            _work(job_id)
        except Exception as exc:                             # the database was away: the job goes silent and is closed as such
            log.warning("job %s: %s", job_id, str(exc)[:300])
        with _wake:
            _queue.popleft()
            _stop.discard(job_id)


def _set(job_id: str, was: tuple, **f) -> bool:
    return bool(supabase.table("tr_dispatch").update(f).eq("id", job_id).in_("status", list(was)).execute().data)


def _work(job_id: str) -> None:
    now = lambda: tc.now_utc().isoformat()                                                # noqa: E731
    if not _set(job_id, ("queued",), status="running", started_at=now(), beat_at=now()):
        return                                               # cancelled while it waited
    beat = [time.monotonic()]

    def tick() -> None:
        if job_id in _stop:
            raise Stopped
        if time.monotonic() - beat[0] >= BEAT_S:
            beat[0] = time.monotonic()
            try:
                mine = supabase.table("tr_dispatch").update({"beat_at": now()}).in_("id", list(_queue)).in_("status", ["queued", "running"]).execute().data
            except Exception as exc:
                log.warning("job %s: no sign of life written: %s", job_id, str(exc)[:200])
                return
            if not any(r["id"] == job_id for r in mine):
                raise Stopped                                # cancelled from another server

    def tell(what: dict) -> None:                            # for the page that waits; losing one report costs nothing
        try:
            supabase.table("tr_dispatch").update({"progress": what}).eq("id", job_id).eq("status", "running").execute()
        except Exception as exc:
            log.info("job %s: progress not written: %s", job_id, str(exc)[:200])
    try:
        j = tc.rows(supabase.table("tr_dispatch").select("org_id, plan_date, sites, input, was, left_out, summary").eq("id", job_id).limit(1))[0]
        day = {**j["input"], **lately(j["org_id"], date.fromisoformat(j["plan_date"]), j["input"])}
        got = engine({"op": "plan", "day": day}, JOB_S, tick, tell)
        if not got["ok"]:
            raise de.InputError(got["errors"])
        plan = _in_order(got["result"], day)
        if plan["status"] == "failed_check":                 # never offered: it breaks a rule that nobody asked to break
            raise RuntimeError("failed its own check: " + "; ".join(p["en"] for p in plan["check"]["problems"][:5]))
        known = learn.last_day(learn.past(j["org_id"], date.fromisoformat(j["plan_date"])))
        s = _summary(plan, moves(j["was"], day, plan), j["left_out"], {**(j["summary"] or {}), "known_day": known, "cut": not (plan.get("solver") or {}).get("reproducible", True)})
        f = {"status": "done", "input": day, "plan": plan, "summary": {**s, "better": _better(j, job_id, s)}}
    except Stopped:
        _set(job_id, ("queued", "running"), status="cancelled", finished_at=now(), progress=None)
        return
    except Exception as exc:
        log.warning("plan %s failed: %s", job_id, str(exc)[:500])
        f = {"status": "failed", "error": {"ar": "لم يكتمل إعداد الخطة، ولم يتغير شيء في رحلات اليوم. حاول مرة أخرى.",
                                           "en": "The plan could not be made, and nothing in the day was changed. Try again.", "detail": str(exc)[:1500]}}
    _set(job_id, ("running",), finished_at=now(), progress=None, **f)


def _better(j: dict, job_id: str, s: dict) -> Optional[dict]:
    """An earlier proposal for the same trips that gives more of them to the company's drivers, or as many with fewer vehicles from outside. The page says so."""
    out = lambda x: x.get("external_buses", 0) + x.get("external_cars", 0)               # noqa: E731
    got = tc.rows(supabase.table("tr_dispatch").select("id, sites, summary").eq("org_id", j["org_id"]).eq("plan_date", j["plan_date"]).eq("kind", "day").eq("status", "done").neq("id", job_id)
                  .order("created_at", desc=True).limit(20))
    same = [r for r in got if r["summary"] and r["sites"] == j["sites"] and all(r["summary"].get(k) == s.get(k) for k in ("trips", "left_out"))]
    best = max(same, key=lambda r: (r["summary"]["covered"], -out(r["summary"])), default=None)
    if best and (best["summary"]["covered"], -out(best["summary"])) > (s["covered"], -out(s)):
        return {"id": best["id"], "covered": best["summary"]["covered"], "vehicles": out(best["summary"])}
    return None


def _in_order(plan: dict, inp: dict) -> dict:
    """The outside vehicles in the order they get their numbers: those with a trip of the day's own list first, then by their start."""
    late, ext, at = {t["id"] for t in inp["trips"] if "worth" in t}, plan.get("external") or {}, {t["id"]: n for n, t in enumerate(inp["trips"])}
    if ext.get("vehicles"):
        ext["vehicles"].sort(key=lambda v: (all(t["trip"] in late for t in v["trips"]), v["start_min"], at[v["trips"][0]["trip"]]))
    return plan


def _summary(plan: dict, ch: list, left_out: list, seen: Optional[dict]) -> dict:
    """The plan's numbers. A trip whose driver the engine cannot see (he has no bus here) is still one of the day's covered trips."""
    was = seen or {}
    n, seen = plan["summary"], {k: was.get(k) or 0 for k in ("others", "first_night", "night_from_list")}
    kept = {k: was[k] for k in ("known_day", "cut", "better") if was.get(k)}
    return {**n, **seen, **kept, "trips": n["trips"] + seen["others"], "covered": n["covered"] + seen["others"], "plan": plan["status"], "at_least": plan["external"].get("at_least"), "left_out": len(left_out), "changes": len(ch),
            "warnings": len(plan["warnings"]), "locked_notes": sum(n["locked"] and n["code"] != "long_day" for n in plan["check"]["notes"]),    # a person's own choice that is late or outside the hours
            "seconds": (plan.get("solver") or {}).get("seconds")}


# ── asking for a plan, and reading it ───────────────────────────────────────
def _sweep(org_id: str, day: date) -> None:
    """A job whose server went away is closed, so that a new one can be asked for."""
    old = (tc.now_utc() - timedelta(seconds=DEAD_S)).isoformat()
    supabase.table("tr_dispatch").update({"status": "failed", "finished_at": tc.now_utc().isoformat(), "progress": None, "error": {
        "ar": "توقف الخادم قبل أن تكتمل الخطة. اطلبها مرة أخرى.", "en": "The server stopped before the plan was ready. Ask for it again."}}) \
        .eq("org_id", org_id).eq("plan_date", day.isoformat()).in_("status", ["queued", "running"]).lt("beat_at", old).execute()


def _open_day(org_id: str, day: date) -> Optional[int]:
    now, over = clock(org_id, day)
    if over:
        raise tc.bad("انتهى هذا اليوم.", "This day is over.", 409)
    return now


def _decided(org_id: str, day: date) -> dict:
    """{locks, asks}: what a person decided in the last proposal of this day, when it was never put in the day. The next one keeps to it."""
    got = tc.rows(supabase.table("tr_dispatch").select("id, input, applied_at, undone_at").eq("org_id", org_id).eq("plan_date", day.isoformat()).eq("kind", "day").eq("status", "done")
                  .order("created_at", desc=True).limit(1))
    if not got or (got[0]["applied_at"] and not got[0]["undone_at"]):
        return {"locks": [], "asks": []}
    first = _first_input({**got[0], "kind": "day"}).get("carried") or {}
    return {"locks": [k for k in got[0]["input"]["locks"] if k.get("hand")], "asks": [*(first.get("asks") or []), *(a for a in _asked(got[0]["id"]) if a["kind"] in ("driver_absent", "bus_broken"))]}


def _asked(pid: str) -> list:
    """Everything that was asked of a proposal, one correction after another."""
    return [a for s in tc.rows(supabase.table("tr_dispatch_steps").select("n, ask").eq("dispatch_id", pid).order("n")) for a in s["ask"]]


def _carry(inp: dict, was: dict, kept: Optional[dict]) -> dict:
    """The input with those decisions in it. One that no longer has its trip or its driver is dropped."""
    if not kept or not (kept["locks"] or kept["asks"]):
        return inp
    drivers, buses, open_ = {d["id"]: d for d in inp["drivers"]}, {b["id"]: b for b in inp["buses"]}, {t["id"]: t for t in inp["trips"]}
    for a in kept["asks"]:
        if a["kind"] == "driver_absent" and a["driver"] in drivers:
            d = drivers[a["driver"]]
            if a.get("from_min") is None:
                d["absent"] = True
            elif [a["from_min"], a.get("to_min")] not in d["away"]:
                d["away"].append([a["from_min"], a.get("to_min")])
        elif a["kind"] == "bus_broken" and a["bus"] in buses and [a.get("from_min"), a.get("to_min")] not in buses[a["bus"]]["out"]:
            buses[a["bus"]]["out"].append([a.get("from_min"), a.get("to_min")])
    locks = {k["trip"]: k for k in inp["locks"]}
    gone = {a["driver"]: a["from_min"] for a in kept["asks"] if a["kind"] == "driver_absent" and a.get("from_min") is not None}
    for k in kept["locks"]:
        i, did, d = k["trip"], k.get("driver"), drivers.get(k.get("driver"))
        if i not in open_ or i not in was or (locks.get(i) or {}).get("hand") or did and not (d and d["windows"] and not d["absent"]):
            continue
        if did not in gone or was[i][2] + was[i][3] <= gone[did]:
            t, s = open_[i], inp["settings"]                 # he chose the driver; the time was ours, and a new sheet may have made the trip shorter
            early = did and k.get("start_min") is not None and t["direction"] == "in" and k["start_min"] < t["shift_min"] - s["arrive_before_min"] - EARLY - was[i][3]
            locks[i] = {**k, "start_min": None} if early else k
    return {**inp, "locks": list(locks.values())}


def start(org_id: str, day: date, user: dict, keep: str = "given", sites: Optional[list] = None) -> dict:
    """Asks for a plan. Asking twice gives the one that is already being made. sites: only for this plan; None = what the company chose."""
    ready()
    now, over = clock(org_id, day)
    now = None if over else now                              # a past day may be planned, to look at; it cannot be applied
    _sweep(org_id, day)
    b = build(org_id, day, keep=keep, now=now, fresh=True, sites=sites)
    kept = _decided(org_id, day)
    b["input"] = _carry(b["input"], b["was"], kept)
    if not set(b["was"]) - {k["trip"] for k in b["input"]["locks"]}:
        raise tc.bad("لا توجد رحلات تنتظر سائقًا في هذا اليوم.", "No trip of this day is waiting for a driver.", 409)
    if not any(not d["only_given"] and not d["absent"] for d in b["input"]["drivers"]):
        raise tc.bad("اكتب ساعات عمل السائقين أولًا.", "Write the drivers' working hours first.", 409)
    try:
        de.DayInput.from_json(b["input"])
    except de.InputError as e:
        log.warning("input of %s %s: %s", org_id, day, e)
        raise tc.bad("في بيانات اليوم شيء لا يستطيع المحرك قراءته.", f"The engine cannot read this day's data: {e}", 422)
    who = tc.actor(user)
    row = {"id": str(uuid.uuid4()), "org_id": org_id, "plan_date": day.isoformat(), "keep": keep, "sites": b["sites"], "now_min": now, "input": {**b["input"], "carried": kept}, "was": b["was"],
           "left_out": b["left_out"], "summary": b["seen"], "created_by": who["id"], "created_by_name": who["name"]}
    try:
        supabase.table("tr_dispatch").insert(row).execute()
    except Exception as exc:
        if "tr_dispatch_one_idx" not in str(exc):
            raise
        got = tc.rows(supabase.table("tr_dispatch").select("id, status, keep, left_out").eq("org_id", org_id).eq("plan_date", day.isoformat()).in_("status", ["queued", "running"]).limit(1))
        if not got:
            raise tc.bad("حاول مرة أخرى.", "Try again.", 409)
        return {**got[0], "already": True}
    _enqueue(row["id"])
    return {"id": row["id"], "status": "queued", "keep": keep, "sites": b["sites"], "left_out": b["left_out"], "already": False}


def of_day(org_id: str, day: date) -> list:
    _sweep(org_id, day)
    return tc.rows(supabase.table("tr_dispatch").select(HEAD).eq("org_id", org_id).eq("plan_date", day.isoformat()).order("created_at", desc=True).limit(50))


def before_asking(org_id: str, day: date) -> dict:
    """What a person should know before asking for a plan. late: {n, of}, the trips of this running day that a plan would leave out because
    their time has passed; hours: the drivers whose written hours are far from the ones they really had."""
    now, over = clock(org_id, day)
    refs, cfg = tc.refs(org_id), tc.settings(org_id)["sheet"]
    here, rows = scope(refs), [r for r in tp.get_day(org_id, day).rows.values() if rules.live(r)]
    open_ = [r for r in rows if r.get("site_id") and (here is None or r["site_id"] in here) and not r.get("driver_id") and not r.get("outside")]
    latest = lambda r: r["depart_min"] + (cfg["leave_within_min"] if r["direction"] == "out" else 0)                # noqa: E731
    late = 0 if now is None or over else sum(latest(r) < now + NOTICE_MIN for r in open_)
    return {"late": {"n": late, "of": len(open_)} if late else None, "hours": [] if over or not refs.sites else learn.gaps(refs, day)}


def _read(org_id: str, pid: str, cols: str = "*") -> dict:
    r = tc.rows(supabase.table("tr_dispatch").select(cols).eq("org_id", org_id).eq("id", pid).limit(1))
    tc.need(bool(r), 404, "This plan does not exist.")
    return r[0]


def one(org_id: str, pid: str) -> dict:
    """A plan with everything in it, what applying it would change, and whether the day is still what it was made from."""
    r = _read(org_id, pid, f"{HEAD}, left_out, beat_at")
    day = date.fromisoformat(r["plan_date"])
    if r["status"] in ("queued", "running"):
        _sweep(org_id, day)
        r = _read(org_id, pid, WORKING)
    if r["status"] != "done":
        return r
    return _full(org_id, day, {**r, **_read(org_id, pid, "input, was, plan")})


def _full(org_id: str, day: date, r: dict) -> dict:
    x = {k: r[k] for k in ("input", "was")}
    out = {**{k: v for k, v in r.items() if k not in x}, "changes": moves(x["was"], x["input"], r["plan"]), "outside": _outside(x["input"])}
    if r["kind"] == "day":
        out["steps"] = tc.rows(supabase.table("tr_dispatch_steps").select("n, ask, created_at, created_by_name").eq("dispatch_id", r["id"]).order("n"))
    there = tp.get_day(org_id, day).rows
    if x["was"] and not any(i in there and rules.live(there[i]) for i in x["was"]):
        return {**out, "gone": True, "usable": {"ok": False, "code": "gone", "ar": "حُذف شيت هذه الخطة أو رُفع مكانه شيت آخر، فلا يمكن عرض رحلاتها.",
                                                "en": "The sheet of this plan was removed or replaced, so its trips cannot be shown."}}
    if not r["applied_at"] or r["undone_at"]:
        out["usable"] = _usable(org_id, day, r, out["changes"], fresh=False)
    return out


def _outside(inp: dict) -> list:
    """The trips a person gave to a vehicle from outside."""
    return [k["trip"] for k in _locks(inp) if not k.get("driver") and not k.get("open")]


def _locks(inp: dict) -> list:
    """What stays, with what a change has added to it (its input keeps the day as it was asked about)."""
    return inp.get("after") or inp["locks"]


def cancel(org_id: str, pid: str) -> dict:
    r = _read(org_id, pid, "id, status")
    if r["status"] in ("queued", "running"):
        _stop.add(pid)
        _set(pid, ("queued", "running"), status="cancelled", finished_at=tc.now_utc().isoformat(), progress=None)
    return _read(org_id, pid, HEAD)


# ── from a plan to the day ──────────────────────────────────────────────────
def moves(was: dict, inp: dict, plan: dict) -> list:
    """[{id, set, was}]: what the plan changes in the day's trips, and nothing that stays the same."""
    own = {t["id"] for t in inp["trips"] if t.get("duration_min") is not None}            # a length that came from the day stays
    lock, held = {k["trip"]: k for k in _locks(inp)}, set(plan.get("reserved") or [])
    given = {x["trip"]: (d, x) for d in plan["duties"] for x in d["trips"]}
    out = []
    for i, w in was.items():
        w = [*w, None, None][:len(FIELDS)]
        did, vid, start, dur = w[:4]
        k = lock.get(i) or {}
        hand = bool(k.get("hand"))
        if i in given:
            d, x = given[i]
            keeps_bus = x.get("locked") and did == d["driver"] and vid
            new = [d["driver"], vid if keeps_bus or not d["bus"] else d["bus"], int(x["start_min"]), dur if i in own else int(max(5, min(480, x["end_min"] - x["start_min"]))), hand, False]
        elif i in held:
            continue
        else:                                                # nobody has it: a person said so, or the driver it had cannot do it and nobody else can
            new = [None, None, start, dur, hand, hand and not k.get("driver") and not k.get("open")]
        s = {f: b for f, a, b in zip(FIELDS, w, new) if (bool(a) if f in ("locked", "outside") else a) != b}
        if s:
            out.append({"id": i, "set": s, "was": dict(zip(FIELDS, w))})
    return out


def _usable(org_id: str, day: date, r: dict, ch: list, fresh: bool = True) -> dict:
    """{ok} or {ok: false, code, ar, en, trips, drivers}: may this plan still go into the day?"""
    no = lambda code, ar, en, **x: {"ok": False, "code": code, "ar": ar, "en": en, **x}                          # noqa: E731
    now, over = clock(org_id, day)
    if over:
        return no("over", "انتهى هذا اليوم. الخطة للاطلاع فقط.", "This day is over. The plan is only to look at.")
    b = build(org_id, day, keep=r["keep"], now=r["now_min"], mode="plan" if r["kind"] == "day" else "change", fresh=fresh, sites=r["sites"] or [])
    first = _first_input(r)
    a, z = _facts(first), _facts(_carry(b["input"], b["was"], first.get("carried")))
    diff = {k: sorted(i for i in {*a[k], *z[k]} if a[k].get(i) != z[k].get(i)) for k in a}
    trips = sorted({*diff["trips"], *diff["locks"], *(i for i in r["was"] if i in b["was"] and list(b["was"][i]) != list(r["was"][i]))})
    if trips or any(diff.values()):
        return no("changed", "تغيرت بيانات اليوم بعد إعداد هذه الخطة. اطلب خطة جديدة.", "The day was changed after this plan was made. Ask for a new one.",
                  trips=trips, drivers=diff["drivers"], buses=diff["buses"], settings=bool(diff["settings"]))
    if now is not None:
        past = sorted(c["id"] for c in ch if c["set"].get("depart_min", c["was"]["depart_min"]) <= now)
        if past:
            return no("too_late", "بدأ موعد بعض رحلات هذه الخطة. اطلب خطة جديدة.", "Some trips of this plan should have started by now. Ask for a new one.", trips=past)
    return {"ok": True}


def _first_input(r: dict) -> dict:
    """What the plan was made from, before a person corrected it."""
    got = tc.rows(supabase.table("tr_dispatch_steps").select("input:before->input").eq("dispatch_id", r["id"]).order("n").limit(1)) if r["kind"] == "day" else []
    return got[0]["input"] if got else r["input"]


def _facts(inp: dict) -> dict:
    """What a plan stands on, without names and without what only makes it nicer."""
    by = lambda k, i="id": {x[i]: {a: b for a, b in x.items() if a not in ("name", "worth")} for x in inp.get(k) or []}         # noqa: E731
    return {"trips": by("trips"), "drivers": by("drivers"), "buses": by("buses"), "locks": by("locks", "trip"), "zones": by("zones"), "sites": by("sites"), "settings": inp["settings"]}


def _send(org_id: str, day: date, pid: str, who: dict, changes: list, **p) -> dict:
    got = tc.rpc("tr_dispatch_apply", {"p": {"org": org_id, "id": pid, "date": day.isoformat(), "batch": str(uuid.uuid4()), "actor": who["id"], "actor_name": who["name"],
                                             "changes": changes, **p}})
    tp.forget_day(org_id, day)
    if not got.get("ok"):
        said = {"applied": ("هذه الخطة مطبقة بالفعل.", "This plan is already in the day."), "not_applied": ("هذه الخطة غير مطبقة.", "This plan is not in the day."),
                "not_ready": ("هذه الخطة غير جاهزة.", "This plan is not ready.")}.get(got.get("code"))
        raise tc.bad(*(said or ("غيّر شخص آخر بعض هذه الرحلات. لم يتغير شيء.", "Somebody else changed some of these trips. Nothing was written.")), 409)
    return {"ok": True, "batch": got["batch"], "revision": got["revision"], "changed": len(got["rows"])}


def apply(org_id: str, pid: str, user: dict) -> dict:
    """The person's yes. Nobody is told: publishing is another step."""
    r = _read(org_id, pid)
    day = date.fromisoformat(r["plan_date"])
    if r["status"] != "done":
        raise tc.bad("هذه الخطة غير جاهزة.", "This plan is not ready.", 409)
    if r["applied_at"] and not r["undone_at"]:
        raise tc.bad("هذه الخطة مطبقة بالفعل.", "This plan is already in the day.", 409)
    ch = moves(r["was"], r["input"], r["plan"])
    ok = _usable(org_id, day, r, ch)
    if not ok["ok"]:
        raise tc.HTTPException(409, detail=ok)
    if not ch:
        raise tc.bad("هذه الخطة لا تغير شيئًا.", "This plan changes nothing.", 409)
    new = {c["id"]: {**c["was"], **c["set"]} for c in ch}
    asks = r["ask"] or [*((_first_input(r).get("carried") or {}).get("asks") or []), *_asked(pid)]
    off = _absences(tc.refs(org_id), day, asks)
    got = _send(org_id, day, pid, tc.actor(user), [{**c, "was": {**c["was"], "status": "planned"}} for c in ch], source="auto", note="dispatch",
                wrote={i: [v["depart_min"], v["duration_min"]] for i, v in new.items()}, absences=off)
    if off:
        tc.forget(org_id)
    try:
        _outsiders().take(org_id, day, (r["plan"].get("external") or {}).get("vehicles") or [], user["id"])
    except Exception as exc:                                 # the day is written; its vehicles are worked out again when somebody looks
        log.warning("outside vehicles of %s %s: %s", org_id, day, str(exc)[:300])
    return got


def _outsiders():
    import transport_hired                                   # it builds on this module
    return transport_hired


def _absences(refs: tc.Refs, day: date, asks: list) -> list:
    """Whoever this plan was made without is off from now on, where the system keeps that. What is written already is not written twice."""
    out: dict = {}
    for a in asks:
        kind, i = {"driver_absent": ("driver", a.get("driver")), "bus_broken": ("vehicle", a.get("bus"))}.get(a["kind"], (None, None))
        if not kind or refs.absence(kind, i, day, a.get("from_min")) or a.get("from_min") is not None and refs.off_since(kind, i, day) == a["from_min"]:
            continue
        old = out.get((kind, i))
        if old is None or old["from_min"] is not None and (a.get("from_min") is None or a["from_min"] < old["from_min"]):
            out[(kind, i)] = {"kind": kind, "subject_id": i, "from_date": day.isoformat(), "to_date": day.isoformat(), "from_min": a.get("from_min"),
                              "reason": a.get("reason") or ("excused" if kind == "driver" else "repair")}
    return list(out.values())


def undo(org_id: str, pid: str, user: dict) -> dict:
    """The day goes back to what it was before this plan, unless somebody has changed one of its trips since.
    What was corrected after a plan of the whole day goes with it, the last correction first."""
    r = _read(org_id, pid, "id, kind, plan_date, batch_id, applied_at, undone_at")
    if not r["applied_at"] or r["undone_at"]:
        raise tc.bad("هذه الخطة غير مطبقة.", "This plan is not in the day.", 409)
    got = tc.all_rows(lambda: supabase.table("tr_changes").select("id, plan_id, before, after, reverted_by").eq("org_id", org_id).eq("batch_id", r["batch_id"]).order("id"))
    if any(c["reverted_by"] for c in got):
        raise tc.bad("تم التراجع عن هذه الخطة بالفعل.", "This plan was already undone.", 409)
    if r["kind"] == "day":
        for x in tc.rows(supabase.table("tr_dispatch").select("id").eq("org_id", org_id).eq("plan_date", r["plan_date"]).eq("kind", "change").gt("applied_at", r["applied_at"])
                         .is_("undone_at", "null").order("applied_at", desc=True)):
            undo(org_id, x["id"], user)
    day = date.fromisoformat(r["plan_date"])
    fixed = _outsiders().release(org_id, day, user, None if r["kind"] == "day" else {c["plan_id"] for c in got})     # what a name has fixed would stand in the way
    back = [{"id": c["plan_id"], "set": c["before"], "was": c["after"]} for c in got]
    try:
        res = _send(org_id, day, pid, tc.actor(user), back, undo=True, source="undo", note=r["batch_id"])
    except Exception:
        _outsiders().hold(org_id, day, user, fixed)
        raise
    tc.forget(org_id)                                        # whoever was written as off with it is back
    if r["kind"] == "day":
        _outsiders().clear(org_id, day)
    return res


# ── a person corrects a proposal before it is applied ───────────────────────
def _replan(org_id: str, day: date, inp: dict, plan: dict, asks: list, now: Optional[int]) -> dict:
    """The engine's answer to `asks`, or an error a person can read."""
    try:
        got = engine({"op": "replan", "day": inp, "plan": plan, "change": [{k: v for k, v in a.items() if k != "reason"} for a in asks], "now_min": now}, 90)
        if not got["ok"]:
            raise de.InputError(got["errors"])
    except de.InputError as e:
        log.warning("change on %s %s: %s", org_id, day, e)
        raise tc.bad("لا يمكن تنفيذ هذا الطلب على خطة اليوم.", f"This cannot be done on the day's plan: {e}", 422)
    except (TimeoutError, RuntimeError) as e:
        log.warning("change on %s %s: %s", org_id, day, str(e)[:500])
        raise tc.bad("لم يكتمل الحساب. حاول مرة أخرى.", "The answer was not ready in time. Try again.", 503)
    res = got["result"]
    _in_order(res["plan"], res["day"])
    if res["status"] == "failed_check":
        log.warning("change on %s %s failed its check: %s", org_id, day, json.dumps(res["plan"]["check"]["problems"][:5], ensure_ascii=False)[:1500])
        raise tc.bad("لم يجد المحرك حلًا سليمًا. وزّع الرحلات المفتوحة بنفسك.", "The engine found no sound answer. Hand the open trips out yourself.", 422)
    return res


def _proposal(org_id: str, pid: str) -> tuple:
    """A finished plan of a day that is not in the day yet, and may still go into it."""
    r = _read(org_id, pid)
    day = date.fromisoformat(r["plan_date"])
    if r["status"] != "done" or r["kind"] != "day":
        raise tc.bad("هذه الخطة غير جاهزة.", "This plan is not ready.", 409)
    if r["applied_at"] and not r["undone_at"]:
        raise tc.bad("هذه الخطة مطبقة بالفعل. عدّل خطة اليوم نفسها.", "This plan is already in the day. Change the day itself.", 409)
    return r, day


def _step(p: dict) -> None:
    got = tc.rpc("tr_dispatch_step", {"p": p})
    if not got.get("ok"):
        raise tc.bad("غيّر شخص آخر هذه الخطة. حدّث الصفحة.", "Somebody else changed this plan. Refresh the page.", 409)


_shown: dict = {}                # proposal or day -> (what was asked, …, the answer a person is looking at): their yes needs no second search


def _keep_shown(key: tuple, x: tuple) -> None:
    if len(_shown) > 20:
        _shown.clear()
    _shown[key] = x


def revise(org_id: str, pid: str, user: dict, asks: list, look: bool = False) -> dict:
    """The proposal with this correction in it. Only what is affected is worked out again, and the step can be taken back.
    look: only to see it; the proposal stays as it is."""
    ready()
    r, day = _proposal(org_id, pid)
    ok = _usable(org_id, day, r, moves(r["was"], r["input"], r["plan"]), fresh=False)
    if not ok["ok"]:
        raise tc.HTTPException(409, detail=ok)
    steps = tc.rows(supabase.table("tr_dispatch_steps").select("n").eq("dispatch_id", pid).order("n", desc=True).limit(1))
    n, now = (steps[0]["n"] if steps else 0) + 1, _open_day(org_id, day)
    key = (n, *_same(asks, now))
    hit = _shown.pop((org_id, pid), None)
    res = hit[1] if hit and hit[0] == key else _replan(org_id, day, r["input"], r["plan"], asks, now)
    plan, inp = {**res["plan"], "solver": r["plan"].get("solver") or {}}, res["day"]
    r.update(input=inp, plan=plan, summary=_summary(plan, moves(r["was"], inp, plan), r["left_out"], r["summary"]))
    if look:
        _keep_shown((org_id, pid), (key, res))
        return {"look": True, "moves": res["moves"], "difference": res["summary"], "notes": res["warnings"], "problems": plan["check"]["problems"], "summary": r["summary"]}
    who = tc.actor(user)
    _step({"org": org_id, "id": pid, "n": n, "ask": asks, "input": inp, "plan": plan, "summary": r["summary"], "actor": who["id"], "actor_name": who["name"]})
    return {**_full(org_id, day, r), "moves": res["moves"], "difference": res["summary"], "notes": res["warnings"]}


def back(org_id: str, pid: str) -> dict:
    """The last correction is taken back: the proposal is exactly what it was before it."""
    _r, _day = _proposal(org_id, pid)
    if not _asked(pid):                                      # pressed once more than there are corrections
        raise tc.bad("لا يوجد تعديل للتراجع عنه.", "There is no change to undo.", 409)
    _step({"org": org_id, "id": pid, "back": True})
    return one(org_id, pid)


# ── the day is planned and something happens ────────────────────────────────
def _applied(org_id: str, day: date) -> Optional[dict]:
    """The last plan of the whole day that is in it now."""
    got = tc.rows(supabase.table("tr_dispatch").select("id, sites, applied_at, applied_by_name, summary, external:plan->external").eq("org_id", org_id).eq("plan_date", day.isoformat()).eq("kind", "day")
                  .not_.is_("applied_at", "null").is_("undone_at", "null").order("applied_at", desc=True).limit(1))
    return got[0] if got else None


def _day_sites(got: Optional[dict]) -> Optional[list]:
    """The sites this day is about: those of the plan that is in it, or the company's choice."""
    return None if got is None else got["sites"] or []


def _hired(org_id: str, day: date, got: Optional[dict]) -> dict:
    """The outside vehicles of the day as it stands: the count after a change goes on from them."""
    return _outsiders().external(_outsiders().of_day(org_id, day), tp.get_day(org_id, day).rows) if got else {}


def _same(asks: list, now: Optional[int]) -> tuple:
    return json.dumps([{k: v for k, v in a.items() if k != "reason"} for a in asks], sort_keys=True), None if now is None else now // 5


def change(org_id: str, day: date, user: dict, asks: list, look: bool = False) -> dict:
    """What to do about it, kept as a plan of its own that can be applied. With no `asks`: cover for whoever is written as off.
    look: only to see it. A yes to the same question then keeps what was seen (applying it checks the day again)."""
    ready()
    now, key = _open_day(org_id, day), (org_id, day.isoformat())
    hit, asked = _shown.pop(key, None), _same(asks, now)
    if not look and hit and hit[0] == asked and time.monotonic() - hit[1] < 600:
        row, out = hit[2], hit[3]
        supabase.table("tr_dispatch").insert({**row, "input": {**row["input"], "asked": asks}, "ask": [{**a, **({"reason": b["reason"]} if b.get("reason") else {})} for a, b in zip(row["ask"], [*asks, *([{}] * len(row["ask"]))])]}).execute()
        return out
    got = _applied(org_id, day)
    b = build(org_id, day, now=now, mode="change", fresh=True, sites=_day_sites(got))
    b["plan"]["external"] = _hired(org_id, day, got)
    asks = [*asks, *(a for a in b["auto"] if not any(x.get("driver") == a.get("driver") and x.get("bus") == a.get("bus") and x["kind"] == a["kind"] for x in asks))]
    if not asks:
        raise tc.bad("لا يوجد سائق أو باص متوقف عليه رحلات في هذا اليوم.", "No driver or bus that is off has trips this day.", 409)
    if not b["plan"]["duties"] and not all(a["kind"].startswith("trip_") for a in asks):
        raise tc.bad("لم توزع رحلات هذا اليوم بعد.", "This day has not been handed out yet.", 409)
    inp = b["input"]
    try:
        touched = {a.get("driver") for a in asks} | {d["id"] for d in inp["drivers"] if d["bus"] in {a.get("bus") for a in asks if a.get("bus")}}
        odd = {p["driver"] for p in de.check_plan(inp, _whole(b["plan"], inp))["problems"] if p["driver"]} - touched
    except de.InputError as e:
        log.warning("change on %s %s: %s", org_id, day, e)
        raise tc.bad("لا يمكن تنفيذ هذا الطلب على خطة اليوم.", f"This cannot be done on the day's plan: {e}", 422)
    have = {k["trip"] for k in inp["locks"]}                 # a person chose what the engine would not: it is not the engine's to undo
    locks = [*inp["locks"], *({"trip": x["trip"], "driver": d["driver"], "start_min": x["start_min"]} for d in b["plan"]["duties"] if d["driver"] in odd for x in d["trips"] if x["trip"] not in have)]
    res = _replan(org_id, day, {**inp, "locks": locks}, b["plan"], asks, now)
    plan = {**res["plan"], "moves": res["moves"], "touched": res["drivers"], "difference": res["summary"], "notes": res["warnings"]}
    ch, who, t = moves(b["was"], res["day"], plan), tc.actor(user), tc.now_utc().isoformat()
    row = {"id": str(uuid.uuid4()), "org_id": org_id, "plan_date": day.isoformat(), "kind": "change", "status": "done", "sites": b["sites"], "now_min": now, "ask": asks,
           "input": {**inp, "after": res["day"]["locks"]}, "was": b["was"], "left_out": b["left_out"], "plan": plan,
           "summary": {**_summary(plan, ch, b["left_out"], b["seen"]), "difference": res["summary"]}, "created_by": who["id"], "created_by_name": who["name"],
           "started_at": t, "finished_at": t}
    out = {**{k: row[k] for k in ("id", "status", "kind", "ask", "now_min", "left_out", "summary")}, "moves": res["moves"], "drivers": res["drivers"], "difference": res["summary"], "notes": res["warnings"], "changes": ch,
           "problems": [p for p in plan["check"]["problems"] if set(p["trips"]) & {c["id"] for c in ch}]}
    if look:
        _keep_shown(key, (asked, time.monotonic(), row, out))
        return {**out, "id": None, "look": True}
    supabase.table("tr_dispatch").insert(row).execute()
    return out


_live: dict = {}


def live(org_id: str, day: date) -> dict:
    """The day as it stands now, read like a plan: what each driver has, what is open and why, what breaks a rule."""
    ready()
    now, over = clock(org_id, day)
    got, refs, d = _applied(org_id, day), tc.refs(org_id), tp.get_day(org_id, day)
    hired = _hired(org_id, day, got)
    key = (d.revision, refs.version, (got or {}).get("id"), None if now is None else now // 5, json.dumps(tc.settings(org_id), sort_keys=True))
    hit = _live.get((org_id, day))
    if not hit or hit[0] != key:
        b = build(org_id, day, now=None if over else now, mode="as_is", sites=_day_sites(got))
        b["plan"]["external"] = hired
        try:
            res = engine({"op": "look", "day": b["input"], "plan": b["plan"]}, 60)
            if not res["ok"]:
                raise de.InputError(res["errors"])
        except (de.InputError, TimeoutError, RuntimeError) as e:
            log.warning("look at %s %s: %s", org_id, day, str(e)[:500])
            raise tc.bad("تعذرت قراءة هذا اليوم الآن. حاول مرة أخرى.", "This day cannot be read right now. Try again.", 503)
        plan = res["result"]
        if len(_live) > 30:
            _live.clear()
        hit = _live[(org_id, day)] = (key, {"id": None, "plan_date": day.isoformat(), "kind": "live", "status": "done", "sites": b["sites"], "plan": plan, "left_out": b["left_out"], "changes": [],
                                            "outside": _outside(b["input"]), "summary": _summary(plan, [], b["left_out"], b["seen"]), "revision": d.revision})
    x = hit[1]
    if got:                                                  # with the numbers and the names people see
        x = {**x, "plan": {**x["plan"], "external": {**x["plan"]["external"], **hired}}, "summary": {**x["summary"], "external_buses": hired["buses"], "external_cars": hired["cars"]}}
    return {**x, "applied": got and {k: got[k] for k in ("id", "applied_at", "applied_by_name")}, "over": over, "minute": None if over else now}


def _whole(plan: dict, inp: dict) -> dict:
    """The day as it stands, in the shape the checker reads."""
    dur, bus = {t["id"]: t["duration_min"] for t in inp["trips"]}, {d["id"]: d["bus"] for d in inp["drivers"]}
    given = {x["trip"] for d in plan["duties"] for x in d["trips"]}
    out = {k["trip"] for k in inp["locks"] if k.get("driver") is None and not k.get("open")}
    held = {z["id"] for z in inp["zones"] if z.get("reserved")}
    kept = [t["id"] for t in inp["trips"] if held & set(t["zones"])]
    return {"duties": [{**d, "bus": bus[d["driver"]], "trips": [{**x, "end_min": x["start_min"] + math.ceil(dur[x["trip"]])} for x in d["trips"]]} for d in plan["duties"]],
            "uncovered": [{"trip": t["id"]} for t in inp["trips"] if t["id"] not in given and t["id"] not in out and t["id"] not in kept], "outside": sorted(out - set(kept)), "reserved": kept}


def _who(b: dict, trip_id: str, limit: int, now: Optional[int]) -> dict:
    left = next((x for x in b["left_out"] if x["trip"] == trip_id), None)
    if left:
        raise tc.HTTPException(422, detail=left)
    tc.need(any(t["id"] == trip_id for t in b["input"]["trips"]), 404, "This trip is no longer in the plan.")
    return de.candidates(_plain(b["input"]), b["plan"], trip_id, limit, now)


def candidates(org_id: str, day: date, trip_id: str, limit: int = 3) -> dict:
    """Who can take this trip in the day as it stands."""
    now = _open_day(org_id, day)
    return _who(build(org_id, day, now=now, mode="as_is", sites=_day_sites(_applied(org_id, day))), trip_id, limit, now)


def candidates_in(org_id: str, pid: str, trip_id: str, limit: int = 3) -> dict:
    """Who can take this trip in a proposal."""
    r = _read(org_id, pid, "plan_date, status, left_out, input, plan")
    if r["status"] != "done":
        raise tc.bad("هذه الخطة غير جاهزة.", "This plan is not ready.", 409)
    return _who(r, trip_id, limit, _open_day(org_id, date.fromisoformat(r["plan_date"])))
