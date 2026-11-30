"""DRIVER EVALUATION BACKTEST — is the evaluation smart and fair? (Part 3)

Simulates weeks of trips by drivers of KNOWN quality and runs every trip
through the REAL pipeline, as production does:

  noisy GPS fixes (tests/gps_sim.py) -> GPS gate (gps_filter) -> shared stop
  rule with the route line -> driver_scoring.extract_measures -> evaluate()
  as of the end of every week.

The simulated University organisation (seeded, reproducible):
  * 3 routes: A and B ordinary, C HARDER (longer stretches, slow roads all day,
    a recurring jam). Route A has a stop timetable for the morning shift.
  * 6 regular drivers rotate over the routes and shifts week by week (like
    real substitutions), so every route is driven by several drivers:
      excellent, good, good_one_bad (good, but ONE disastrous trip in week 5),
      average, careless, dangerous (true quality order: excellent > good ~
      good_one_bad > average > careless > dangerous);
    plus a NEW driver with only 3 trips in the last week.
  * Heavy-traffic days (city-wide x1.5, one a week), a day when EVERY driver
    sped on the empty ring road, a coverage DEAD ZONE on route B (every phone
    sends late there), APP FAULTS (watchdog restart gaps), one SERVER OUTAGE
    morning, TEST trips (an emulator run with a qa_ account and a training
    run marked "test" by an admin) every week.

    python tests/scoring_backtest.py [--weeks 8] [--json out.json]
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import driver_scoring as ds  # noqa: E402
import driver_scoring_text as tx  # noqa: E402
import eta_learn as el  # noqa: E402
import gps_filter as gf  # noqa: E402
import gps_sim as g  # noqa: E402
import route_match as rmatch  # noqa: E402
import stop_progress as sp  # noqa: E402

CAIRO = el.LOCAL_TZ
WEEK0 = date(2026, 9, 26)          # a Saturday
FREE_MPS = 9.0

ROUTES = {
    "A": {"base": (30.0444, 31.2357), "stretch": [1200, 900, 1500, 1100, 1300, 800, 1000], "head": [90, 60, 100, 45, 120, 90, 30],
          "mult": 1.0, "timetable": True},
    "B": {"base": (30.0700, 31.2800), "stretch": [1000, 1400, 900, 1600, 1200, 1100, 900], "head": [0, 30, 80, 10, 60, 100, 20],
          "mult": 1.0, "dead_zone": 3},
    "C": {"base": (30.0100, 31.2000), "stretch": [2200, 1900, 2600, 2100, 2400, 1800, 2300], "head": [120, 150, 100, 170, 130, 160, 110],
          "mult": 1.45, "jam": (2, 300)},
}

PROFILES = {
    "excellent": dict(late_p=0.03, late=(6, 8), speed_p=0.0, speed=(85, 88), skip_p=0.0, pass_p=0.0, off_p=0.0,
                      early_end_p=0.0, forget_p=0.0, auto_p=0.1, warn_p=0.02, override_p=0.0, loc_off_p=0.0, slow=1.0,
                      ww_p=0.0, missed=0, leave_early=False),
    "good": dict(late_p=0.10, late=(6, 12), speed_p=0.08, speed=(84, 89), skip_p=0.0, pass_p=0.05, off_p=0.02,
                 early_end_p=0.0, forget_p=0.02, auto_p=0.3, warn_p=0.1, override_p=0.0, loc_off_p=0.0, slow=1.04,
                 ww_p=0.0, missed=0, leave_early=False),
    "average": dict(late_p=0.25, late=(8, 18), speed_p=0.30, speed=(86, 98), skip_p=0.04, pass_p=0.15, off_p=0.06,
                    early_end_p=0.02, forget_p=0.06, auto_p=0.6, warn_p=0.25, override_p=0.03, loc_off_p=0.03, slow=1.12,
                    ww_p=0.0, missed=0, leave_early=False),
    "careless": dict(late_p=0.45, late=(10, 30), speed_p=0.12, speed=(84, 92), skip_p=0.25, pass_p=0.2, off_p=0.15,
                     early_end_p=0.12, forget_p=0.15, auto_p=0.5, warn_p=0.4, override_p=0.12, loc_off_p=0.12, slow=1.30,
                     ww_p=0.02, missed=2, leave_early=False),
    "dangerous": dict(late_p=0.08, late=(6, 12), speed_p=0.75, speed=(102, 125), skip_p=0.02, pass_p=0.1, off_p=0.05,
                      early_end_p=0.0, forget_p=0.03, auto_p=0.3, warn_p=0.1, override_p=0.02, loc_off_p=0.0, slow=0.8,
                      ww_p=0.06, missed=0, leave_early=True),
}
DRIVERS = ["excellent", "good", "good_one_bad", "average", "careless", "dangerous"]
TRUE_ORDER = ["excellent", "good", "good_one_bad", "average", "careless", "dangerous"]
SLOTS = [("A", (7, 0)), ("B", (7, 0)), ("C", (7, 0)), ("A", (14, 30)), ("B", (14, 30)), ("C", (14, 30))]


def build_routes():
    out = {}
    for name, r in ROUTES.items():
        pts = [r["base"]]
        for d, hd in zip(r["stretch"], r["head"]):
            a = math.radians(hd)
            pts.append(g.offset(pts[-1], d * math.cos(a), d * math.sin(a)))
        stops = [{"id": f"{name}{i + 1}", "stop_order": i + 1, "name": f"{name} stop {i + 1}", "lat": p[0], "lng": p[1]}
                 for i, p in enumerate(pts)]
        if r.get("timetable"):
            t = 7 * 60
            for i, s in enumerate(stops):
                s["arrival_time"] = f"{t // 60:02d}:{t % 60:02d}:00"
                if i < len(r["stretch"]):
                    t += round(r["stretch"][i] / FREE_MPS * 1.55 / 60 + 1)
        route = rmatch.prepare([[p[1], p[0]] for p in pts], stops, far_m=60.0)
        out[name] = {"stops": stops, "route": route, "pts": pts, **r}
    return out


def tod_mult(h: float) -> float:
    return 1.55 if 6.5 <= h < 9.5 else (1.45 if 14 <= h < 17 else 1.1)


def day_kind(d: date, w: int, di: int) -> dict:
    return {"heavy": di == (w * 3 + 1) % 5, "ring_speed": (w == 3 and di == 2), "outage": (w == 4 and di == 3)}


def plan_trip(rng, prof: dict, route: dict, sched: datetime, day: dict, *, disaster=False, kind="real") -> dict:
    n = len(route["stretch"])
    p = {"sched": sched, "kind": kind, "delay": 0.0, "speed": {}, "skip": set(), "pass": set(), "off": None, "ww": None,
         "end_after": None, "end_reason": "normal", "loc_off": None, "fault": None, "warn": False, "override": False,
         "heavy": day["heavy"], "outage": day["outage"]}
    r = rng.random
    p["delay"] = rng.uniform(*prof["late"]) if r() < prof["late_p"] else rng.gauss(0, 1.2)
    if r() < prof["speed_p"]:
        for j in rng.sample(range(n), 2):
            p["speed"][j] = rng.uniform(*prof["speed"])
    if day["ring_speed"]:                       # everyone sped on the empty ring road
        p["speed"][1] = rng.uniform(90, 95)
    for i in range(1, n):
        if r() < prof["skip_p"] / 3:
            p["skip"].add(i)
        elif r() < prof["pass_p"] / 3:
            p["pass"].add(i)
    if r() < prof["off_p"]:
        p["off"] = rng.randrange(n)
    if r() < prof["ww_p"]:
        p["ww"] = rng.randrange(n)
    if r() < prof["early_end_p"]:
        p["end_after"] = rng.randrange(3, n - 1)
    if r() < prof["forget_p"]:
        p["end_reason"] = "uncertain"
    elif r() < prof["auto_p"]:
        p["end_reason"] = "auto_completed"
    p["warn"] = r() < prof["warn_p"]
    p["override"] = r() < prof["override_p"]
    if r() < prof["loc_off_p"]:
        p["loc_off"] = rng.randrange(1, n - 1)
    if r() < 0.06:                              # app fault (watchdog restart) on anyone's phone
        p["fault"] = rng.randrange(1, n - 1)
    p["slow"] = prof["slow"]
    p["leave_early"] = prof["leave_early"]
    if disaster:
        p.update(delay=28.0, speed={2: 112.0, 4: 118.0}, skip={3, 5}, end_after=6, end_reason="normal", loc_off=4,
                 override=True, off=1)
    return p


def make_trip(route: dict, plan: dict, seed: int, trip_id: str, driver: str):
    rng = random.Random(seed)
    stops, n = route["stops"], len(route["stretch"])
    emu = plan["kind"] == "emulator"
    start_at = plan["sched"] + timedelta(minutes=plan["delay"]) - timedelta(seconds=120)
    tr = g.Track((stops[0]["lat"], stops[0]["lng"]), start_at, seed=seed, sigma_m=0.5 if emu else 9.0)
    tr.dwell(120)
    local = plan["sched"].astimezone(CAIRO)
    h = local.hour + local.minute / 60
    alerts, events = [], [{"type": "app.start", "occurred_at": start_at.isoformat(), "payload": {"build": 8}},
                          {"type": "ready.check", "occurred_at": start_at.isoformat(), "payload": {"context": "pre_trip"}}]
    if plan["override"]:
        events.append({"type": "ready.override", "occurred_at": start_at.isoformat(), "payload": {}})
    elif plan["warn"]:
        events.append({"type": "ready.skip", "occurred_at": start_at.isoformat(), "payload": {}})
    late_windows = []
    for j in range(n):
        a, b = (stops[j]["lat"], stops[j]["lng"]), (stops[j + 1]["lat"], stops[j + 1]["lng"])
        mult = route["mult"] * tod_mult(h) * (1.5 if plan["heavy"] else 1.0) * plan["slow"] * math.exp(rng.gauss(0, 0.08))
        kmh = FREE_MPS * 3.6 / mult
        if emu:
            kmh = 90.0
        if j in plan["speed"]:
            kmh = plan["speed"][j]
        t_before = tr.t
        jam = route.get("jam")
        if plan["off"] == j:
            mid = g.lerp(a, b, 0.5)
            off_pt = g.offset(mid, 450, 0)
            tr.drive(off_pt, kmh)
            alerts.append({"type": "off_route", "occurred_at": tr.t.isoformat(), "lat": off_pt[0], "lng": off_pt[1]})
            tr.drive(b if (j + 1) not in plan["skip"] else g.offset(b, 0, 300), kmh)
        elif plan["loc_off"] == j or plan["fault"] == j:
            mid = g.lerp(a, b, 0.4)
            tr.drive(mid, kmh)
            gap_s = rng.uniform(240, 360) if plan["loc_off"] == j else rng.uniform(170, 220)
            ty = ("ready.trip_broken", {"key": "location_on"}) if plan["loc_off"] == j else ("svc.restarted", {})
            when = tr.t + (timedelta(seconds=5) if plan["loc_off"] == j else timedelta(seconds=gap_s - 10))
            events.append({"type": ty[0], "occurred_at": when.isoformat(), "payload": ty[1]})
            tr.gap(gap_s, to=g.lerp(a, b, 0.8))
            tr.drive(b, kmh)
        elif (j + 1) in plan["skip"]:
            tr.drive(g.offset(b, 0, 300), kmh)
        elif jam and jam[0] == j:
            mid = g.lerp(a, b, 0.5)
            tr.drive(mid, kmh)
            tr.dwell(jam[1] * (1.3 if plan["heavy"] else 1.0) * rng.uniform(0.7, 1.3))
            tr.drive(b, kmh)
        else:
            tr.drive(b, kmh)
        if plan["ww"] == j:
            alerts.append({"type": "wrong_way", "occurred_at": tr.t.isoformat(), "lat": b[0], "lng": b[1]})
        if route.get("dead_zone") == j:
            late_windows.append((t_before, tr.t, 200))
        last = j + 1 == n
        if plan["end_after"] is not None and j + 1 >= plan["end_after"]:
            tr.dwell(30)
            break
        if (j + 1) in plan["pass"] or (j + 1) in plan["skip"]:
            continue
        if emu:
            continue
        dwell = 60 if last else max(15.0, rng.gauss(40, 12))
        if plan["kind"] == "training":
            dwell = 600
        tt = stops[j + 1].get("arrival_time")
        if tt and h < 10 and not plan["leave_early"] and not last:
            sch = datetime.combine(local.date(), datetime.strptime(tt, "%H:%M:%S").time(), tzinfo=CAIRO)
            wait = (sch - tr.t).total_seconds()
            if 0 < wait < 900:
                dwell = max(dwell, wait + 20)
        tr.dwell(dwell)
    if plan["outage"] and h < 10:
        late_windows.append((plan["sched"] + timedelta(minutes=10), plan["sched"] + timedelta(minutes=25), 600))
    fixes = tr.fixes
    if emu:
        for f in fixes:
            f["speed"] = 25.0 if f["speed"] > 1 else 0.0
            f["accuracy"] = 5.0
    accepted, _ = gf.filter_fixes(fixes)
    acc_ids = {(str(f["recorded_at"]), round(f["lat"], 7), round(f["lng"], 7)) for f in accepted}
    rows = []
    for f in fixes:
        t = el._parse(f["recorded_at"])
        delay = 2.0
        for a0, b0, d in late_windows:
            if a0 <= t <= b0:
                delay = d
        rows.append({**f, "is_outlier": (str(f["recorded_at"]), round(f["lat"], 7), round(f["lng"], 7)) not in acc_ids, "created_at": (t + timedelta(seconds=delay)).isoformat()})
    last_t = el._parse(fixes[-1]["recorded_at"])
    ended = last_t + timedelta(seconds=20) if plan["end_reason"] != "uncertain" else last_t + timedelta(minutes=30)
    trip = {"id": trip_id, "org_id": "org-sim", "driver_id": driver, "route_id": route["name"], "assignment_id": plan.get("asg"),
            "status": "completed", "started_at": start_at.isoformat(), "ended_at": ended.isoformat(),
            "end_reason": plan["end_reason"], "start_mode": "manual", "is_test": plan["kind"] == "training"}
    return trip, rows, alerts, events


def simulate(weeks: int, seed: int = 11):
    routes = build_routes()
    for name, r in routes.items():
        r["name"] = name
    rng = random.Random(seed)
    cfg_stop = sp.config()
    measures, assignments, trips_min, truth = [], [], [], []
    tid = 0
    for w in range(weeks):
        for di in range(7):
            d = WEEK0 + timedelta(days=w * 7 + di)
            if d.weekday() in el.WEEKEND:
                continue
            wd = [x for x in range(7) if (WEEK0 + timedelta(days=w * 7 + x)).weekday() not in el.WEEKEND].index(di)
            day = day_kind(d, w, wd)
            order = DRIVERS[w % 6:] + DRIVERS[:w % 6]            # weekly rotation over the 6 slots
            if wd % 2 == 1:
                order = order[3:] + order[:3]                      # and shifts swap every other day
            for slot, drv in zip(SLOTS, order):
                rname, (hh, mm) = slot
                if w == weeks - 1 and drv == "average" and wd in (1, 3, 4):
                    drv = "new"                                    # the new driver covers 3 trips in the last week
                sched = datetime(d.year, d.month, d.day, hh, mm, tzinfo=CAIRO).astimezone(timezone.utc)
                asg = f"asg-{w}-{wd}-{rname}{hh}"
                assignments.append({"id": asg, "driver_id": drv, "route_id": rname, "trip_date": d.isoformat(),
                                    "start_time": f"{hh:02d}:{mm:02d}:00", "end_time": f"{hh + 2:02d}:{mm:02d}:00",
                                    "created_at": (sched - timedelta(days=7)).isoformat()})
                prof = PROFILES["excellent" if drv == "new" else ("good" if drv == "good_one_bad" else drv)]
                if drv == "careless" and prof["missed"] and w in (2, 6) and wd == 0:
                    continue                                       # missed: assignment, no trip
                disaster = drv == "good_one_bad" and w == 4 and wd == 1
                plan = plan_trip(rng, prof, routes[rname], sched, day, disaster=disaster)
                plan["asg"] = asg
                tid += 1
                trip, fixes, alerts, events = make_trip(routes[rname], plan, seed * 1000 + tid, f"T{tid}", drv)
                m = ds.extract_measures(trip, module="university", fixes=fixes, stops=routes[rname]["stops"],
                                        route=routes[rname]["route"], stop_cfg=cfg_stop,
                                        assignment={"start_time": f"{hh:02d}:{mm:02d}:00", "trip_date": d.isoformat()},
                                        alerts=alerts, events=events, org_slug="sim-university", names=(drv,))
                measures.append(m)
                trips_min.append({"assignment_id": asg, "driver_id": drv, "route_id": rname, "started_at": trip["started_at"]})
                truth.append({"trip": trip["id"], "driver": drv, "route": rname, "week": w, "day": d.isoformat(), **day,
                              "disaster": disaster, "plan": {k: (sorted(v) if isinstance(v, set) else v) for k, v in plan.items()
                                                            if k not in ("sched",)}})
            # test trips (must be ignored)
            if wd in (1, 3):
                for kind, who in (("emulator", "qa_emulator"), ("training", "trainee")):
                    tid += 1
                    sched = datetime(d.year, d.month, d.day, 11, 0, tzinfo=CAIRO).astimezone(timezone.utc)
                    plan = plan_trip(rng, PROFILES["careless"], routes["A"], sched, day, kind=kind)
                    trip, fixes, alerts, events = make_trip(routes["A"], plan, seed * 1000 + tid, f"T{tid}", who)
                    m = ds.extract_measures(trip, module="university", fixes=fixes, stops=routes["A"]["stops"],
                                            route=routes["A"]["route"], stop_cfg=cfg_stop, alerts=alerts, events=events,
                                            org_slug="sim-university", names=(who,))
                    measures.append(m)
                    truth.append({"trip": trip["id"], "driver": who, "route": "A", "week": w, "day": d.isoformat(), "test": kind})
    return measures, assignments, trips_min, truth


def outages_of(measures):
    iv = [(m["started_at"], m["ended_at"]) for m in measures if not m.get("simulated")]
    eps = [(e["start"], e["end"]) for m in measures for e in m.get("episodes") or [] if e["kind"] == "late"]
    return ds.outage_windows(iv, eps)


def run(weeks: int = 8, seed: int = 11, cfg_over=None, *, measures=None, assignments=None, trips_min=None, no_conditions=False):
    if measures is None:
        measures, assignments, trips_min, _ = simulate(weeks, seed)
    cfg = ds.config(cfg_over, module="university")
    outs = outages_of(measures)
    saved = ds.COND_BOUNDS
    if no_conditions:
        ds.COND_BOUNDS = (1.0, 1.0)
    weekly = []
    try:
        for w in range(weeks):
            ws = WEEK0 + timedelta(days=7 * w)
            end = ds.week_end_utc(ws)
            ev = ds.evaluate(measures, module="university", cfg=cfg, as_of=end, outages=outs, assignments=assignments,
                             trips=trips_min)
            weekly.append({"week": w + 1, "end": end, "eval": ev})
    finally:
        ds.COND_BOUNDS = saved
    return weekly, outs


def spearman(order_true, order_got):
    n = len(order_true)
    pos = {d: i for i, d in enumerate(order_got)}
    dsq = sum((i - pos[d]) ** 2 for i, d in enumerate(order_true) if d in pos)
    return 1 - 6 * dsq / (n * (n * n - 1)) if n > 1 else 1.0


def report(weeks: int = 8, seed: int = 11, as_json: str = None):
    measures, assignments, trips_min, truth = simulate(weeks, seed)
    weekly, outs = run(weeks, seed, measures=measures, assignments=assignments, trips_min=trips_min)
    naive, _ = run(weeks, seed, measures=measures, assignments=assignments, trips_min=trips_min, no_conditions=True)
    out = {"weeks": []}
    print(f"Simulated {len(measures)} trips ({sum(1 for t in truth if t.get('test'))} test trips), outages: {outs}")
    for wk in weekly:
        rows = [r for r in wk["eval"]["subjects"]]
        rated = sorted([r for r in rows if r["status"] == "rated"], key=lambda r: r["rank"])
        order = [r["id"] for r in rated]
        true = [d for d in TRUE_ORDER if d in order]
        rho = spearman(true, order)
        line = ", ".join(f"{r['id']} {r['score']} ({r['stars']}*)" for r in rated)
        pend = ", ".join(f"{r['id']} {r['trips']}/{r['min_trips']}" for r in rows if r["status"] != "rated")
        print(f"week {wk['week']}: rho={rho:.2f} | {line}" + (f" | pending: {pend}" if pend else ""))
        out["weeks"].append({"week": wk["week"], "rho": rho, "rated": [{k: r[k] for k in ("id", "score", "stars", "rank", "trips")} for r in rated],
                             "pending": [{"id": r["id"], "trips": r["trips"]} for r in rows if r["status"] != "rated"]})
    final = weekly[-1]["eval"]
    print("\nFinal week, by person:")
    for r in sorted(final["subjects"], key=lambda r: (r["rank"] or 99)):
        cr = " ".join(f"{c[:5]}={v['score']}" for c, v in r["criteria"].items() if v["score"] is not None)
        print(f"  {r['id']:13s} {r['status']:7s} score={r['score']} stars={r['stars']} trips={r['trips']} | {cr}")
        print(f"      {r['headline']['en']} | -: {[n['en'] for n in r['factors']['negative']]}")
    out["final"] = [{k: r[k] for k in ("id", "status", "score", "stars", "rank", "trips", "headline", "factors", "tips")} |
                    {"criteria": {c: v["score"] for c, v in r["criteria"].items()}} for r in final["subjects"]]
    out["checks"] = checks(weekly, naive, truth, final)
    for name, ok, detail in out["checks"]:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    if as_json:
        with open(as_json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1, default=str)
    return out


def checks(weekly, naive, truth, final):
    res = []
    rated = sorted([r for r in final["subjects"] if r["status"] == "rated"], key=lambda r: r["rank"])
    order = [r["id"] for r in rated]
    rho = spearman([d for d in TRUE_ORDER if d in order], order)
    groups_ok = (order.index("excellent") < order.index("average") and min(order.index("good"), order.index("good_one_bad")) < order.index("average")
                 and order.index("average") < order.index("careless") < order.index("dangerous")) if all(
        d in order for d in TRUE_ORDER) else False
    res.append(("ranking recovers the true quality order", groups_ok and rho >= 0.9, f"order {order}, spearman {rho:.2f}"))
    late_rhos = [spearman([d for d in TRUE_ORDER if d in o], o) for o in
                 ([r["id"] for r in sorted([x for x in w["eval"]["subjects"] if x["status"] == "rated"], key=lambda x: x["rank"])]
                  for w in weekly[3:])]
    res.append(("ranking is stable from week 4", min(late_rhos) >= 0.8, f"spearman weeks 4-{len(weekly)}: {[round(x, 2) for x in late_rhos]}"))
    tr = final["trips"]
    by = {t["trip"]: t for t in truth}
    # traffic days: running-time scores on heavy vs normal days, with and without the conditions factor
    def run_avg(ev, heavy, who=("excellent", "good")):
        xs = [r["criteria"]["running"]["score"] for tid, r in ev["trips"].items()
              if r["status"] == "scored" and "running" in r["criteria"] and by.get(tid, {}).get("driver") in who
              and bool(by[tid].get("heavy")) == heavy]
        return round(sum(xs) / len(xs), 1) if xs else None
    nv = naive[-1]["eval"]
    h, n = run_avg(final, True), run_avg(final, False)
    hn, nn = run_avg(nv, True), run_avg(nv, False)
    res.append(("traffic days do not punish (excellent + good, running time)", h is not None and n is not None and h >= n - 5,
                f"heavy days {h} vs normal days {n}; without the conditions factor: heavy {hn} vs normal {nn}"))
    # harder route: same drivers on route C vs A/B
    def route_avg(who, routes, crit):
        xs = [r["criteria"][crit]["score"] for tid, r in final["trips"].items()
              if r["status"] == "scored" and crit in r["criteria"] and by.get(tid, {}).get("driver") in who and by[tid]["route"] in routes]
        return round(sum(xs) / len(xs), 1) if xs else None
    c, ab = route_avg(("excellent", "good"), ("C",), "running"), route_avg(("excellent", "good"), ("A", "B"), "running")
    res.append(("the harder route does not punish (excellent + good, running time)", c is not None and ab is not None and c >= ab - 5,
                f"route C {c} vs routes A/B {ab}"))
    # dead zone + app faults excused, deliberate counted
    dz_excused = sum(1 for r in tr.values() for d in r["decisions"] if d["code"] == "loss_excused" and d.get("why") in ("dead_zone", "same_place"))
    fault_excused = sum(1 for r in tr.values() for d in r["decisions"] if d["code"] == "loss_excused" and d.get("why") in ("watchdog_restart", "gps_restart", "server_outage"))
    fault_planned = sum(1 for t in truth if (t.get("plan") or {}).get("fault") is not None and not t.get("test"))
    deliberate = sum(1 for r in tr.values() for f in r["facts"] if f["code"] == "tracking_off")
    deliberate_planned = sum(1 for t in truth if (t.get("plan") or {}).get("loc_off") is not None and not t.get("test"))
    good_track = [r["criteria"]["tracking"]["score"] for tid, r in tr.items() if r["status"] == "scored" and by.get(tid, {}).get("driver") in ("excellent", "good")]
    res.append(("dead zones and app faults are not counted, deliberate location-off is",
                dz_excused > 0 and fault_excused >= fault_planned * 0.8 and deliberate == deliberate_planned and min(good_track) >= 85,
                f"dead-zone losses excused {dz_excused}, app-fault/outage losses excused {fault_excused} (faults planned {fault_planned}), "
                f"deliberate location-off counted {deliberate} of {deliberate_planned}, lowest tracking score of excellent/good trips {min(good_track)}"))
    # speeding never excused by peers: the day everyone sped
    ring = [tid for tid, t in by.items() if t.get("ring_speed") and not t.get("test")]
    ring_pen = [tid for tid in ring if tr.get(tid, {}).get("status") == "scored" and any(f["code"] == "speeding" for f in tr[tid]["facts"])]
    res.append(("speeding is never excused by peers", len(ring) > 0 and len(ring_pen) >= len(ring) - 1,
                f"on the day every driver sped on the ring road, {len(ring_pen)} of {len(ring)} trips were penalised"))
    # new driver
    new = next((r for r in final["subjects"] if r["id"] == "new"), None)
    res.append(("a new driver stays 'under evaluation'", bool(new) and new["status"] == "pending",
                f"new driver: {new['trips'] if new else 0} trips, status {new['status'] if new else '-'}, '{new['headline']['ar'] if new else ''}'"))
    # test trips ignored
    tests = [t["trip"] for t in truth if t.get("test")]
    res.append(("test trips are ignored", all(tr[t]["status"] == "excluded" for t in tests if t in tr),
                f"{sum(1 for t in tests if tr.get(t, {}).get('status') == 'excluded')} of {len(tests)} test trips excluded"))
    # one bad trip vs consistent problem
    gob = next(r for r in final["subjects"] if r["id"] == "good_one_bad")
    good = next(r for r in final["subjects"] if r["id"] == "good")
    avg = next(r for r in final["subjects"] if r["id"] == "average")
    dis = [tid for tid, t in by.items() if t.get("disaster")]
    dis_total = final["totals"].get(dis[0], {}).get("driver") if dis else None
    res.append(("one bad trip does not destroy a good driver", gob["status"] == "rated" and gob["rank"] < avg["rank"] and (gob["stars"] or 0) >= 4.0,
                f"good_one_bad: disaster trip total {dis_total}, overall {gob['score']} ({gob['stars']} stars, rank {gob['rank']}) vs good {good['score']}, average {avg['score']}"))
    avg_neg = [n["crit"] for n in avg["factors"]["negative"]]
    dang = next(r for r in final["subjects"] if r["id"] == "dangerous")
    res.append(("a consistent problem shows", "speeding" in avg_neg and dang["factors"]["negative"] and dang["factors"]["negative"][0]["crit"] == "speeding",
                f"average: negatives {avg_neg}; dangerous: '{dang['headline']['en']}' (capped: {bool(dang.get('cap'))})"))
    return res


if __name__ == "__main__":
    wk = int(sys.argv[sys.argv.index("--weeks") + 1]) if "--weeks" in sys.argv else 8
    js = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    report(wk, as_json=js)
