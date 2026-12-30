"""TRANSPORT MODULE — how reliable each driver is, and why.

The same fairness principle as the platform's rating: a driver is compared with
people who did the SAME kind of trip (same line, else same direction and hour)
in the same weeks, never with an absolute target; few trips pull the score to
the middle; and nothing the driver did not cause counts against them:

  · a delay is judged against how late that line usually is that week, and a late
    START is what counts most (traffic after a punctual start weighs little)
  · trips without tracking are left out, unless it is proven the driver's own
    doing (location switched off, app closed by hand)
  · speed is judged only against road limits, per 100 km
  · an absence with notice (leave) never counts; "did not come" does
  · a trip that failed because of the bus or a missing driver is nobody's fault

Score 0–100 over the last 4 weeks, one row per driver per week. Below 8 measured
trips: "not enough data".
"""

from __future__ import annotations

import logging
import statistics
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
from database import supabase

log = logging.getLogger("transport_rating")

WEEKS = 4
MIN_TRIPS = 8
PRIOR = 12                       # how many average trips a new driver starts with
PARTS = {                        # weight, and the words for it are on the screens
    "start": 0.30,               # leaves the first stop on time
    "arrive": 0.22,              # on time at work / at the stops, against the same line
    "confirm": 0.18,             # answers the plan, and how fast
    "attend": 0.20,              # comes when expected
    "safe": 0.10,                # keeps to the road's limit
}
HELP_POINTS = 1.2                # for each line covered for someone else (up to 5)
COLS = "id, plan_date, line_id, name, direction, depart_min, driver_id, status, outcome, facts, cover, problem, sent_at, confirmed_at, base, pub, sim"


def week_of(d: date) -> date:
    """The working week starts on Saturday."""
    return d - timedelta(days=(d.weekday() + 2) % 7)


def load(org_id: str, a: date, b: date) -> list:
    return tc.all_rows(lambda: supabase.table("tr_trips").select(COLS).eq("org_id", org_id).gte("plan_date", a.isoformat()).lte("plan_date", b.isoformat())
                       .not_.is_("outcome", "null").order("plan_date").order("id"))


def _dt(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def compute(rows: list, absences: list, upto: date) -> dict:
    """{driver_id: {score, n, parts, detail…}} for the 4 weeks ending `upto` (inclusive)."""
    a = upto - timedelta(days=WEEKS * 7 - 1)
    rows = [r for r in rows if a.isoformat() <= r["plan_date"] <= upto.isoformat()]
    peers: dict = defaultdict(list)
    peers2: dict = defaultdict(list)
    for r in rows:
        f = r.get("facts") or {}
        if f.get("delay_s") is None or not f.get("judged"):
            continue
        peers[(r["line_id"] or r.get("name"), r["direction"])].append(f["delay_s"])
        peers2[(r["direction"], r["depart_min"] // 60)].append(f["delay_s"])
    med = {k: statistics.median(v) for k, v in peers.items() if len(v) >= 5}
    med2 = {k: statistics.median(v) for k, v in peers2.items() if len(v) >= 5}
    per: dict = defaultdict(lambda: {"n": 0, "start": [], "arrive": [], "confirm": [], "attend": [], "km": 0.0, "over_s": 0.0, "speeding": 0, "helped": 0, "late": 0, "late_start": 0, "missed": 0,
                                     "no_show": 0, "problems": 0, "unseen": 0, "own_gap": 0, "lag": [], "unconfirmed": 0, "worst": []})
    for r in rows:
        did = r.get("driver_id")
        c = r.get("cover") or {}
        f = r.get("facts") or {}
        gone = c.get("from_driver_id") if c.get("kind") in ("driver", "swap", "merged") else None
        if gone and c.get("reason") == "no_show":
            per[gone]["attend"].append(0.0)
            per[gone]["no_show"] += 1
            per[gone]["worst"].append((40, r["id"], "no_show"))
        if not did or r["status"] != "planned":
            continue
        p = per[did]
        if c.get("kind") in ("driver", "swap") and c.get("from_driver_id") not in (None, did):
            p["helped"] += 1
        if (r.get("problem") or {}).get("driver_id") == did:
            p["problems"] += 1
        # answering
        if r.get("sent_at"):
            if r.get("confirmed_at") and f.get("confirmed_by") not in ("start", "office"):
                lag = max(0.0, (_dt(r["confirmed_at"]) - _dt(r["sent_at"])).total_seconds() / 3600)
                p["lag"].append(lag)
                p["confirm"].append(1.0 if lag <= 1 else _clip(1.0 - (lag - 1) / 14, 0.35))
            else:
                p["confirm"].append(0.15)
                p["unconfirmed"] += 1
        if r["outcome"] == "missed":
            p["missed"] += 1
            p["attend"].append(0.2)
            p["worst"].append((35, r["id"], "missed"))
            continue
        p["attend"].append(1.0)
        if not f.get("tracked") or f["tracked"] < 50:
            if f.get("gap_driver"):
                p["own_gap"] += 1
                p["arrive"].append(0.3)
                p["worst"].append((18, r["id"], "gap"))
            else:
                p["unseen"] += 1
            continue
        p["n"] += 1
        s = f.get("start_delay_s")
        if s is not None:
            m = s / 60
            p["start"].append(1.0 if m <= 3 else _clip(1.0 - (m - 3) / 12))
            if m > 5:
                p["late_start"] += 1
                p["worst"].append((min(30, m * 1.6), r["id"], "late_start"))
        d = f.get("delay_s")
        if d is not None:
            usual = med.get((r["line_id"] or r.get("name"), r["direction"]), med2.get((r["direction"], r["depart_min"] // 60), 0.0))
            over = (d - max(0.0, usual)) / 60
            fault = 1.0 if s is not None and s > 300 else 0.45          # left on time, then traffic: weighs less
            p["arrive"].append(1.0 if over <= 4 else _clip(1.0 - fault * (over - 4) / 14))
            if r["outcome"] == "late":
                p["late"] += 1
                p["worst"].append((min(30, over * fault), r["id"], "late"))
        p["km"] += float(f.get("km") or 0)
        p["over_s"] += float(f.get("over_s") or 0)
        p["speeding"] += int(f.get("speeding") or 0)
        if f.get("speeding"):
            p["worst"].append((min(25, 6 + (f.get("over_s") or 0) / 12), r["id"], "speeding"))
    for x in absences:
        if x.get("reason") == "no_show" and a.isoformat() <= x["from_date"] <= upto.isoformat():
            per[x["subject_id"]]["attend"].append(0.0)
            per[x["subject_id"]]["no_show"] += 1
    pool = {k: [v for p in per.values() for v in p[k]] for k in ("start", "arrive", "confirm", "attend")}
    mean = {k: (sum(v) / len(v) if v else 0.8) for k, v in pool.items()}
    kms = sum(p["km"] for p in per.values()) or 1
    rate_all = sum(p["over_s"] for p in per.values()) / kms * 100
    day_of = {r["id"]: str(r["plan_date"])[:10] for r in rows}
    out: dict = {}
    for did, p in per.items():
        q = {}
        for k in ("start", "arrive", "confirm", "attend"):
            v = p[k]
            q[k] = (sum(v) + mean[k] * PRIOR) / (len(v) + PRIOR)
        rate = (p["over_s"] + rate_all * PRIOR * 0.35) / (p["km"] + PRIOR * 35) * 100       # seconds above the limit per 100 km
        q["safe"] = _clip(1.0 - rate / 60)
        base = sum(PARTS[k] * q[k] for k in PARTS)
        helped = min(5.0, HELP_POINTS * p["helped"])
        score = _clip(base * 100 + helped, 0, 100)
        ok = p["n"] >= MIN_TRIPS
        out[did] = {"status": "rated" if ok else "not_enough", "score": round(score, 1) if ok else None, "n": p["n"],
                    "parts": {k: round(q[k] * 100) for k in PARTS}, "counts": {k: p[k] for k in ("late", "late_start", "missed", "no_show", "problems", "helped", "speeding", "unseen", "own_gap", "unconfirmed")},
                    "km": round(p["km"]), "lag_h": round(statistics.median(p["lag"]), 1) if p["lag"] else None,
                    "trips": [{"id": i, "why": w, "day": day_of.get(i)} for _, i, w in sorted(p["worst"], reverse=True)[:6]]}
    rated = sorted((x for x in out.values() if x["score"] is not None), key=lambda x: -x["score"])
    for i, x in enumerate(rated):
        x["rank"], x["rank_of"] = i + 1, len(rated)
        x["stars"] = stars(x["score"])
    return out


def stars(score: float) -> float:
    """Half stars, so 'five' stays rare."""
    for lim, s in ((95, 5), (91.5, 4.5), (87, 4), (81, 3.5), (74, 3), (66, 2.5), (56, 2)):
        if score >= lim:
            return s
    return 1.5


def refresh(org_id: str, weeks: int = 1, today: Optional[date] = None) -> int:
    """Recompute the current week's row for everyone (and `weeks`-1 before it)."""
    today = today or tc.today()
    n = 0
    a = week_of(today) - timedelta(days=7 * (weeks - 1) + WEEKS * 7)
    rows = load(org_id, a, today)
    if not rows:
        return 0
    absences = tc.rows(supabase.table("tr_absences").select("subject_id, from_date, reason").eq("org_id", org_id).eq("kind", "driver").eq("reason", "no_show").is_("cancelled_at", "null").gte("from_date", a.isoformat()).limit(1000))
    drivers = tc.refs(org_id).drivers
    prev: dict = {}
    for i in range(weeks - 1, -1, -1):
        start = week_of(today) - timedelta(days=7 * i)
        end = min(today, start + timedelta(days=6))
        got = compute(rows, absences, end)
        if i == weeks - 1:
            prev = {r["driver_id"]: r["score"] for r in tc.rows(supabase.table("tr_ratings").select("driver_id, score").eq("org_id", org_id).eq("period_start", (start - timedelta(days=7)).isoformat())) if r["score"] is not None}
        put = []
        for did, x in got.items():
            if did not in drivers:
                continue
            t = round(x["score"] - float(prev[did]), 1) if x["score"] is not None and prev.get(did) is not None else None
            put.append({"org_id": org_id, "driver_id": did, "period_start": start.isoformat(), "status": x["status"], "score": x["score"], "stars": x.get("stars"), "rank": x.get("rank"), "rank_of": x.get("rank_of"),
                        "trend": t, "detail": {k: x[k] for k in ("n", "parts", "counts", "km", "lag_h", "trips")}, "computed_at": tc.now_utc().isoformat()})
        for part in tc.chunks(put, 200):
            supabase.table("tr_ratings").upsert(part, on_conflict="org_id,driver_id,period_start").execute()
        prev = {did: x["score"] for did, x in got.items() if x["score"] is not None}
        n += len(put)
    return n


_last: dict = {}


def keep_fresh(org_id: str) -> None:
    """Called from the engine's slow loop: at most every 30 minutes, when something finished."""
    if time.monotonic() - _last.get(org_id, -1e9) < 1800:
        return
    _last[org_id] = time.monotonic()
    refresh(org_id)


def board(org_id: str) -> list:
    """The latest rating of every driver, with the last weeks for the trend."""
    got = tc.all_rows(lambda: supabase.table("tr_ratings").select("*").eq("org_id", org_id).gte("period_start", (tc.today() - timedelta(days=70)).isoformat()).order("period_start").order("driver_id"))
    out: dict = {}
    for r in got:
        x = out.setdefault(r["driver_id"], {"driver_id": r["driver_id"], "weeks": []})
        x["weeks"].append({"w": r["period_start"], "score": float(r["score"]) if r["score"] is not None else None})
        x.update({k: r[k] for k in ("status", "stars", "rank", "rank_of", "trend", "detail", "period_start", "computed_at")}, score=float(r["score"]) if r["score"] is not None else None)
    return sorted(out.values(), key=lambda x: (x["score"] is None, -(x["score"] or 0)))
