"""TRANSPORT MODULE — the demo company's operating day (demo organisations only).

`start` makes TODAY a believable working morning at whatever hour it is pressed:
the day's own plan is moved so that "now" is its busiest moment, the part that
already happened is driven through the real engine, and from then on simulated
GPS devices send positions exactly like a provider would. Nothing downstream
knows it is simulated: arrivals, delays, speeding, covering a line and the
reports are all the product's own work.

A few situations are arranged so there is something to decide: a line whose best
answer is a bus from a nearby line, one whose best answer is a free driver, a
driver who has not confirmed, a couple of late buses, and a finished trip worth
opening. `reset` removes the simulated day and puts today's normal plan back.

`fill_history` writes past days (up to yesterday) in the same way, so reports
and ratings always end yesterday.

Guard: every entry point refuses an organisation that is not a demo one, and no
message ever leaves (WhatsApp is off for demo organisations, transport_msgs.py).
"""

from __future__ import annotations

import hashlib
import logging
import math
import random
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
import transport_engine as eng
import transport_plan as tp
import transport_rules as rules
import transport_track as tt
from database import supabase

log = logging.getLogger("transport_sim")

TICK = 5.0
HISTORY_DAYS = 28
FRESH_APP_MIN = 24 * 60        # a driver whose app was opened lately is a real person: never answered for


def is_demo(org_id: str) -> bool:
    r = tc.rows(supabase.table("organizations").select("is_demo, module").eq("id", org_id).limit(1))
    return bool(r and r[0].get("is_demo") and r[0].get("module") == "transport")


def _guard(org_id: str) -> None:
    if not is_demo(org_id):
        raise tc.bad("هذه الأداة لشركات العرض فقط.", "This tool is for demo companies only.", 403)


def rng(*key) -> random.Random:
    return random.Random(int(hashlib.sha1("|".join(map(str, key)).encode()).hexdigest()[:12], 16))


# ── recorded drives ─────────────────────────────────────────────────────────
_drives: dict = {}


def drive_of(org_id: str, route_id: str) -> Optional[dict]:
    if org_id not in _drives:
        got = tc.all_rows(lambda: supabase.table("tr_demo_drives").select("*").eq("org_id", org_id).order("route_id"), 60)
        _drives[org_id] = {r["route_id"]: {"end": r["end_s"], "visits": r["visits"], "track": r["track"]} for r in got}
    d = _drives[org_id].get(route_id)
    if d and "pts" not in d:
        d["pts"] = tt.unpack(d["track"])
    return d


class Warp:
    """A recorded drive played at another pace: base second → seconds after the planned departure."""

    def __init__(self, base: dict, plan_s: float, r: random.Random, *, begin: float = 0.0, late: float = 0.0, jam_at: float = 0.5, pause: Optional[tuple] = None,
                 fast: Optional[tuple] = None, noise: float = 0.04):
        v = base["visits"]
        arrive = float(v[-1]["arrive"]) or base["end"]
        k = plan_s / arrive
        knots = [(0.0, begin)]
        leave0 = float(v[0].get("leave") or 40)
        knots.append((leave0, begin + leave0))
        t = begin + leave0
        prev = leave0
        ends = [float(x["arrive"]) for x in v[1:]]
        share = (plan_s - leave0) / max(1.0, arrive - leave0)
        for e in ends:
            t += (e - prev) * share * (1 + r.uniform(-noise, noise))
            knots.append((e, t))
            prev = e
        knots.append((base["end"] + 1, t + (base["end"] + 1 - prev)))
        if late:
            a, b = leave0 + (arrive - leave0) * max(0.05, jam_at - 0.09), leave0 + (arrive - leave0) * min(0.93, jam_at + 0.09)
            knots = _stretch(knots, a, b, late)
        if fast:
            knots = _stretch(knots, fast[0], fast[1], -abs(fast[2]))
        if pause:
            knots = _stretch(knots, pause[0], pause[0] + 0.01, pause[1])
        self.base, self.knots, self.k = base, knots, k

    def at(self, b: float) -> float:
        ks = self.knots
        for (a0, r0), (a1, r1) in zip(ks, ks[1:]):
            if b <= a1:
                return r0 + (r1 - r0) * ((b - a0) / (a1 - a0) if a1 > a0 else 0)
        return ks[-1][1] + (b - ks[-1][0])

    def points(self, jitter: random.Random) -> list:
        """[(t, lat, lng, mps, heading)] with a point at least every ~6 s, also while standing."""
        out: list = []
        for p in self.base["pts"]:
            t = self.at(p[0])
            if out:
                gap, dist = t - out[-1][0], eng.dist_m(out[-1][1], out[-1][2], p[1], p[2])
                if gap <= 0.5:
                    continue
                n = int(gap // 7)
                for i in range(1, n + 1):
                    f = i / (n + 1)
                    still = dist < 12 or gap > 60 and dist < 400
                    la, ln = (out[-1][1], out[-1][2]) if still else (out[-1][1] + (p[1] - out[-1][1]) / (n + 2 - i), out[-1][2] + (p[2] - out[-1][2]) / (n + 2 - i))
                    out.append((out[-1][0] + gap / (n + 1), la + jitter.uniform(-1, 1) * 8e-6, ln + jitter.uniform(-1, 1) * 8e-6, 0.0 if still else dist / gap, p[4]))
                real = eng.dist_m(out[-1][1], out[-1][2], p[1], p[2]) / max(0.5, t - out[-1][0])
                v = 0.0 if (p[3] or 0) < 0.4 else max(0.0, 0.35 * (p[3] or 0) + 0.65 * real) if real < 40 else p[3]
            else:
                v = p[3]
            out.append((t, p[1], p[2], v, p[4]))
        return out


def _stretch(knots: list, a: float, b: float, extra: float) -> list:
    """Add `extra` seconds between base a and b (negative = faster there)."""
    def at(x):
        for (a0, r0), (a1, r1) in zip(knots, knots[1:]):
            if x <= a1:
                return r0 + (r1 - r0) * ((x - a0) / (a1 - a0) if a1 > a0 else 0)
        return knots[-1][1]
    ra, rb = at(a), at(b)
    if extra < 0:
        extra = -min(-extra, (rb - ra) * 0.42)
    out = [k for k in knots if k[0] < a] + [(a, ra)] + [(x, ra + (r - ra) * ((rb - ra + extra) / (rb - ra) if rb > ra else 1)) for x, r in knots if a < x < b]
    out += [(b, rb + extra)] + [(x, r + extra) for x, r in knots if x > b]
    return out


# ── who these drivers are ───────────────────────────────────────────────────
def nature(driver_id: str) -> dict:
    """Each simulated driver has habits, so ratings have something true to find."""
    r = rng("nature", driver_id)
    kind = r.random()
    good = kind < 0.6
    weak = kind > 0.9
    return {"late": r.uniform(0.0, 0.035) if good else r.uniform(0.14, 0.26) if weak else r.uniform(0.04, 0.10),
            "slow_start": r.uniform(0.0, 0.06) if good else r.uniform(0.2, 0.4) if weak else r.uniform(0.06, 0.16),
            "speed": r.uniform(0.0, 0.03) if good else r.uniform(0.15, 0.35) if weak and r.random() < 0.6 else r.uniform(0.03, 0.09),
            "confirm_min": r.uniform(3, 45) if good else r.uniform(150, 620) if weak else r.uniform(30, 200),
            "forgets": 0.01 if good else 0.16 if weak else 0.04, "absent": 0.006 if good else 0.045 if weak else 0.014, "problem": 0.012}


def _fast_spot(base: dict, r: random.Random, secs: float = 80) -> Optional[tuple]:
    """A stretch of open road where a driver could go too fast: (from, to, seconds saved)."""
    ps = base["pts"]
    out = []
    for i, p in enumerate(ps):
        if (p[3] or 0) * 3.6 > 62 and p[0] > 300:
            j = next((k for k in range(i, len(ps)) if ps[k][0] - p[0] >= secs), None)
            if j and min((x[3] or 0) * 3.6 for x in ps[i:j]) > 56:
                out.append(p[0])
    if not out:
        return None
    a = r.choice(out)
    return a, a + secs, secs * 0.27


def _over_spot(org_id: str, route_id: str, base: dict, secs: float = 64) -> Optional[tuple]:
    """Where going a little faster really passes the road's own limit: (from, to, seconds saved)."""
    try:
        from log_settings_logic import effective_log_settings
        from routers.trips import _load_active_rules
        road = eng.road_of(org_id, route_id)
        lim = eng._limits_of(org_id, {"route_id": route_id, "org_id": org_id}, _load_active_rules(org_id), effective_log_settings(org_id), road[3], road[0].get("speed_limit_kmh"))
        if lim is None:
            return None
        t0, ps, row = tc.now_utc(), base["pts"], []
        for p in ps:
            row.append((p[0], (p[3] or 0) * 3.6, lim({"lat": p[1], "lng": p[2], "speed": p[3], "heading": p[4], "accuracy": 8.0, "recorded_dt": t0 + timedelta(seconds=p[0])})))
    except Exception as exc:
        log.warning("speeding stretch %s: %s", route_id, str(exc)[:160])
        return None
    best = None
    for i in range(0, len(row), 4):
        w = [x for x in row[i:i + 240] if x[0] - row[i][0] <= secs]
        if row[i][0] < 300 or len(w) < 8 or w[-1][0] - w[0][0] < secs * 0.8 or w[-1][0] > base["end"] - 240 or any(x[2] is None for x in w) or min(x[1] for x in w) < 42:
            continue
        v, li = sorted(x[1] for x in w)[len(w) // 2], max(x[2] for x in w)
        f = ((li + 13) / v - 0.35) / 0.65                        # a point's speed is part measured, part from the pace
        if 1.02 <= f <= 1.72 and max(x[1] for x in w) * (0.35 + 0.65 * f) <= 112 and (best is None or f < best[0]):
            best = (f, row[i][0])
    return (best[1], best[1] + secs, secs * (1 - 1 / best[0])) if best else None


def make(org_id: str, row: dict, role: Optional[str], seed: str) -> Optional[dict]:
    """How this trip will be driven: {pts: [(s after planned departure, …)]}"""
    base = drive_of(org_id, row["route_id"])
    if not base:
        return None
    r = rng(seed, row["id"] if role else row.get("run_id") or row["id"], row.get("driver_id"))
    n = nature(row.get("driver_id") or "-")
    kw: dict = {"begin": r.uniform(-70, 50)}
    if role == "late":
        kw.update(late=r.uniform(14, 18) * 60, jam_at=0.3)
    elif role == "late_mild":
        kw.update(late=r.uniform(12, 13) * 60, jam_at=0.36)
    elif role == "rich":
        spot = _over_spot(org_id, row["route_id"], base) or _fast_spot(base, r, 95)
        b = base["pts"]
        q = next((p[0] for p in b if p[0] > base["end"] * 0.55 and (p[3] or 0) > 9 and all(eng.dist_m(p[1], p[2], x[1], x[2]) > 500 for x in _stop_points(base))), base["end"] * 0.55)
        kw.update(begin=170, fast=spot, pause=(q, 6.6 * 60))
    elif role == "helper":
        kw.update(begin=-150)                                # well inside his time, so that taking the other line's stops never tips him into being late
    elif role in (None, "history"):
        if r.random() < n["slow_start"]:
            kw["begin"] = r.uniform(240, 780)
        if r.random() < n["late"]:
            kw.update(late=r.uniform(11, 27) * 60, jam_at=r.uniform(0.25, 0.75))
        elif r.random() < 0.10:
            kw.update(late=r.uniform(2, 7) * 60, jam_at=r.uniform(0.2, 0.8))
        if r.random() < n["speed"]:
            kw["fast"] = _fast_spot(base, r, r.choice([60, 80, 110]))
        if r.random() < 0.03:
            q = base["end"] * r.uniform(0.35, 0.7)
            kw["pause"] = (q, r.uniform(4, 9) * 60)
        if role is None:                                     # today: nothing unplanned beyond the arranged situations
            kw = {"begin": r.uniform(-70, 60), "late": r.choice([0, 0, 0, 0, 90, 150, 240]), "jam_at": r.uniform(0.3, 0.7)}
    w = Warp(base, row["duration_min"] * 60.0, r, **kw)
    return {"pts": w.points(r)}


def _stop_points(base: dict) -> list:
    out = []
    for v in base["visits"]:
        out.append(min(base["pts"], key=lambda p: abs(p[0] - float(v["arrive"]))))
    return out


# ── past days ───────────────────────────────────────────────────────────────
def fill_history(org_id: str, days: int = HISTORY_DAYS, upto: Optional[date] = None, *, only: Optional[list] = None, say=None) -> int:
    """Write every missing past day, oldest first."""
    _guard(org_id)
    upto = upto or tc.today() - timedelta(days=1)
    have = set()
    for i in range(days):
        d = upto - timedelta(days=i)
        if tc.rows(supabase.table("tr_trips").select("id").eq("org_id", org_id).eq("plan_date", d.isoformat()).eq("sim", False).not_.is_("ended_at", "null").limit(1)):
            have.add(d.isoformat())
    todo = [d for d in (upto - timedelta(days=i) for i in range(days - 1, -1, -1)) if d.isoformat() not in have]
    if only is not None:
        todo = [d for d in todo if d in only]
    n = 0
    for d in todo:
        n += one_day(org_id, d, say=say)
    return n


def one_day(org_id: str, day: date, say=None) -> int:
    """One finished working day: its plan, who was away, who covered, and every trip as it was driven."""
    refs = tc.refs(org_id)
    r = rng("day", org_id, day)
    old = tc.rows(supabase.table("tr_trips").select("id").eq("org_id", org_id).eq("plan_date", day.isoformat()).limit(1000))
    if old:
        _wipe_day(org_id, day)
    runs = tp.due_runs(refs, day)
    if not runs:
        supabase.table("tr_days").upsert({"org_id": org_id, "plan_date": day.isoformat(), "generated_at": tc.at(day, -720).isoformat(), "published_at": tc.at(day, -360).isoformat()}).execute()
        return 0
    prev = {}
    got = tc.rpc("tr_source", {"p": {"org": org_id, "date": day.isoformat(), "runs": [x["id"] for x in runs]}}) or {}
    for x in got.get("rows") or []:
        prev[x["run_id"]] = x
    rows = []
    for run in runs:
        ln = refs.lines[run["line_id"]]
        p = prev.get(run["id"]) or {}
        did = (p.get("keep") or {}).get("driver_id") or p.get("driver_id") or ln["default_driver_id"]
        vid = (p.get("keep") or {}).get("vehicle_id") or p.get("vehicle_id") or ln["default_vehicle_id"]
        rows.append({"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"tr-demo/{org_id}/{day}/{run['id']}")), "org_id": org_id, "plan_date": day.isoformat(), "line_id": ln["id"], "run_id": run["id"],
                     "client_id": ln["client_id"], "direction": run["direction"], "route_id": run["route_id"], "name": None, "depart_min": run["depart_min"], "duration_min": run["duration_min"],
                     "expected": ln.get("expected"), "min_seats": ln.get("min_seats"), "driver_id": did, "vehicle_id": vid, "status": "planned", "source": "default", "price": ln.get("price"),
                     "base": {"driver_id": did, "vehicle_id": vid, "depart_min": run["depart_min"]}, "keep": None})
    _warm(org_id, {x["route_id"] for x in rows})
    used = {x["driver_id"] for x in rows}
    # the dispatcher sometimes swaps two drivers for good
    crews = sorted({x["line_id"] for x in rows})
    if r.random() < 0.35 and len(crews) > 4:
        a, b = r.sample(crews, 2)
        ra, rb = [x for x in rows if x["line_id"] == a], [x for x in rows if x["line_id"] == b]
        ca, cb = refs.vehicles.get(ra[0]["vehicle_id"]) or {}, refs.vehicles.get(rb[0]["vehicle_id"]) or {}
        solo = lambda who: len({x["line_id"] for x in rows if x["driver_id"] == who}) == 1
        if ca.get("seats") == cb.get("seats") and solo(ra[0]["driver_id"]) and solo(rb[0]["driver_id"]) and len(ra) == len(rb):
            da, va, db, vb = ra[0]["driver_id"], ra[0]["vehicle_id"], rb[0]["driver_id"], rb[0]["vehicle_id"]
            if all(max(ra[i]["depart_min"], rb[i]["depart_min"]) for i in range(len(ra))):
                for x in ra:
                    x.update(driver_id=db, vehicle_id=vb, source="manual")
                for x in rb:
                    x.update(driver_id=da, vehicle_id=va, source="manual")
    away = [x for x in refs.drivers if x in used and r.random() < nature(x)["absent"]][:4]
    gone_abs = []
    spare = [x for x in refs.drivers if x not in used and not refs.driver_off(x, day)]
    r.shuffle(spare)
    said = tc.at(day, -400)
    out_t, out_trips, tracks = [], [], []
    for who in away:
        mine = [x for x in rows if x["driver_id"] == who]
        late_word = r.random() < 0.4                         # told us only that morning
        want = max([x for t in mine for x in (t.get("expected"), t.get("min_seats")) if x is not None], default=0)
        sub = next((s for s in spare if (refs.vehicles.get((refs.drivers[s].get("usual_vehicle_id"))) or {}).get("seats", 0) >= want or not refs.drivers[s].get("usual_vehicle_id")), None)
        gone_abs.append({"org_id": org_id, "kind": "driver", "subject_id": who, "from_date": day.isoformat(), "to_date": day.isoformat(), "reason": r.choice(["sick", "sick", "family", "no_show"]), "note": None,
                         "created_at": tc.at(day, mine[0]["depart_min"] - 40 if late_word else -300).isoformat()})
        for x in mine:
            if sub is None:
                x["_missed"] = True
                x["driver_id"] = None
                x["pub_driver"] = who
                continue
            v = (refs.drivers[sub].get("usual_vehicle_id")) or x["vehicle_id"]
            x["keep"] = {"driver_id": who, "vehicle_id": x["vehicle_id"]}
            x["cover"] = {"kind": "driver", "from_driver_id": who, "from_vehicle_id": x["vehicle_id"], "reason": "absent", "by": "منى فاروق", "at": tc.at(day, mine[0]["depart_min"] - 32 if late_word else -280).isoformat()}
            x.update(driver_id=sub, vehicle_id=v if (refs.vehicles.get(v) or {}).get("seats", 0) >= want else x["vehicle_id"], source="cover")
        if sub:
            spare.remove(sub)
    for x in rows:
        did = x["driver_id"]
        x.pop("pub_driver", None)
        missed = x.pop("_missed", False)
        n = nature(did) if did else None
        pub = {k: x.get(k) for k in tp.PUB_KEYS}
        x.update(pub=pub, published_at=said.isoformat(), sent_at=said.isoformat() if did else None, updated_at=said.isoformat())
        if missed:
            x.update(outcome="missed", facts={"why": "no_driver"})
            out_t.append(x)
            continue
        q = rng("answer", x["id"])
        first = (x.get("cover") or {}).get("at")
        base_at = max(said, eng._dt(first)) if first else said
        if q.random() > n["forgets"]:
            lag = max(1.0, n["confirm_min"] * q.uniform(0.3, 1.8)) if not first else q.uniform(1, 6)
            dep = tc.at(day, x["depart_min"])
            c = min(base_at + timedelta(minutes=lag), dep - timedelta(minutes=q.uniform(12, 55)))
            c = max(c, base_at + timedelta(seconds=50))
            x["seen_at"], x["confirmed_at"] = (c - timedelta(seconds=q.uniform(15, 400) if lag > 8 else 20)).isoformat(), c.isoformat()
        if q.random() < n["problem"]:
            x["problem"] = {"kind": q.choice(["bus", "late"]), "note": None, "at": tc.at(day, x["depart_min"] - q.uniform(15, 60)).isoformat(), "driver_id": did,
                            "resolved_at": tc.at(day, x["depart_min"] - 8).isoformat(), "resolved_by": "office"}
        got = drive_row(org_id, day, x, "history", f"h{day}")
        if got is None:
            continue
        out_trips.append(got["trip"])
        tracks.append(got["track"])
        x.update(got["row"])
        if not x.get("confirmed_at"):
            x.update(confirmed_at=x["started_at"], seen_at=x["started_at"])
            x["facts"]["confirmed_by"] = "start"
        out_t.append(x)
    if gone_abs:
        supabase.table("tr_absences").insert(gone_abs).execute()
        tc.forget(org_id)
    for part in tc.chunks(out_trips, 200):
        supabase.table("trips").insert(part).execute()
    keys = sorted({k for x in out_t for k in x})
    for part in tc.chunks([{k: x.get(k) for k in keys} for x in out_t], 150):
        supabase.table("tr_trips").insert([{**x, "locked": False, "sim": False, "rev": 1} for x in part]).execute()
    for part in tc.chunks(tracks, 60):
        supabase.table("tr_tracks").insert(part).execute()
    supabase.table("tr_days").upsert({"org_id": org_id, "plan_date": day.isoformat(), "revision": 2, "generated_at": tc.at(day, -720).isoformat(), "published_at": said.isoformat(),
                                      "source_date": got.get("day") if isinstance(got, dict) else None, "sim": False}).execute()
    tp.forget_day(org_id, day)
    if say:
        say(day, len(out_t), len(out_trips))
    return len(out_trips)


def _warm(org_id: str, route_ids: set) -> None:
    """Read every road once, several at a time."""
    from concurrent.futures import ThreadPoolExecutor

    def one(i):
        eng.road_of(org_id, i)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, [i for i in route_ids if i]))


def drive_row(org_id: str, day: date, x: dict, role: Optional[str], seed: str) -> Optional[dict]:
    """A whole finished trip, judged by the real engine."""
    spec = make(org_id, x, role, seed)
    if not spec:
        return None
    dep = tc.at(day, x["depart_min"])
    pts = spec["pts"]
    began = dep + timedelta(seconds=pts[0][0])
    tid = str(uuid.uuid4())
    trip = {"id": tid, "org_id": org_id, "driver_id": x["driver_id"], "vehicle_id": x["vehicle_id"], "route_id": x["route_id"], "status": "completed", "started_at": began.isoformat(),
            "start_mode": "manual", "tracking_source": "device"}
    lv = eng.Live(trip, {**x, "plan_date": day.isoformat()}, light=True)
    feed = [{"at": dep + timedelta(seconds=p[0]), "lat": p[1], "lng": p[2], "speed": p[3], "heading": p[4]} for p in tt.thin(pts, 8.0)]
    lv.add(feed)
    v = lv.visits.get(lv.stops[-1]["id"]) if lv.stops else None
    arr = eng._dt((v or {}).get("arrival_time")) or lv.last
    end = min(lv.last, arr + timedelta(seconds=60))
    lv.state, ds = eng.sp.finalize(lv.state, lv.stops, end.isoformat(), lv.cfg)
    lv._keep(ds)
    with eng._lock:
        eng._visits[:] = [z for z in eng._visits if z["trip_id"] != tid]
    lv.whole()
    got = lv.facts(end)
    trip.update(ended_at=end.isoformat(), end_reason="auto_completed", summary=got["summary"], summary_at=end.isoformat(), last_fix_at=lv.last.isoformat(), last_signal_at=lv.last.isoformat(),
                progress_state={"k": lv.state.get("k")})
    return {"trip": trip, "track": {"trip_id": tid, "org_id": org_id, "n": len(lv.pts), "t0": lv.t0.isoformat(), "data": tt.pack(lv.pts)},
            "row": {"trip_id": tid, "started_at": began.isoformat(), "ended_at": end.isoformat(), "outcome": got["outcome"], "facts": {**got["facts"], "started_by": "driver"}}, "live": lv}


def _wipe_day(org_id: str, day: date) -> None:
    """Remove one demo day completely (its trips, tracks, notices, history)."""
    _guard(org_id)
    ids = [r["trip_id"] for r in tc.rows(supabase.table("tr_trips").select("trip_id").eq("org_id", org_id).eq("plan_date", day.isoformat()).limit(1000)) if r["trip_id"]]
    a, b = tc.at(day, 0), tc.at(day, 1440 + 360)
    ids += [r["id"] for r in tc.rows(supabase.table("trips").select("id").eq("org_id", org_id).eq("status", "active").gte("started_at", a.isoformat()).lt("started_at", b.isoformat()).limit(1000))]
    for i in ids:
        eng.drop(i)
    asg = [r["assignment_id"] for r in tc.rows(supabase.table("tr_trips").select("assignment_id").eq("org_id", org_id).eq("plan_date", day.isoformat()).limit(1000)) if r["assignment_id"]]
    for t in ("tr_notices", "tr_messages", "tr_changes", "tr_merges", "tr_trips"):
        supabase.table(t).delete().eq("org_id", org_id).eq("plan_date", day.isoformat()).execute()
    for part in tc.chunks(list(dict.fromkeys(ids)), 80):
        supabase.table("alert_events").delete().eq("org_id", org_id).in_("trip_id", part).execute()
        supabase.table("trips").delete().eq("org_id", org_id).in_("id", part).execute()
    for part in tc.chunks(asg, 80):
        supabase.table("assignments").delete().eq("org_id", org_id).in_("id", part).execute()
    supabase.table("tr_days").delete().eq("org_id", org_id).eq("plan_date", day.isoformat()).execute()
    tp.forget_day(org_id, day)


# ── the live day ────────────────────────────────────────────────────────────
_runs: dict = {}              # org -> Run
_lock = threading.RLock()


class Run:
    def __init__(self, org_id: str, rec: dict):
        self.org = org_id
        self.day = date.fromisoformat(rec["plan_date"])
        self.seed = str(rec["seed"])
        self.config = rec.get("config") or {}
        self.state = rec.get("state") or {}
        self.roles = self.config.get("roles") or {}
        self.specs: dict = {}
        self.custom: dict = self.state.get("custom") or {}   # row_id -> {t0, data, route, driver, vehicle, start}
        self.answers: dict = {}
        self.parked_at = 0.0
        self.homes: dict = self.config.get("homes") or {}    # vehicle -> (lat, lng) while it waits
        self.saved = time.monotonic()

    # how a row is driven now: (start datetime, points with absolute seconds from planned departure)
    def spec(self, r: dict) -> Optional[dict]:
        c = self.custom.get(r["id"])
        if c:
            s = self.specs.get(("c", r["id"], c["t0"]))
            if s is None:
                t0 = eng._dt(c["t0"])
                s = {"t0": t0, "pts": tt.unpack(c["data"]), "start": eng._dt(c["start"])}
                self.specs[("c", r["id"], c["t0"])] = s
            return s
        key = (r["id"], r.get("driver_id"), r["route_id"], r["depart_min"])
        s = self.specs.get(key)
        if s is None:
            m = make(self.org, r, self.roles.get(r["id"]), self.seed)
            if not m:
                return None
            t0 = tc.at(self.day, r["depart_min"])
            s = {"t0": t0, "pts": m["pts"], "start": t0 + timedelta(seconds=m["pts"][0][0])}
            self.specs[key] = s
        return s


def status(org_id: str) -> dict:
    r = tc.rows(supabase.table("tr_sim").select("status, started_at, plan_date, scene:config->scene, updated_at").eq("org_id", org_id).limit(1))
    x = r[0] if r else {"status": "idle"}
    if x.get("status") in ("running", "starting") and x.get("plan_date") and x["plan_date"] < (tc.today() - timedelta(days=1)).isoformat():
        x["status"] = "idle"
    x.setdefault("scene", None)
    return x


# The company as it was before anyone tried things out: reset brings it back, so the same
# day can be shown again and again. Taken once at the first start after a reset.
BASE = {"tr_lines": ("id", ("default_driver_id", "default_vehicle_id", "days", "expected", "active", "archived_at")),
        "tr_runs": ("id", ("default_driver_id", "default_vehicle_id", "depart_min", "duration_min", "active")),
        "tr_drivers": ("profile_id", ("status", "status_note", "usual_vehicle_id")),
        "tr_vehicles": ("vehicle_id", ("status", "status_note"))}


def _base_now(org_id: str) -> dict:
    return {"at": tc.now_utc().isoformat(),
            **{t: {r[k]: [r[c] for c in cols] for r in tc.all_rows(lambda t=t, k=k, cols=cols: supabase.table(t).select(",".join((k, *cols))).eq("org_id", org_id).order(k))}
               for t, (k, cols) in BASE.items()}}


def _base_back(org_id: str, base: Optional[dict]) -> None:
    """Undo what was tried: the coming days start from the last real plan again, and people,
    buses and lines are as they were. Things added since then stay."""
    _guard(org_id)
    for r in tc.rows(supabase.table("tr_days").select("plan_date").eq("org_id", org_id).gt("plan_date", tc.today().isoformat()).limit(400)):
        _wipe_day(org_id, date.fromisoformat(r["plan_date"]))
    if not base:
        return
    for t, (k, cols) in BASE.items():
        was = base.get(t) or {}
        for r in tc.all_rows(lambda t=t, k=k, cols=cols: supabase.table(t).select(",".join((k, *cols))).eq("org_id", org_id).order(k)):
            w = was.get(r[k])
            diff = {c: v for c, v in zip(cols, w) if r[c] != v} if w else {}
            if diff:
                supabase.table(t).update(diff).eq("org_id", org_id).eq(k, r[k]).execute()
    for t in ("tr_absences", "tr_overrides"):
        supabase.table(t).delete().eq("org_id", org_id).gte("created_at", base["at"]).execute()


def start(org_id: str) -> dict:
    """One tap. Answers at once; the day is ready a little later (status 'running')."""
    _guard(org_id)
    st = status(org_id)
    base = _base_of(org_id) or _base_now(org_id)
    if st["status"] == "starting" and st.get("updated_at") and (tc.now_utc() - eng._dt(st["updated_at"])).total_seconds() < 240:
        return st
    supabase.table("tr_sim").upsert({"org_id": org_id, "status": "starting", "started_at": tc.now_utc().isoformat(), "plan_date": tc.today().isoformat(), "config": {"base": base}, "state": {},
                                     "updated_at": tc.now_utc().isoformat()}).execute()
    threading.Thread(target=_start, args=(org_id,), daemon=True, name="transport-sim-start").start()
    return status(org_id)


def _start(org_id: str) -> None:
    try:
        begin(org_id)
    except Exception as exc:
        log.exception("sim start failed")
        supabase.table("tr_sim").update({"status": "idle", "state": {"error": str(exc)[:300]}, "updated_at": tc.now_utc().isoformat()}).eq("org_id", org_id).execute()


def _still(org_id: str, rows: dict) -> None:
    """After a server restart the engine may have read yesterday's demo trips back a moment before they were wiped."""
    with eng._lock:
        old = [k for k, x in eng._live.items() if x.org == org_id and x.row_id not in rows]
    for k in old:
        eng.drop(k)


def _clear(org_id: str) -> None:
    eng.load_org(org_id)
    with _lock:
        _runs.pop(org_id, None)
    rec = tc.rows(supabase.table("tr_sim").select("plan_date").eq("org_id", org_id).limit(1))
    for d in {tc.today(), date.fromisoformat(rec[0]["plan_date"]) if rec and rec[0].get("plan_date") else tc.today()}:
        _wipe_day(org_id, d)
    _still(org_id, {})
    supabase.table("tr_absences").delete().eq("org_id", org_id).eq("note", "sim").execute()
    supabase.table("tr_positions").delete().eq("org_id", org_id).execute()
    with eng._lock:
        for v in [v for v, p in eng._pos.items() if p["org"] == org_id]:
            eng._pos.pop(v, None)
            eng._dev_at.pop(v, None)
            eng._near.pop(v, None)
            eng._changed.discard(v)
    tc.forget(org_id)


def _base_of(org_id: str) -> Optional[dict]:
    r = tc.rows(supabase.table("tr_sim").select("base:config->base").eq("org_id", org_id).limit(1))
    return (r[0].get("base") if r else None) or None


def reset(org_id: str) -> dict:
    """The simulated day disappears, and so does everything tried since it started."""
    _guard(org_id)
    base = _base_of(org_id)
    _clear(org_id)
    _base_back(org_id, base)
    tc.forget(org_id)
    supabase.table("tr_sim").upsert({"org_id": org_id, "status": "idle", "started_at": None, "plan_date": None, "config": {}, "state": {}, "updated_at": tc.now_utc().isoformat()}).execute()
    tp.prepare(org_id, tc.today(), force=True)
    tp.prepare(org_id, tc.today() + timedelta(days=1))
    return status(org_id)


SCENE = {                     # chosen by qa/transport_demo_scene.py from the demo lines
    "at": 435,                # the plan's own minute that becomes "now"
}


def _evening(rows: list, shift: int) -> None:
    """Only the morning moves to now. The afternoon keeps its own hours, or a late start would push the returns into the night
    and take the drivers' rest before tomorrow; a driver whose morning now ends after his return leaves when he is free."""
    late = [r for r in rows if r["depart_min"] - shift >= 720]
    keep = {id(r) for r in late}
    free: dict = {}
    for r in rows:
        if id(r) not in keep:
            for k in (r["driver_id"], r["vehicle_id"], r["line_id"]):
                if k:
                    free[k] = max(free.get(k, 0), r["depart_min"] + r["duration_min"] + 45)
    for r in sorted(late, key=lambda r: r["depart_min"]):
        at = max(r["depart_min"] - shift, *[free.get(k, 0) for k in (r["driver_id"], r["vehicle_id"], r["line_id"]) if k] or [0])
        r["depart_min"] = r["base"]["depart_min"] = int(-(-at // 5) * 5)
        for k in (r["driver_id"], r["vehicle_id"]):
            if k:
                free[k] = r["depart_min"] + r["duration_min"] + 10


def begin(org_id: str) -> None:
    t_all = time.monotonic()
    scene = {**SCENE, **((tc.rows(supabase.table("tr_settings").select("settings").eq("org_id", org_id).limit(1)) or [{}])[0].get("settings") or {}).get("sim_scene", {})}
    _clear(org_id)
    fill_history(org_id, 9)
    refs = tc.refs(org_id, fresh=True)
    now = tc.now_utc()
    day = tc.today()
    m = tc.minute_of(day, now)
    shift = round(m - scene["at"])
    if m - shift < scene["at"]:
        shift = int(m) - scene["at"]
    # the full working day (all lines), whatever weekday it is
    full = next(d for d in (day - timedelta(days=i) for i in range(1, 9)) if tc.dow(d) in (0, 1, 2, 3, 4))
    src = {x["run_id"]: x for x in tc.rows(supabase.table("tr_trips").select("*").eq("org_id", org_id).eq("plan_date", full.isoformat()).limit(1000))}
    by_code = {ln["code"]: ln for ln in refs.lines.values()}
    code_of = {ln["id"]: ln["code"] for ln in refs.lines.values()}
    rows = []
    seed = str(int(now.timestamp()) // 60 % 100000)
    for run in refs.runs.values():
        ln = refs.lines.get(run["line_id"])
        s = src.get(run["id"])
        if not ln or not ln.get("active", True) or not s:
            continue
        b = s.get("base") or {}
        did, vid = b.get("driver_id"), b.get("vehicle_id")
        did = ln["default_driver_id"] if did not in refs.drivers else did
        rows.append({"id": str(uuid.uuid4()), "org_id": org_id, "plan_date": day.isoformat(), "line_id": ln["id"], "run_id": run["id"], "client_id": ln["client_id"], "direction": run["direction"],
                     "route_id": run["route_id"], "name": None, "depart_min": run["depart_min"] + shift, "duration_min": run["duration_min"], "expected": ln.get("expected"), "min_seats": ln.get("min_seats"),
                     "driver_id": did, "vehicle_id": vid, "status": "planned", "source": "default", "price": ln.get("price"), "sim": True, "rev": 1, "locked": False,
                     "base": {"driver_id": did, "vehicle_id": vid, "depart_min": run["depart_min"] + shift}})
    _evening(rows, shift)
    first_in = {}
    for r in sorted(rows, key=lambda r: r["depart_min"]):
        first_in.setdefault(code_of[r["line_id"]], r)
    roles: dict = {}
    for role, codes in (scene.get("roles") or {}).items():
        for c in codes if isinstance(codes, list) else [codes]:
            if c in first_in:
                roles[first_in[c]["id"]] = role
    named = {v: k for k, v in roles.items()}
    # everyone was told yesterday evening and most have answered
    said = now - timedelta(minutes=min(900, max(420, m)))
    real = _real_people(org_id)
    for r in rows:
        n, q = nature(r["driver_id"]), rng(seed, "a", r["id"])
        r.update(pub={k: r.get(k) for k in tp.PUB_KEYS}, published_at=said.isoformat(), sent_at=said.isoformat(), seen_at=None, confirmed_at=None, problem=None, cover=None, outcome=None, facts=None,
                 trip_id=None, started_at=None, ended_at=None)
        if r["driver_id"] in real and r["depart_min"] > m:
            continue
        role = roles.get(r["id"])
        if role != "silent":
            c = said + timedelta(minutes=min(n["confirm_min"], 300) * q.uniform(0.4, 1.3))
            r.update(seen_at=(c - timedelta(seconds=q.uniform(20, 300))).isoformat(), confirmed_at=c.isoformat())
    # what needs a person
    ab, now_i = [], now.isoformat()
    for role in ("merge_best", "driver_best"):
        rid = named.get(role)
        r = next((x for x in rows if x["id"] == rid), None)
        if not r:
            continue
        who = r["driver_id"]
        if role == "merge_best":                              # he told the app this morning
            r["problem"] = {"kind": "bus", "note": None, "at": (now - timedelta(minutes=3)).isoformat(), "driver_id": who}
        else:                                                 # the office was told by phone
            ab.append({"org_id": org_id, "kind": "driver", "subject_id": who, "from_date": day.isoformat(), "to_date": day.isoformat(), "reason": "family", "note": "sim"})
    if ab:
        supabase.table("tr_absences").insert(ab).execute()
        tc.forget(org_id)
        refs = tc.refs(org_id, fresh=True)
    keys = sorted({k for x in rows for k in x})
    for part in tc.chunks([{k: x.get(k) for k in keys} for x in rows], 120):
        supabase.table("tr_trips").insert(part).execute()
    supabase.table("tr_days").upsert({"org_id": org_id, "plan_date": day.isoformat(), "revision": 2, "generated_at": (said - timedelta(hours=5)).isoformat(), "published_at": said.isoformat(), "sim": True}).execute()
    tp.forget_day(org_id, day)
    d = tp.get_day(org_id, day, fresh=True)
    # where every bus waits
    homes = {}
    for r in sorted(rows, key=lambda r: -r["depart_min"]):
        f = refs.place(r["route_id"]).get("first")
        if f:
            q = rng("home", r["vehicle_id"])
            homes[r["vehicle_id"]] = [f["lat"] + q.uniform(-1, 1) * 6e-4, f["lng"] + q.uniform(-1, 1) * 6e-4]
    busy = {r["vehicle_id"] for r in rows}
    depots = scene.get("depots") or [[29.9790, 31.4040], [29.9237, 30.9023]]
    idle = [v for v in refs.vehicles if v not in busy]
    for i, v in enumerate(sorted(idle, key=lambda v: str(refs.vehicles[v]["no"]))):
        q = rng("depot", v)
        p = depots[i % len(depots)]
        homes[v] = [p[0] + q.uniform(-1, 1) * 9e-4, p[1] + q.uniform(-1, 1) * 9e-4]
    b = named.get("driver_best")
    if b:
        r = d.rows[b]
        near = scene.get("near") or None
        f = refs.place(r["route_id"]).get("first")
        want = max(x for x in (r.get("expected") or 0, r.get("min_seats") or 0))
        cand = [dv for dv in refs.drivers.values() if dv.get("usual_vehicle_id") in idle and (refs.vehicles[dv["usual_vehicle_id"]].get("seats") or 0) >= want and not refs.driver_off(dv["id"], day)]
        if cand and (near or f):
            pick = sorted(cand, key=lambda x: (refs.vehicles[x["usual_vehicle_id"]]["seats"], x["name"]))[0]
            homes[pick["usual_vehicle_id"]] = near or [f["lat"] + 0.021, f["lng"] + 0.017]
    run = {"org_id": org_id, "status": "starting", "plan_date": day.isoformat(), "shift_min": shift, "seed": int(seed), "config": {"base": _base_of(org_id), "roles": roles, "homes": homes, "scene": {k: code_of[d.rows[v]["line_id"]] for k, v in named.items() if v in d.rows}},
           "state": {}, "updated_at": now_i}
    supabase.table("tr_sim").upsert(run).execute()
    R = Run(org_id, run)
    _still(org_id, d.rows)
    _park(R, d, now, force=True)
    _catch_up(R, d, refs, now)
    with _lock:
        _runs[org_id] = R
    supabase.table("tr_sim").update({"status": "running", "updated_at": tc.now_utc().isoformat()}).eq("org_id", org_id).execute()
    log.info("sim ready in %.0f s", time.monotonic() - t_all)
    try:
        _tomorrow(org_id, day + timedelta(days=1), {d.rows[v]["driver_id"] for v in named.values() if v in d.rows})
    except Exception as exc:
        log.warning("tomorrow's leave not set: %s", str(exc)[:200])


def _tomorrow(org_id: str, day: date, busy: set) -> None:
    """Two drivers off and one bus in the workshop, so tomorrow's plan has something to decide.
    Skipped when the office already worked on that plan. Cleared with the simulated day."""
    d = tp.prepare(org_id, day)
    if d.meta.get("published_at") or not d.rows or any(r["source"] not in ("default",) for r in d.rows.values()):
        return
    picked: list = []
    for r in sorted((r for r in d.rows.values() if r["direction"] == "in" and r["driver_id"] and r["vehicle_id"] and r["driver_id"] not in busy), key=lambda r: rng("off", day, r["run_id"]).random()):
        if all(r["driver_id"] != p["driver_id"] and r["client_id"] != p["client_id"] for p in picked):
            picked.append(r)
        if len(picked) == 3:
            break
    if len(picked) < 3:
        return
    a, b, c = picked
    end = (day + timedelta(days=2)).isoformat()
    supabase.table("tr_absences").insert([
        {"org_id": org_id, "kind": "driver", "subject_id": a["driver_id"], "from_date": day.isoformat(), "to_date": end, "reason": "annual", "note": "sim"},
        {"org_id": org_id, "kind": "driver", "subject_id": b["driver_id"], "from_date": day.isoformat(), "to_date": day.isoformat(), "reason": "family", "note": "sim"},
        {"org_id": org_id, "kind": "vehicle", "subject_id": c["vehicle_id"], "from_date": day.isoformat(), "to_date": day.isoformat(), "reason": "service", "note": "sim"}]).execute()
    tc.forget(org_id)
    tp.prepare(org_id, day)


def _real_people(org_id: str) -> set:
    since = (tc.now_utc() - timedelta(minutes=FRESH_APP_MIN)).isoformat()
    return {r["profile_id"] for r in tc.rows(supabase.table("tr_drivers").select("profile_id").eq("org_id", org_id).gte("app_seen_at", since))}


def _pts(s: dict, a: Optional[datetime], b: datetime) -> list:
    lo = (a - s["t0"]).total_seconds() if a else -1e9
    hi = (b - s["t0"]).total_seconds()
    return [{"at": s["t0"] + timedelta(seconds=p[0]), "lat": p[1], "lng": p[2], "speed": p[3], "heading": p[4]} for p in s["pts"] if lo < p[0] <= hi]


def _catch_up(R: Run, d: tp.Day, refs: tc.Refs, now: datetime) -> None:
    """Everything that would already have happened today, driven through the engine at once."""
    due = []
    for r in list(d.rows.values()):
        if R.roles.get(r["id"]) in ("merge_best", "driver_best", "silent"):
            continue
        s = R.spec(r)
        if s and s["start"] <= now:
            due.append((r, s))
    _warm(R.org, {r["route_id"] for r, _ in due})
    over, live = [], []
    for r, s in due:
        (over if s["t0"] + timedelta(seconds=s["pts"][-1][0] - 5) <= now else live).append((r, s))
    ch, trips, tracks = [], [], []
    for r, s in over:                                        # finished: judged whole
        g = _done(R, d, r, s)
        trips.append(g["trip"])
        tracks.append(g["track"])
        ch.append({"id": r["id"], "set": g["row"]})
        last = g["live"].pts[-1]
        eng._place(R.org, r["vehicle_id"], {"at": g["live"].last, "lat": last[1], "lng": last[2], "speed": 0.0, "heading": last[4]}, "device")
    for part in tc.chunks(trips, 150):
        supabase.table("trips").insert(part).execute()
    for part in tc.chunks(tracks, 60):
        supabase.table("tr_tracks").insert(part).execute()
    act = [{"id": str(uuid.uuid4()), "org_id": R.org, "driver_id": r["driver_id"], "vehicle_id": r["vehicle_id"], "route_id": r["route_id"], "status": "active", "started_at": s["start"].isoformat(),
            "start_mode": "manual", "tracking_source": "device"} for r, s in live]
    made = {}
    for part in tc.chunks(act, 150):
        for t in supabase.table("trips").insert(part).execute().data:
            made[(t["driver_id"], t["route_id"])] = t
    for r, s in live:
        t = made.get((r["driver_id"], r["route_id"]))
        if t:
            ch.append({"id": r["id"], "set": {"trip_id": t["id"], "started_at": t["started_at"], "facts": {"started_by": "driver"}}})
    tp._rpc_apply(d, ch, {"id": None, "name": None}, source="system", log_it=False)
    for r, s in live:
        t = made.get((r["driver_id"], r["route_id"]))
        if not t:
            continue
        lv = eng.Live(t, d.rows[r["id"]])
        pts = _pts(s, None, now)
        if len(pts) > 60:
            pts = _thin(pts[:-20]) + pts[-20:]
        with eng._lock:
            eng._live[t["id"]] = lv
        lv.add(pts)
        if lv.pts:
            eng._place(R.org, r["vehicle_id"], pts[-1], "device")
            eng._dev_at[r["vehicle_id"]] = pts[-1]["at"]
    eng.flush()
    eng.save_tracks([x for x in eng._live.values() if x.org == R.org])


def _thin(pts: list) -> list:
    t0 = pts[0]["at"]
    raw = [((p["at"] - t0).total_seconds(), p["lat"], p["lng"], p["speed"], p["heading"]) for p in pts]
    return [{"at": t0 + timedelta(seconds=p[0]), "lat": p[1], "lng": p[2], "speed": p[3], "heading": p[4]} for p in tt.thin(raw, 9.0)]


def _done(R: Run, d: tp.Day, r: dict, s: dict) -> dict:
    global make
    keep = make
    try:
        # drive_row builds the spec again from the same seed; hand it this one
        def same(*_a, **_k):
            return {"pts": s["pts"]}
        make = same
        return drive_row(R.org, R.day, r, None, R.seed)
    finally:
        make = keep


def _park(R: Run, d: tp.Day, now: datetime, force: bool = False) -> None:
    """A parked bus still reports its place every minute."""
    if not force and time.monotonic() - R.parked_at < 55:
        return
    R.parked_at = time.monotonic()
    refs = tc.refs(R.org)
    j = random.Random(int(time.time()))
    for v in refs.vehicles:
        if refs.vehicle_off(v, R.day) and v not in R.homes:
            continue
        if eng.running(v):
            continue
        p = eng._pos.get(v)
        h = [p["a_lat"], p["a_lng"]] if p else R.homes.get(v)
        if not h or v in {c.get("vehicle") for c in R.custom.values() if c.get("until") and eng._dt(c["until"]) > now}:
            continue
        eng._place(R.org, v, {"at": now, "lat": h[0] + j.uniform(-1, 1) * 1.2e-5, "lng": h[1] + j.uniform(-1, 1) * 1.2e-5, "speed": 0.0, "heading": (p or {}).get("heading") or 0.0}, "device")
        eng._dev_at[v] = now


# ── each tick ───────────────────────────────────────────────────────────────
def tick() -> None:
    for org_id in list(_runs):
        R = _runs.get(org_id)
        if R is None:
            continue
        try:
            _tick(R)
        except Exception as exc:
            log.warning("sim tick: %s", str(exc)[:200])


def _tick(R: Run) -> None:
    now = tc.now_utc()
    d = tp.get_day(R.org, R.day)
    real = _real_cached(R.org)
    for r in list(d.rows.values()):
        if r["status"] != "planned" or not r.get("driver_id") or not r.get("vehicle_id") or not r.get("pub") or r.get("ended_at") or r.get("outcome"):
            continue
        lv = eng.by_row(r["id"])
        role = R.roles.get(r["id"])
        if lv is None:
            if r.get("trip_id"):
                continue
            blocked = role in ("merge_best", "driver_best") and r["driver_id"] == (r.get("base") or {}).get("driver_id")
            if blocked or tc.refs(R.org).driver_off(r["driver_id"], R.day):
                continue
            if r["driver_id"] in real:
                continue                                     # a person holds this driver's phone: they press Start
            if (r.get("cover") or {}).get("kind") in ("driver", "swap") and r["id"] not in R.custom:
                _come(R, d, r, now)
            s = R.spec(r)
            if not s:
                continue
            c = R.custom.get(r["id"])
            if c and c.get("way"):
                _on_the_way(R, r, c, now)
            if s["start"] <= now and not (role == "silent" and not r.get("confirmed_at") and now < s["t0"] + timedelta(minutes=2)):
                if role == "silent" and not c and s["start"] < now - timedelta(seconds=40):
                    _shifted(R, r, s, now)
                    s = R.spec(r)
                    if s["start"] > now:
                        continue
                lv = eng.start(R.org, R.day, r, max(s["start"], now - timedelta(seconds=30)), source="device", by="driver")
        if lv is None or lv.ended:
            continue
        if lv.route_id != (R.custom.get(r["id"]) or {}).get("route", r["route_id"] if r["id"] not in R.custom else None) and r["route_id"] != _spec_route(R, r):
            _reroad(R, r, lv, now)
        s = R.spec(r)
        if not s:
            continue
        pts = _pts(s, lv.last, now)
        if pts:
            eng.feed(R.org, r["vehicle_id"], pts, "device")
    _park(R, d, now)
    _answers(R, now, real)
    if time.monotonic() - R.saved > 20:
        R.saved = time.monotonic()
        supabase.table("tr_sim").update({"state": {"custom": R.custom}, "updated_at": now.isoformat()}).eq("org_id", R.org).execute()


_real: dict = {}


def _real_cached(org_id: str) -> set:
    hit = _real.get(org_id)
    if not hit or time.monotonic() - hit[0] > 60:
        hit = _real[org_id] = (time.monotonic(), _real_people(org_id))
    return hit[1]


def _spec_route(R: Run, r: dict) -> str:
    c = R.custom.get(r["id"])
    if c:
        return c["route"]
    first = r["route_id"] if drive_of(R.org, r["route_id"]) else None
    return first or ((r.get("cover") or {}).get("route_before"))


def _shifted(R: Run, r: dict, s: dict, now: datetime) -> None:
    """Starts late: the same drive from this moment."""
    d = now - s["start"]
    R.custom[r["id"]] = {"t0": (s["t0"] + d).isoformat(), "data": tt.pack(s["pts"]), "start": now.isoformat(), "route": r["route_id"], "vehicle": r["vehicle_id"]}


def _road_drive(R: Run, coords: list, stops: list, seed: int) -> Optional[dict]:
    """A new drive on a given road (a stand-in on the way, or a line that took more stops)."""
    import demo_sim
    if len(coords) < 2:
        return None
    ch, eff = 0.0, []
    for a, b in zip(coords, coords[1:]):
        L = eng.dist_m(a[1], a[0], b[1], b[0])
        v = 38 if ch % 9000 < 3500 else 58
        if not eff or eff[-1]["kmh"] != v:
            eff.append({"a": ch, "b": ch, "kmh": v})
        ch += L
        eff[-1]["b"] = ch
    try:
        d = demo_sim.drive(coords, [{"id": str(i), "name": s["name"], "lat": s["lat"], "lng": s["lng"], "at": None, "dwell_s": 40} for i, s in enumerate(stops)], eff, seed=seed, cap_kmh=78.0,
                           timetable=False, tail_s=60, pace=1.0)
    except Exception as exc:
        log.warning("road drive: %s", str(exc)[:160])
        return None
    return {"pts": [(f[0], f[1], f[2], f[3], f[4]) for f in d["fixes"]], "end": d["end_s"], "visits": d["visits"]}


def _come(R: Run, d: tp.Day, r: dict, now: datetime) -> None:
    """A stand-in was assigned: the bus drives to the first stop, then the line begins."""
    import transport_lines as lines
    refs = tc.refs(R.org)
    first = refs.place(r["route_id"]).get("first")
    p = eng.position(r["vehicle_id"], 60)
    s = R.spec(r)
    if not s:
        return
    way = None
    ready = now + timedelta(seconds=60)
    if p and first and eng.dist_m(p["lat"], p["lng"], first["lat"], first["lng"]) > 250:
        road = lines.directions([(p["lat"], p["lng"]), (first["lat"], first["lng"])])
        coords = road["coords"] if road else [[p["lng"], p["lat"]], [first["lng"], first["lat"]]]
        dr = _road_drive(R, coords, [{"name": "-", "lat": coords[0][1], "lng": coords[0][0]}, {"name": "+", "lat": coords[-1][1], "lng": coords[-1][0]}], len(coords))
        if dr:
            want = (eng._dt((r.get("cover") or {}).get("ready_at")) or now + timedelta(seconds=dr["end"])) - now
            k = max(0.55, min(1.5, want.total_seconds() / max(60.0, dr["end"])))
            pts = [(x[0] * k + 45, x[1], x[2], (x[3] or 0) / k, x[4]) for x in dr["pts"]]
            way = {"t0": now.isoformat(), "data": tt.pack(pts)}
            ready = now + timedelta(seconds=pts[-1][0])
    begin_at = max(ready, s["start"])
    move = begin_at - s["start"]
    R.custom[r["id"]] = {"t0": (s["t0"] + move).isoformat(), "data": tt.pack(s["pts"]), "start": begin_at.isoformat(), "route": r["route_id"], "vehicle": r["vehicle_id"], "way": way,
                         "until": begin_at.isoformat()}


def _on_the_way(R: Run, r: dict, c: dict, now: datetime) -> None:
    key = ("w", r["id"], c["way"]["t0"])
    s = R.specs.get(key)
    if s is None:
        s = R.specs[key] = {"t0": eng._dt(c["way"]["t0"]), "pts": tt.unpack(c["way"]["data"])}
    p = eng._pos.get(r["vehicle_id"])
    pts = _pts(s, p["at"] if p else None, now)
    if pts:
        eng._place(R.org, r["vehicle_id"], pts[-1], "device")
        eng._dev_at[r["vehicle_id"]] = pts[-1]["at"]


def _reroad(R: Run, r: dict, lv, now: datetime) -> None:
    """The running bus was given more stops (or they were taken back): it drives the new road from here."""
    row = eng.road_of(R.org, r["route_id"])
    coords, stops = row[3], row[1]
    if not coords or not lv.pts:
        return
    if lv.route_id != r["route_id"]:
        eng.reroute(lv, r["route_id"])
    here = lv.pts[-1]
    i = min(range(len(coords)), key=lambda i: eng.dist_m(coords[i][1], coords[i][0], here[1], here[2]) + (0 if i >= 0 else 0))
    left = [s for s in stops[min(lv.state.get("k", 0), len(stops)):]]
    rest = [[here[2], here[1]]] + [list(c) for c in coords[i + 1:]]
    dr = _road_drive(R, rest, [{"name": "-", "lat": here[1], "lng": here[2]}] + left, len(rest)) if left and len(rest) > 1 else None
    if not dr:
        return
    end = lv.planned.get(stops[-1]["id"])
    want = (end - now).total_seconds() if end else dr["end"]
    arrive = float(dr["visits"][-1]["arrive"]) or dr["end"]
    k = max(0.8, min(1.6, want / max(60.0, arrive)))
    pts = [(x[0] * k, x[1], x[2], (x[3] or 0) / k, x[4]) for x in dr["pts"]]
    R.custom[r["id"]] = {"t0": now.isoformat(), "data": tt.pack(pts), "start": lv.started.isoformat(), "route": r["route_id"], "vehicle": r["vehicle_id"]}


def _answers(R: Run, now: datetime, real: set) -> None:
    """Simulated drivers read and confirm what they are sent — today's changes, and a plan published for tomorrow."""
    for day in (R.day, R.day + timedelta(days=1)):
        d = tp.get_day(R.org, day)
        if not d.rows:
            continue
        ch = []
        per: dict = {}
        for r in d.rows.values():
            if r["status"] != "planned" or not r.get("sent_at") or r.get("confirmed_at") or not r.get("driver_id") or r["driver_id"] in real or R.roles.get(r["id"]) in ("silent", "merge_best", "driver_best") and not r.get("cover"):
                continue
            per.setdefault(r["driver_id"], []).append(r)
        for did, rs in per.items():
            sent = max(eng._dt(r["sent_at"]) for r in rs)
            q = rng(R.seed, did, sent.isoformat())
            x = q.random()
            lag = q.uniform(8, 25) if day == R.day else q.uniform(6, 50) if x < 0.55 else q.uniform(50, 170) if x < 0.88 else q.uniform(170, 900) if x < 0.96 else 1e9
            age = (now - sent).total_seconds()
            for r in rs:
                if age >= lag:
                    ch.append((day, {"id": r["id"], "set": {"confirmed_at": now.isoformat(), "seen_at": r.get("seen_at") or now.isoformat()}}))
                elif age >= lag * 0.6 and not r.get("seen_at"):
                    ch.append((day, {"id": r["id"], "set": {"seen_at": now.isoformat()}}))
        if ch:
            tp._rpc_apply(d, [c for _, c in ch], {"id": None, "name": None}, source="driver", log_it=False)


def resume() -> None:
    """After a deploy or restart: carry on with the running demo day."""
    for rec in tc.rows(supabase.table("tr_sim").select("*").eq("status", "running")):
        if rec["org_id"] in _runs or not rec.get("plan_date") or rec["plan_date"] < (tc.today() - timedelta(days=1)).isoformat() or not is_demo(rec["org_id"]):
            continue
        eng.load_org(rec["org_id"])
        with _lock:
            _runs[rec["org_id"]] = Run(rec["org_id"], rec)


_started = False


def start_worker() -> None:
    global _started
    import os
    if _started or not tc.enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0" or os.getenv("TRANSPORT_SIM", "1") == "0":
        return
    _started = True

    def loop():
        time.sleep(4)
        while True:
            t = time.monotonic()
            try:
                if int(t) % 60 < TICK:
                    resume()
                tick()
            except Exception as exc:
                log.warning("sim: %s", str(exc)[:200])
            time.sleep(max(0.5, TICK - (time.monotonic() - t)))
    threading.Thread(target=loop, name="transport-sim", daemon=True).start()
