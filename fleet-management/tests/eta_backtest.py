"""ETA BACKTEST — does the ETA really learn? (Part D)

Simulates weeks of daily trips on one route and runs every trip through the
REAL pipeline, exactly as production does:

  noisy GPS fixes (tests/gps_sim.py) -> GPS gate (gps_filter) -> shared stop rule
  with the route line (stop_progress + route_match) -> every 60 s: prediction
  (eta_predict: live + simulated Mapbox + history, blended by measured accuracy)
  -> at each stop arrival: accuracy records at 30/15/10/5 min (eta_metrics)
  -> at trip end: data cleaning (eta_learn.assess_trip) -> samples -> model.

The simulated city (seeded, reproducible):
  * rush hours: 07:00 trips x1.55, 14:30 trips x1.45, weekend 10:00 trips x0.85;
  * a RECURRING delay at the university gate (stretch 5 -> 6): +4 min on working
    mornings — Mapbox does not know it, history should learn it;
  * a stop with LONG BOARDING (stop 3): 3.5 min on working days, ~1 min else;
  * random incidents: 6 % of trips get a 6-12 min jam on one stretch (live);
  * TEST TRIPS mixed in every week: an emulator run (constant speed, constant
    accuracy, qa_ driver) and a driver-training run flagged "test" by an admin
    (10 min at every stop), plus 6 more of them in the rollout week (as many as
    the real trips that week). They must not change what is learned.
  * Mapbox simulator: knows the general rush-hour traffic (with +/-12 % noise)
    and sees a jam 4 min after it starts (60 % of it); it knows nothing about
    the gate or bus stops.

Two learners run side by side on the same trips: CLEAN (the cleaning rules) and
POLLUTED (every trip teaches). Output: weekly accuracy per source, the learning
curve, the pollution check, a live-incident trace.

    python tests/eta_backtest.py [--weeks 8] [--json out.json]
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import eta_learn as el  # noqa: E402
import eta_metrics as em  # noqa: E402
import eta_predict as ep  # noqa: E402
import gps_filter as gf  # noqa: E402
import gps_sim as g  # noqa: E402
import route_match as rmatch  # noqa: E402
import stop_progress as sp  # noqa: E402

BASE = (30.0444, 31.2357)
STRETCH_M = [1200, 900, 2100, 1500, 1800, 800, 1600]
HEADINGS = [90, 60, 100, 45, 120, 90, 30]          # degrees from north, per stretch
NAMES = ["Depot gate", "Nile St.", "Square (long boarding)", "Clinic", "Market", "University gate", "Faculty", "Campus end"]
FREE_MPS = 9.5
GATE = 5            # stretch index 5 -> 6 ends at the university gate
LONG_STOP = 2       # stop index with long boarding
WEEK0 = datetime(2026, 9, 26, tzinfo=timezone.utc)  # a Saturday (Cairo weeks start Saturday)
CAIRO = el.LOCAL_TZ


def build_route():
    pts = [BASE]
    for d, hd in zip(STRETCH_M, HEADINGS):
        a = math.radians(hd)
        pts.append(g.offset(pts[-1], d * math.cos(a), d * math.sin(a)))
    stops = g.stops_from(pts, NAMES)
    for s in stops:
        s["dwell_s"] = 60
    coords = [[p[1], p[0]] for p in pts]
    route = rmatch.prepare(coords, stops, far_m=60.0)
    return stops, route


def tod_mult(local: datetime, weekend: bool) -> float:
    h = local.hour + local.minute / 60
    m = 1.55 if 6.5 <= h < 9.5 else (1.45 if 14 <= h < 17 else (1.1 if 9.5 <= h < 14 else 1.0))
    return m * (0.85 if weekend else 1.0)


def schedule(weeks: int):
    """(start UTC, kind) for every trip: real on working days 07:00 + 14:30,
    weekends 10:00 (Cairo); plus 2 test trips per week."""
    out = []
    for d in range(weeks * 7):
        day = (WEEK0 + timedelta(days=d)).astimezone(CAIRO).date()
        weekend = day.weekday() in el.WEEKEND
        times = [(10, 0)] if weekend else [(7, 0), (14, 30)]
        for hh, mm in times:
            out.append((datetime(day.year, day.month, day.day, hh, mm, tzinfo=CAIRO).astimezone(timezone.utc), "real"))
        if d < 7 and d % 2 == 1:  # rollout week: the team tests a lot
            out.append((datetime(day.year, day.month, day.day, 12, 15, tzinfo=CAIRO).astimezone(timezone.utc), "emulator"))
            out.append((datetime(day.year, day.month, day.day, 17, 45, tzinfo=CAIRO).astimezone(timezone.utc), "training"))
        if d % 7 == 2:
            out.append((datetime(day.year, day.month, day.day, 11, 0, tzinfo=CAIRO).astimezone(timezone.utc), "emulator"))
        if d % 7 == 4:
            out.append((datetime(day.year, day.month, day.day, 16, 30, tzinfo=CAIRO).astimezone(timezone.utc), "training"))
    return out


def plan_trip(start: datetime, kind: str, rng: random.Random):
    """Ground truth of one trip: per stretch moving time, incident, dwell."""
    local = start.astimezone(CAIRO)
    weekend = local.weekday() in el.WEEKEND
    day = math.exp(rng.gauss(0, 0.08))
    legs = []
    incident = None
    if kind == "real" and rng.random() < 0.06:
        incident = rng.randrange(len(STRETCH_M))
    for j, d in enumerate(STRETCH_M):
        mult = tod_mult(local, weekend) * day * math.exp(rng.gauss(0, 0.10))
        t = d / FREE_MPS * mult
        if j == GATE and not weekend and local.hour < 10:
            t += 240
        elif j == GATE:
            t += 50
        if kind == "emulator":
            t = d / 25.0
        jam = rng.uniform(360, 720) if incident == j else 0.0
        legs.append({"move_s": t, "jam_s": jam, "mult": mult})
    dwell = []
    for i in range(len(STRETCH_M) + 1):
        if kind == "training":
            dwell.append(600.0)
        elif kind == "emulator":
            dwell.append(0.0)
        elif i == LONG_STOP:
            dwell.append(rng.uniform(190, 230) if not weekend else rng.uniform(55, 80))
        else:
            dwell.append(max(15.0, rng.gauss(40, 12)))
    return {"start": start, "kind": kind, "legs": legs, "dwell": dwell, "incident": incident, "weekend": weekend}


def make_fixes(stops, plan, seed):
    """Noisy GPS fixes for the plan (emulator: no noise, constant speed/accuracy)."""
    emu = plan["kind"] == "emulator"
    tr = g.Track((stops[0]["lat"], stops[0]["lng"]), plan["start"], seed=seed, sigma_m=0.5 if emu else 9.0)
    tr.dwell(30)
    jam_at = {}
    for j, leg in enumerate(plan["legs"]):
        a, b = (stops[j]["lat"], stops[j]["lng"]), (stops[j + 1]["lat"], stops[j + 1]["lng"])
        kmh = STRETCH_M[j] / leg["move_s"] * 3.6
        if leg["jam_s"]:
            mid = g.lerp(a, b, 0.5)
            tr.drive(mid, kmh)
            jam_at[j] = tr.t
            tr.dwell(leg["jam_s"])
            tr.drive(b, kmh)
        else:
            tr.drive(b, kmh)
        if plan["dwell"][j + 1] > 0:
            tr.dwell(plan["dwell"][j + 1])
    if emu:
        for f in tr.fixes:
            f["speed"] = 25.0 if f["speed"] > 1 else 0.0
            f["accuracy"] = 5.0
    return tr.fixes, jam_at


def sim_mapbox(stops, plan, jam_at, now, ctx, cache, rng):
    """Mapbox-like Directions answers, refreshed like eta_runtime does (current
    leg every 3 min, stop-to-stop legs every 20 min)."""
    local = now.astimezone(CAIRO)
    weekend = local.weekday() in el.WEEKEND
    mb_mult = (1.45 if 6.5 <= local.hour + local.minute / 60 < 9.5 else (1.40 if 14 <= local.hour < 17 else 1.08)) \
        * (0.9 if weekend else 1.0)
    k = ctx["k"]
    if k < len(stops) and ctx.get("rem_m") is not None and not ctx["at_stop"]:
        cur = cache.get("cur")
        if cur is None or cur.get("k") != k or (now - cur["at"]).total_seconds() >= 180:
            s = ctx["rem_m"] / FREE_MPS * mb_mult * math.exp(rng.gauss(0, 0.12))
            j = k - 1
            if j in jam_at and now >= jam_at[j] + timedelta(minutes=4):
                left = (jam_at[j] + timedelta(seconds=plan["legs"][j]["jam_s"]) - now).total_seconds()
                if left > 0:
                    s += 0.6 * left
            cache["cur"] = {"k": k, "at": now, "s": s, "rem_m": max(ctx["rem_m"], 1.0)}
    if "legs_at" not in cache or (now - cache["legs_at"]).total_seconds() >= 1200:
        cache["legs"] = {f"{stops[j]['id']}>{stops[j + 1]['id']}": STRETCH_M[j] / FREE_MPS * mb_mult * math.exp(rng.gauss(0, 0.12))
                         for j in range(len(STRETCH_M))}
        cache["legs_at"] = now
    cur = cache.get("cur") if cache.get("cur") and cache["cur"].get("k") == k else None
    return {"cur": {"s": cur["s"], "rem_m": cur["rem_m"]} if cur else None, "legs": cache["legs"]}


class Learner:
    def __init__(self, clean: bool):
        self.clean = clean
        self.samples = []
        self.model = None
        self.records = []
        self.trips_learned = 0

    def route_acc(self, now):
        return em.route_accuracy(self.records, now=now)

    def learn(self, trip, stops, route, accepted, fixes, state):
        verdict = el.assess_trip(trip, names=(trip.get("driver"),), fixes=fixes, stops=stops, accepted=accepted)
        if self.clean and not verdict["eligible"]:
            return verdict
        times = el.stop_times(state, stops)
        new = el.extract_samples(stops, times, route)
        for s in new:
            s["trip_id"] = trip["id"]
        self.samples += new
        el.mark_outliers(self.samples)
        if self.clean:
            mine = [s for s in self.samples if s["trip_id"] == trip["id"]]
            if len(mine) >= 2 and sum(1 for s in mine if s["outlier"]) >= 0.5 * len(mine):
                self.samples = [s for s in self.samples if s["trip_id"] != trip["id"]]
                return {**verdict, "eligible": False, "reasons": ["outlier_trip"]}
        self.model = el.build_model(self.samples, now=el._parse(accepted[-1]["recorded_at"]))
        self.trips_learned += 1
        return verdict


def run_trip(stops, route, plan, seed, learners, trace=None):
    rng = random.Random(seed * 7 + 3)
    fixes, jam_at = make_fixes(stops, plan, seed)
    accepted, _ = gf.filter_fixes(fixes)
    cfg = sp.config()
    trip = {"id": f"t{seed}", "status": "completed", "is_test": plan["kind"] == "training",
            "driver": "qa_emulator_driver" if plan["kind"] == "emulator" else "Driver"}
    st = sp.new_state()
    snaps = {L: {} for L in learners}
    caches = {L: {} for L in learners}
    next_pred = el._parse(accepted[0]["recorded_at"])
    arrivals = {}
    for f in accepted:
        st, ds = sp.step(st, stops, f, cfg, route)
        now = el._parse(f["recorded_at"])
        for d in ds:
            if d["type"] == "visit" and d["status"] in ("visited", "passed") and d["stop_id"] not in arrivals and d.get("arrival_time"):
                arrivals[d["stop_id"]] = el._parse(d["arrival_time"])
                for L in learners:
                    recs = em.accuracy_records(snaps[L].get(d["stop_id"], []), arrivals[d["stop_id"]])
                    if plan["kind"] == "real":
                        for r in recs:
                            L.records.append({**r, "stop_id": d["stop_id"], "actual_at": arrivals[d["stop_id"]].isoformat(),
                                              "tod": el.tod(arrivals[d["stop_id"]]),
                                              "trip": trip["id"], "week": plan["week"]})
        if now >= next_pred:
            next_pred = now + timedelta(seconds=60)
            ctx = ep.context_from_state(st, stops, route, now)
            for L in learners:
                mb = sim_mapbox(stops, plan, jam_at, now, ctx, caches[L], rng)
                pr = ep.predict(ctx, L.model, mb, L.route_acc(now))
                for row in pr["stops"]:
                    if row["at_stop"]:
                        continue
                    srcs = row["sources"]
                    snaps[L].setdefault(row["stop_id"], []).append(
                        {"made_at": now, "mapbox_s": srcs.get("mapbox"), "history_s": srcs.get("history"),
                         "live_s": srcs.get("live"), "blended_s": row["eta_s"]})
                if trace is not None and L.clean and pr["stops"]:
                    nxt = pr["stops"][0]
                    trace.append({"t": now, "stop": nxt["name"], "eta_at": el._parse(nxt["eta_at"]), "delay": pr["delay"],
                                  "sources": nxt["sources"]})
    st, ds = sp.finalize(st, stops, fixes[-1]["recorded_at"], cfg)
    verdicts = {L: L.learn(trip, stops, route, accepted, fixes, st) for L in learners}
    return {"arrivals": arrivals, "verdicts": verdicts, "jam_at": jam_at}


def weekly(records, weeks):
    out = []
    for w in range(weeks):
        row = {"week": w + 1}
        for src in ("mapbox", "history", "live", "blended"):
            rs = [r for r in records if r["week"] == w and r["source"] == src]
            row[src] = em.summarize(rs)
            row[src + "_h10"] = em.summarize([r for r in rs if r["horizon_min"] == 10])
        out.append(row)
    return out


def main():
    weeks = int(sys.argv[sys.argv.index("--weeks") + 1]) if "--weeks" in sys.argv else 8
    stops, route = build_route()
    clean, polluted = Learner(True), Learner(False)
    rng = random.Random(2026)
    excluded = {}
    incident_trace = None
    n_real = n_test = 0
    for i, (start, kind) in enumerate(schedule(weeks)):
        plan = plan_trip(start, kind, rng)
        plan["week"] = (start - WEEK0).days // 7
        trace = [] if (incident_trace is None and plan["incident"] is not None and plan["week"] >= weeks // 2) else None
        res = run_trip(stops, route, plan, 100 + i, [clean, polluted], trace)
        v = res["verdicts"][clean]
        if kind == "real":
            n_real += 1
        else:
            n_test += 1
        if not v["eligible"]:
            for r in v["reasons"]:
                excluded[(kind, r)] = excluded.get((kind, r), 0) + 1
        if trace is not None:
            incident_trace = {"plan": plan, "trace": trace, "arrivals": res["arrivals"], "jam_at": res["jam_at"]}
    wk_clean, wk_poll = weekly(clean.records, weeks), weekly(polluted.records, weeks)
    print(f"route: {len(stops)} stops, {route['length_m'] / 1000:.1f} km, quality {route['quality']}")
    print(f"trips: {n_real} real + {n_test} test; clean learner learned from {clean.trips_learned}, polluted from {polluted.trips_learned}")
    print("excluded by the cleaning rules:", {f"{k}:{r}": c for (k, r), c in excluded.items()})
    print("\nweek | within +/-2 min, all horizons (MAE s)       mapbox      history      blended      live    | blended polluted")
    for a, b in zip(wk_clean, wk_poll):
        def f(x):
            return "   -   " if x["n"] == 0 else f"{x['within_2min_pct']:5.1f}% ({x['mae_s']:>4.0f})"
        print(f"  {a['week']}  |{'':38}{f(a['mapbox'])} {f(a['history'])} {f(a['blended'])} {f(a['live'])} | {f(b['blended'])}")
    print("\nlearned model (clean) — gate stretch and long-boarding stop:")
    for key, stt in sorted(clean.model["groups"].items()):
        if (f"travel|s{GATE + 1}|s{GATE + 2}" in key or f"dwell|s{LONG_STOP + 1}" in key) and key.count("*") == 1:
            print(f"   {key:40} n={stt['n']:3} median={stt['median']:6.0f}s p25={stt['p25']:6.0f} p75={stt['p75']:6.0f}")
    print("pollution check — dwell at the long-boarding stop and the gate stretch, working days:")
    for key in (f"dwell|s{LONG_STOP + 1}|s{LONG_STOP + 1}|work|*", f"dwell|s2|s2|work|*", f"travel|s{GATE + 1}|s{GATE + 2}|work|*"):
        c, p_ = clean.model["groups"].get(key), polluted.model["groups"].get(key)
        cm = [x["duration_s"] for x in clean.samples if not x.get("outlier") and key.startswith(f"{x['kind']}|{x['from_stop_id']}|{x['to_stop_id']}|{x['day_type']}")]
        pm = [x["duration_s"] for x in polluted.samples if key.startswith(f"{x['kind']}|{x['from_stop_id']}|{x['to_stop_id']}|{x['day_type']}")]
        if c and p_:
            print(f"   {key:30} clean median {c['median']:5.0f}s p90 {c['p90']:5.0f}s | polluted median {p_['median']:5.0f}s p90 {p_['p90']:5.0f}s"
                  f" | plain average clean {sum(cm) / len(cm):5.0f}s vs everything {sum(pm) / len(pm):5.0f}s")
    pol = {k: v["median"] for k, v in polluted.model["groups"].items()}
    cln = {k: v["median"] for k, v in clean.model["groups"].items()}
    drift = sorted(((abs(pol[k] - cln[k]), k) for k in cln if k in pol and k.endswith("|*|*")), reverse=True)[:3]
    print("largest median differences polluted vs clean:", [(k, round(d)) for d, k in drift])
    if incident_trace:
        it = incident_trace
        j = it["plan"]["incident"]
        print(f"\nlive incident: {it['plan']['start'].astimezone(CAIRO):%a %d %b %H:%M}, jam of {it['plan']['legs'][j]['jam_s'] / 60:.1f} min "
              f"on stretch {j + 1} -> {j + 2}, starting {it['jam_at'][j].astimezone(CAIRO):%H:%M:%S}")
        target = stops[j + 1]["id"]
        actual = it["arrivals"].get(target)
        for row in it["trace"]:
            if row["stop"] == stops[j + 1]["name"]:
                err = (row["eta_at"] - actual).total_seconds() / 60 if actual else None
                print(f"   {row['t'].astimezone(CAIRO):%H:%M:%S}  ETA {row['eta_at'].astimezone(CAIRO):%H:%M:%S}  error {err:+5.1f} min"
                      f"{'  DELAY DETECTED' if row['delay'] else ''}  {row['sources']}")
    if "--records" in sys.argv:  # the clean learner's accuracy records (demo / screenshots)
        out = sys.argv[sys.argv.index("--records") + 1]
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({"records": clean.records, "excluded": {f"{k}:{r}": c for (k, r), c in excluded.items()},
                       "trips_learned": clean.trips_learned, "stops": [s["id"] for s in stops], "week0": WEEK0.isoformat()},
                      fh, default=str)
    if "--json" in sys.argv:
        out = sys.argv[sys.argv.index("--json") + 1]
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({"weekly_clean": wk_clean, "weekly_polluted": wk_poll,
                       "excluded": {f"{k}:{r}": c for (k, r), c in excluded.items()},
                       "trips_real": n_real, "trips_test": n_test, "learned_clean": clean.trips_learned,
                       "learned_polluted": polluted.trips_learned,
                       "incident": None if not incident_trace else [
                           {"t": r["t"].isoformat(), "eta_at": r["eta_at"].isoformat(), "delay": bool(r["delay"]), "stop": r["stop"]}
                           for r in incident_trace["trace"]],
                       "incident_actual": None if not incident_trace else {
                           k: v.isoformat() for k, v in incident_trace["arrivals"].items()}}, fh, default=str, indent=1)


if __name__ == "__main__":
    main()
