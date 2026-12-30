"""TRANSPORT MODULE — the dispatch engine on the company's own saved day.

  build(...)       what is saved -> what the engine reads (dispatch_engine/model.py)
  start(...)       asks for a plan of the day; it is made in the background, one at a time on this server
  change(...)      something happened (a driver is off, late, a bus broke): only the difference, in seconds
  candidates(...)  who can take one trip
  apply / undo     puts a finished plan in the day, or takes it out again: one batch, all of it or nothing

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
import threading
import time
import uuid
from collections import deque
from datetime import date, timedelta
from typing import Callable, Optional

import dispatch_engine as de
import transport_core as tc
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
from database import supabase
from dispatch_engine.travel import Travel, trip_times

log = logging.getLogger("transport_dispatch")

HERE = os.path.dirname(os.path.abspath(__file__))
FIELDS = ("driver_id", "vehicle_id", "depart_min", "duration_min")
NOTICE_MIN = 30              # a plan made while the day is running gives nobody a new trip sooner than this
LATELY = 14                  # days looked back at: who usually does a trip, and who worked how much
BEAT_S, DEAD_S = 10, 120     # a job says it is alive this often; silent for this long, its server is gone
JOB_S = 480                  # longer than the engine ever takes
HEAD = "id, plan_date, kind, status, keep, now_min, ask, summary, error, created_at, created_by, created_by_name, started_at, finished_at, applied_at, applied_by_name, batch_id, undone_at"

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


def _windows(refs: tc.Refs, d: dict, day: date, before: list, cut: int, turn: float) -> list:
    """His hours as this plan day sees them. A night driver also has the end of last night: where it left him, and since when he has worked."""
    h = _hours(d)
    if not h:
        return []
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
    return wins


def _window_of(d: dict, minute: float) -> int:
    """Which of a driver's windows a shift belongs to."""
    edge = lambda x, i: x[i] if isinstance(x, (list, tuple)) else x                      # noqa: E731    a pair ("8 or 9") or one number
    far = lambda w: max(edge(w["from_shift"], 0) - minute, minute - edge(w["to_shift"], 1), 0)       # noqa: E731
    return min(range(len(d["windows"])), key=lambda i: (far(d["windows"][i]), i))


def build(org_id: str, day: date, *, keep: str = "given", now: Optional[int] = None, mode: str = "plan", fresh: bool = False) -> dict:
    """{input, was, left_out, plan, auto}

    keep   'given': a trip that has a driver keeps him; 'locked': only the locked ones do.
    mode   'plan'    for a new plan: what stays is a lock
           'as_is'   for a question about the day as it stands: what each driver has is in `plan`
           'change'  the same, and a driver or bus that is off but still has trips is kept in, with the news in `auto`"""
    refs, d = tc.refs(org_id, fresh=fresh), tp.get_day(org_id, day, fresh=fresh)
    before = [r for r in tp.get_day(org_id, day - timedelta(days=1), fresh=fresh).rows.values() if rules.live(r) and r.get("driver_id")]
    after = [r for r in tp.get_day(org_id, day + timedelta(days=1), fresh=fresh).rows.values() if rules.live(r) and r.get("driver_id")]
    cfg = tc.settings(org_id)
    cut, turn = cfg["sheet"]["cutoff_min"], float(cfg["turnaround_min"])
    hand = cfg["dispatch"]["handover_min"]
    wrote = _wrote(org_id, day) if mode == "plan" else {}
    rows = sorted((r for r in d.rows.values() if rules.live(r)), key=lambda r: (r["depart_min"], r["id"]))
    begun = lambda r: now is not None and bool(r.get("driver_id")) and r["depart_min"] <= now                    # noqa: E731
    off_d = lambda i: refs.driver_off(i, day)                                                                     # noqa: E731
    off_v = lambda i: refs.vehicle_off(i, day)                                                                    # noqa: E731
    why = {r["id"]: _missing(refs, r, cfg) for r in rows}
    held_zone = lambda r: any((refs.zones.get(z) or {}).get("reserved") for z in r.get("zone_ids") or [])         # noqa: E731
    stays = lambda r: bool(r.get("driver_id")) and (mode != "plan" or keep == "given" or bool(r.get("locked")) or begun(r) or bool(why[r["id"]]) or held_zone(r))    # noqa: E731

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
    if mode == "change":                                     # what they have must be given to others, so the engine has to see it first
        auto = [{"kind": "driver_absent", "driver": i} for i in sorted(absent & working)]
        auto += [{"kind": "bus_broken", "bus": v} for v in sorted(out_all) if any(bus_of[i] == v for i in working - absent)]
        absent -= {c["driver"] for c in auto if "driver" in c}
        out_all -= {c["bus"] for c in auto if "bus" in c}

    # drivers and buses
    end_before, start_after = rules.rest_edges(before)[0], rules.rest_edges(after)[1]
    drivers: dict = {}
    for did, p in sorted(refs.drivers.items()):
        if p["status"] == "removed":
            continue
        wins = _windows(refs, p, day, before, cut, turn)
        x = {"id": did, "name": p["name"] or "", "bus": bus_of[did], "car_only": bool(p.get("private_car")), "home": _point({"lat": p.get("home_lat"), "lng": p.get("home_lng")}),
             "absent": did in absent, "away": [], "windows": wins}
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
            buses[v] = {"id": v, "name": str(b.get("no") or ""), "seats": b.get("seats"), "out": [[None, None]] if v in out_all else []}
        return buses.get(v)
    for v in sorted({v for v in bus_of.values() if v}):
        bus(v)
    can = lambda i: i in drivers and bool(drivers[i]["windows"]) and i not in absent and (                         # noqa: E731
        bus_of[i] not in out_all if bus_of[i] else drivers[i]["car_only"])

    # trips
    sites = {s["id"]: {"id": s["id"], "name": s["name"], **_point(s)} for s in refs.sites.values() if _point(s)}
    zones = {z["id"]: {"id": z["id"], "name": z["name"], **_point(z), "far": bool(z.get("far")), "reserved": bool(z.get("reserved"))} for z in refs.zones.values() if _point(z)}
    trips, locks, was, left_out, duties = [], [], {}, [], {}
    for r in rows:
        rid, did, vid, miss = r["id"], r.get("driver_id"), r.get("vehicle_id"), why[r["id"]]
        start, dur, end = r["depart_min"], r["duration_min"], rules.end_min(r)
        if did in absent and begun(r):
            continue                                         # it is behind us
        mine = stays(r) and did not in absent and not (did in drivers and bus_of[did] in out_all and not begun(r))
        if miss and not mine:
            left_out.append({"trip": rid, "code": miss, "ar": LEFT[miss][0], "en": LEFT[miss][1]})
            continue
        was[rid] = [did, vid, start, dur]
        if mine and vid in refs.vehicles and vid != bus_of.get(did) and vid not in out_all:
            bus(vid)["out"].append([start - hand, end + hand])                   # his usual bus stands still, this one is taken
        if mine and (miss or held_zone(r)):                  # not a trip the engine can plan, but his time and his place are used
            a, z = _point(refs.ends(r).get("first")), _point(refs.ends(r).get("last"))
            if a and z and can(did):
                zones[f"from:{rid}"], sites[f"to:{rid}"] = {"id": f"from:{rid}", "name": r.get("name") or "", **a}, {"id": f"to:{rid}", "name": "", **z}
                trips.append({"id": rid, "site": f"to:{rid}", "direction": "in", "zones": [f"from:{rid}"], "shift_min": end, "riders": 1, "duration_min": dur,
                              "earliest_start": start, "latest_start": start, "name": r.get("name") or ""})
                locks.append({"trip": rid, "driver": did, "start_min": start})
                duties.setdefault((did, _window_of(drivers[did], end)), []).append((start, rid))
                continue
            del was[rid]
            if did in drivers:
                drivers[did]["away"].append([start - turn - 30, end + turn + 30])
                if bus(bus_of[did]) and bus_of[did] not in out_all:
                    buses[bus_of[did]]["out"].append([start - hand, end + hand])
            continue
        t = {"id": rid, "site": r["site_id"], "direction": r["direction"], "zones": list(r["zone_ids"]), "shift_min": r["shift_min"], "riders": r["expected"], "name": r.get("name") or ""}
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
            lo, hi = (r["shift_min"] - s["before_min"] - dur - 20, r["shift_min"] - s["before_min"] - dur) if r["direction"] == "in" else (r["shift_min"], r["shift_min"] + s["leave_within_min"])
            if did and not lo <= start <= hi:
                t.update(earliest_start=start, latest_start=start)
        trips.append(t)
        if mine and not can(did):                            # his hours are not written, or he has no bus: his trips stay his, and the bus is not free
            locks.append({"trip": rid, "driver": None})
            if bus_of.get(did) and bus(bus_of[did]) and bus_of[did] not in out_all:
                buses[bus_of[did]]["out"].append([start - hand, end + hand])
        elif mine:
            duties.setdefault((did, _window_of(drivers[did], r["shift_min"])), []).append((start, rid))
            if mode == "plan" or r.get("locked"):
                locks.append({"trip": rid, "driver": did, "start_min": start if told or typed else None})
    s = {**engine_settings(cfg)}
    used = {z for t in trips for z in t["zones"]} | set()
    here = {t["site"] for t in trips}
    inp = {"sites": [x for k, x in sites.items() if k in here], "zones": [x for k, x in zones.items() if k in used], "buses": list(buses.values()), "drivers": list(drivers.values()),
           "trips": trips, "locks": locks, "settings": s, "label": day.isoformat()}
    if mode == "plan" and now is not None:
        _in_time(inp, was, left_out, now + NOTICE_MIN)
    plan = {"duties": [{"driver": k[0], "window": k[1], "trips": [{"trip": i, "start_min": m} for m, i in sorted(v)]} for k, v in sorted(duties.items())]}
    return {"input": json.loads(json.dumps(inp)), "was": was, "left_out": left_out, "plan": plan, "auto": auto}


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
    """{yesterday, history}: who did these trips the last time, and how much each driver has worked."""
    got = tc.all_rows(lambda: supabase.table("tr_trips").select("plan_date, driver_id, site_id, zone_ids, direction, shift_min").eq("org_id", org_id)
                      .gte("plan_date", (day - timedelta(days=LATELY)).isoformat()).lt("plan_date", day.isoformat()).eq("status", "planned")
                      .not_.is_("driver_id", "null").not_.is_("site_id", "null").order("plan_date").order("id"))
    got = [r for r in got if r["zone_ids"] and r["shift_min"] is not None]
    last = max((r["plan_date"] for r in got), default=None)
    far = {z["id"] for z in tc.refs(org_id).zones.values() if z.get("far")}
    points: dict = {}
    days: dict = {}
    for r in got:
        points[r["driver_id"]] = points.get(r["driver_id"], 0) + (2 if far & set(r["zone_ids"]) else 1)
        days.setdefault(r["driver_id"], set()).add(r["plan_date"])
    known = {d["id"] for d in inp["drivers"]}
    return {"yesterday": [{"site": r["site_id"], "direction": r["direction"], "zones": r["zone_ids"], "shift_min": r["shift_min"], "driver": r["driver_id"]} for r in got if r["plan_date"] == last],
            "history": [{"driver": k, "points": v, "days": len(days[k])} for k, v in sorted(points.items()) if k in known]}


# ── the engine, in a process of its own ─────────────────────────────────────
def ready() -> None:
    if importlib.util.find_spec("ortools") is None:
        raise tc.bad("محرك التوزيع غير مثبت على هذا الخادم.", "The planning engine is not installed on this server.", 503)


class Stopped(Exception):
    pass


def engine(job: dict, limit_s: float, tick: Optional[Callable] = None) -> dict:
    """Runs python -m dispatch_engine. `tick` is called about once a second and may raise Stopped."""
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in ("SUPABASE", "KEY", "TOKEN", "SECRET", "PASSWORD", "DATABASE"))}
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
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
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
    try:
        j = tc.rows(supabase.table("tr_dispatch").select("org_id, plan_date, input, was, left_out").eq("id", job_id).limit(1))[0]
        day = {**j["input"], **lately(j["org_id"], date.fromisoformat(j["plan_date"]), j["input"])}
        got = engine({"op": "plan", "day": day}, JOB_S, tick)
        if not got["ok"]:
            raise de.InputError(got["errors"])
        plan = got["result"]
        if plan["status"] == "failed_check":                 # never offered: it breaks a rule that nobody asked to break
            raise RuntimeError("failed its own check: " + "; ".join(p["en"] for p in plan["check"]["problems"][:5]))
        f = {"status": "done", "input": day, "plan": plan, "summary": _summary(plan, moves(j["was"], day, plan), j["left_out"])}
    except Stopped:
        _set(job_id, ("queued", "running"), status="cancelled", finished_at=now())
        return
    except Exception as exc:
        log.warning("plan %s failed: %s", job_id, str(exc)[:500])
        f = {"status": "failed", "error": {"ar": "لم يكتمل إعداد الخطة، ولم يتغير شيء في رحلات اليوم. حاول مرة أخرى.",
                                           "en": "The plan could not be made, and nothing in the day was changed. Try again.", "detail": str(exc)[:1500]}}
    _set(job_id, ("running",), finished_at=now(), **f)


def _summary(plan: dict, ch: list, left_out: list) -> dict:
    return {**plan["summary"], "plan": plan["status"], "at_least": plan["external"].get("at_least"), "left_out": len(left_out), "changes": len(ch),
            "warnings": len(plan["warnings"]), "locked_notes": sum(n["locked"] and n["code"] != "long_day" for n in plan["check"]["notes"]),    # a person's own choice that is late or outside the hours
            "seconds": (plan.get("solver") or {}).get("seconds")}


# ── asking for a plan, and reading it ───────────────────────────────────────
def _sweep(org_id: str, day: date) -> None:
    """A job whose server went away is closed, so that a new one can be asked for."""
    old = (tc.now_utc() - timedelta(seconds=DEAD_S)).isoformat()
    supabase.table("tr_dispatch").update({"status": "failed", "finished_at": tc.now_utc().isoformat(), "error": {
        "ar": "توقف الخادم قبل أن تكتمل الخطة. اطلبها مرة أخرى.", "en": "The server stopped before the plan was ready. Ask for it again."}}) \
        .eq("org_id", org_id).eq("plan_date", day.isoformat()).in_("status", ["queued", "running"]).lt("beat_at", old).execute()


def _open_day(org_id: str, day: date) -> Optional[int]:
    now, over = clock(org_id, day)
    if over:
        raise tc.bad("انتهى هذا اليوم.", "This day is over.", 409)
    return now


def start(org_id: str, day: date, user: dict, keep: str = "given") -> dict:
    """Asks for a plan. Asking twice gives the one that is already being made."""
    ready()
    now, over = clock(org_id, day)
    now = None if over else now                              # a past day may be planned, to look at; it cannot be applied
    _sweep(org_id, day)
    b = build(org_id, day, keep=keep, now=now, fresh=True)
    if not set(b["was"]) - {k["trip"] for k in b["input"]["locks"]}:
        raise tc.bad("لا توجد رحلات تنتظر سائقًا في هذا اليوم.", "No trip of this day is waiting for a driver.", 409)
    if not any(d["windows"] and not d["absent"] for d in b["input"]["drivers"]):
        raise tc.bad("اكتب ساعات عمل السائقين أولًا.", "Write the drivers' working hours first.", 409)
    try:
        de.DayInput.from_json(b["input"])
    except de.InputError as e:
        log.warning("input of %s %s: %s", org_id, day, e)
        raise tc.bad("في بيانات اليوم شيء لا يستطيع المحرك قراءته.", f"The engine cannot read this day's data: {e}", 422)
    who = tc.actor(user)
    row = {"id": str(uuid.uuid4()), "org_id": org_id, "plan_date": day.isoformat(), "keep": keep, "now_min": now, "input": b["input"], "was": b["was"],
           "left_out": b["left_out"], "created_by": who["id"], "created_by_name": who["name"]}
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
    return {"id": row["id"], "status": "queued", "keep": keep, "left_out": b["left_out"], "already": False}


def of_day(org_id: str, day: date) -> list:
    _sweep(org_id, day)
    return tc.rows(supabase.table("tr_dispatch").select(HEAD).eq("org_id", org_id).eq("plan_date", day.isoformat()).order("created_at", desc=True).limit(50))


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
        r = _read(org_id, pid, f"{HEAD}, left_out, beat_at")
    if r["status"] != "done":
        return r
    x = _read(org_id, pid, "input, was, plan")
    out = {**r, "plan": x["plan"], "changes": moves(x["was"], x["input"], x["plan"])}
    if not r["applied_at"] or r["undone_at"]:
        out["usable"] = _usable(org_id, day, {**r, **x}, out["changes"], fresh=False)
    return out


def cancel(org_id: str, pid: str) -> dict:
    r = _read(org_id, pid, "id, status")
    if r["status"] in ("queued", "running"):
        _stop.add(pid)
        _set(pid, ("queued", "running"), status="cancelled", finished_at=tc.now_utc().isoformat())
    return _read(org_id, pid, HEAD)


# ── from a plan to the day ──────────────────────────────────────────────────
def moves(was: dict, inp: dict, plan: dict) -> list:
    """[{id, set, was}]: what the plan changes in the day's trips, and nothing that stays the same."""
    own = {t["id"] for t in inp["trips"] if t.get("duration_min") is not None}            # a length that came from the day stays
    new: dict = {}
    for d in plan["duties"]:
        for x in d["trips"]:
            i = x["trip"]
            if i not in was:
                continue
            did, vid, _s, dur = was[i]
            keeps_bus = x.get("locked") and did == d["driver"] and vid
            new[i] = [d["driver"], vid if keeps_bus or not d["bus"] else d["bus"], int(x["start_min"]), dur if i in own else int(max(5, min(480, x["end_min"] - x["start_min"])))]
    for u in plan["uncovered"]:
        if was.get(u["trip"], [None])[0]:                    # the person it had cannot do it, and nobody else can
            new[u["trip"]] = [None, None, *was[u["trip"]][2:]]
    out = []
    for i, v in new.items():
        s = {k: v[n] for n, k in enumerate(FIELDS) if v[n] != was[i][n]}
        if s:
            out.append({"id": i, "set": s, "was": dict(zip(FIELDS, was[i]))})
    return out


def _usable(org_id: str, day: date, r: dict, ch: list, fresh: bool = True) -> dict:
    """{ok} or {ok: false, code, ar, en, trips, drivers}: may this plan still go into the day?"""
    no = lambda code, ar, en, **x: {"ok": False, "code": code, "ar": ar, "en": en, **x}                          # noqa: E731
    now, over = clock(org_id, day)
    if over:
        return no("over", "انتهى هذا اليوم. الخطة للاطلاع فقط.", "This day is over. The plan is only to look at.")
    b = build(org_id, day, keep=r["keep"], now=r["now_min"], mode="plan" if r["kind"] == "day" else "change", fresh=fresh)
    a, z = _facts(r["input"]), _facts(b["input"])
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


def _facts(inp: dict) -> dict:
    """What a plan stands on, without names and without what only makes it nicer."""
    by = lambda k, i="id": {x[i]: {a: b for a, b in x.items() if a != "name"} for x in inp.get(k) or []}         # noqa: E731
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
    return _send(org_id, day, pid, tc.actor(user), [{**c, "was": {**c["was"], "status": "planned"}} for c in ch], source="auto", note="dispatch",
                 wrote={i: [v["depart_min"], v["duration_min"]] for i, v in new.items()})


def undo(org_id: str, pid: str, user: dict) -> dict:
    """The day goes back to what it was before this plan, unless somebody has changed one of its trips since."""
    r = _read(org_id, pid, "id, plan_date, batch_id, applied_at, undone_at")
    if not r["applied_at"] or r["undone_at"]:
        raise tc.bad("هذه الخطة غير مطبقة.", "This plan is not in the day.", 409)
    got = tc.all_rows(lambda: supabase.table("tr_changes").select("id, plan_id, before, after, reverted_by").eq("org_id", org_id).eq("batch_id", r["batch_id"]).order("id"))
    if any(c["reverted_by"] for c in got):
        raise tc.bad("تم التراجع عن هذه الخطة بالفعل.", "This plan was already undone.", 409)
    back = [{"id": c["plan_id"], "set": c["before"], "was": c["after"]} for c in got]
    return _send(org_id, date.fromisoformat(r["plan_date"]), pid, tc.actor(user), back, undo=True, source="undo", note=r["batch_id"])


# ── the day is planned and something happens ────────────────────────────────
def change(org_id: str, day: date, user: dict, asks: list) -> dict:
    """What to do about it, kept as a plan of its own that can be applied. With no `asks`: cover for whoever is written as off."""
    ready()
    now = _open_day(org_id, day)
    b = build(org_id, day, now=now, mode="change", fresh=True)
    asks = [*asks, *(a for a in b["auto"] if not any(x.get("driver") == a.get("driver") and x.get("bus") == a.get("bus") and x["kind"] == a["kind"] for x in asks))]
    if not asks:
        raise tc.bad("لا يوجد سائق أو باص متوقف عليه رحلات في هذا اليوم.", "No driver or bus that is off has trips this day.", 409)
    if not b["plan"]["duties"]:
        raise tc.bad("لم توزع رحلات هذا اليوم بعد.", "This day has not been handed out yet.", 409)
    inp = b["input"]
    try:
        touched = {a.get("driver") for a in asks} | {d["id"] for d in inp["drivers"] if d["bus"] in {a.get("bus") for a in asks if a.get("bus")}}
        odd = {p["driver"] for p in de.check_plan(inp, _whole(b["plan"], inp))["problems"] if p["driver"]} - touched
        have = {k["trip"] for k in inp["locks"]}             # a person chose what the engine would not: it is not the engine's to undo
        locks = [*inp["locks"], *({"trip": x["trip"], "driver": d["driver"], "start_min": x["start_min"]} for d in b["plan"]["duties"] if d["driver"] in odd for x in d["trips"] if x["trip"] not in have)]
        got = engine({"op": "replan", "day": {**inp, "locks": locks}, "plan": b["plan"], "change": asks, "now_min": now}, 90)
        if not got["ok"]:
            raise de.InputError(got["errors"])
    except de.InputError as e:
        log.warning("change on %s %s: %s", org_id, day, e)
        raise tc.bad("لا يمكن تنفيذ هذا الطلب على خطة اليوم.", f"This cannot be done on the day's plan: {e}", 422)
    except (TimeoutError, RuntimeError) as e:
        log.warning("change on %s %s: %s", org_id, day, str(e)[:500])
        raise tc.bad("لم يكتمل الحساب. حاول مرة أخرى.", "The answer was not ready in time. Try again.", 503)
    res = got["result"]
    if res["status"] == "failed_check":
        log.warning("change on %s %s failed its check: %s", org_id, day, json.dumps(res["plan"]["check"]["problems"][:5], ensure_ascii=False)[:1500])
        raise tc.bad("لم يجد المحرك حلًا سليمًا. وزّع الرحلات المفتوحة بنفسك.", "The engine found no sound answer. Hand the open trips out yourself.", 422)
    plan = {**res["plan"], "moves": res["moves"], "touched": res["drivers"], "difference": res["summary"], "notes": res["warnings"]}
    ch, who, t = moves(b["was"], inp, plan), tc.actor(user), tc.now_utc().isoformat()
    row = {"id": str(uuid.uuid4()), "org_id": org_id, "plan_date": day.isoformat(), "kind": "change", "status": "done", "now_min": now, "ask": asks, "input": inp, "was": b["was"],
           "left_out": b["left_out"], "plan": plan, "summary": {**_summary(plan, ch, b["left_out"]), "difference": res["summary"]}, "created_by": who["id"], "created_by_name": who["name"],
           "started_at": t, "finished_at": t}
    supabase.table("tr_dispatch").insert(row).execute()
    return {**{k: row[k] for k in ("id", "status", "kind", "ask", "now_min", "left_out", "summary")}, "moves": res["moves"], "drivers": res["drivers"], "warnings": res["warnings"], "changes": ch}


def _whole(plan: dict, inp: dict) -> dict:
    """The day as it stands, in the shape the checker reads."""
    dur, bus = {t["id"]: t["duration_min"] for t in inp["trips"]}, {d["id"]: d["bus"] for d in inp["drivers"]}
    given = {x["trip"] for d in plan["duties"] for x in d["trips"]}
    out = {k["trip"] for k in inp["locks"] if k.get("driver") is None}
    held = {z["id"] for z in inp["zones"] if z.get("reserved")}
    kept = [t["id"] for t in inp["trips"] if held & set(t["zones"])]
    return {"duties": [{**d, "bus": bus[d["driver"]], "trips": [{**x, "end_min": x["start_min"] + math.ceil(dur[x["trip"]])} for x in d["trips"]]} for d in plan["duties"]],
            "uncovered": [{"trip": t["id"]} for t in inp["trips"] if t["id"] not in given and t["id"] not in out and t["id"] not in kept], "outside": sorted(out - set(kept)), "reserved": kept}


def candidates(org_id: str, day: date, trip_id: str, limit: int = 3) -> dict:
    now = _open_day(org_id, day)
    b = build(org_id, day, now=now, mode="as_is")
    left = next((x for x in b["left_out"] if x["trip"] == trip_id), None)
    if left:
        raise tc.HTTPException(422, detail=left)
    tc.need(any(t["id"] == trip_id for t in b["input"]["trips"]), 404, "This trip is no longer in the plan.")
    return de.candidates(b["input"], b["plan"], trip_id, limit, now)
