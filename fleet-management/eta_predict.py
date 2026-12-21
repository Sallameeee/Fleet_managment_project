"""LAYERED ETA PREDICTION (pure functions; eta_runtime.py feeds it live data).

For every stop still ahead, three independent estimates of "seconds from now":

  live     where the bus is on the route right now and how fast it is moving:
           the remaining distance at the recent speed, later stretches at that
           speed (kept between 4 and 15 m/s), plus the expected dwell at stops.
  mapbox   Mapbox Directions with live traffic (driving-traffic) for the
           remaining stretches, scaled to the distance left since it was fetched,
           plus the expected dwell (Mapbox knows roads, not bus stops).
  history  what this route's REAL past trips took on each stretch and at each
           stop at this time of day and type of day (eta_learn.lookup: only
           trusted buckets). Stretches without enough history borrow the live
           estimate; with less than half of the time covered by real history the
           source is not used for that stop.

CALIBRATION — each source's own measured bias on this route (e.g. Mapbox
predicting 15 % too early on mornings at a university gate it does not know) is
removed first: est / (1 + bias), the bias shrunk toward 0 while measurements
are few.

BLENDING — never a fixed rule. Each source carries an error model
sigma = rel_err x seconds + 30 s, where rel_err is that source's MEASURED median
relative error on this route (eta_accuracy rows, prior blended in until there are
enough of them). Weights are sigma^-4 (inverse variance, sharpened because the sources' errors
are correlated), so the source that has been more
accurate on this route automatically counts more: as the route's history grows
and beats Mapbox on its recurring patterns, the blend moves to it by itself.
A source measured more than twice as wrong as the best one on this stop is left
out. The spread reported with the ETA combines the blended error and the
disagreement between the sources; a wide spread makes the ETA "approximate"
(shown as "حوالي").

UNUSUAL DELAY — on the stretch being driven: when the bus is behind its normal
progress by >= max(2 min, half the usual stretch time) AND moving at less than
half the usual speed, every source gets the expected extra delay added at once:
as long as the jam has lasted so far (jam durations are heavy-tailed, so the
time already lost is the best single guess of the time still to lose), capped
at twice the usual stretch time; later stretches are stretched by up to 25 %
(congestion tends to persist). The payload says so.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

import eta_learn as el

SOURCES = ("live", "mapbox", "history")
PRIOR_REL = {"live": 0.35, "mapbox": 0.22, "history": 0.25}
PRIOR_N = 10.0              # prior counts as 10 measured arrivals
DEFAULT_DWELL_S = 60.0
LIVE_MIN_MPS, LIVE_MAX_MPS = 4.0, 15.0
CUR_MIN_MPS = 1.0           # floor for the stretch being driven (a jam)
APPROX_SPREAD_S = 120.0
# The sources' errors are correlated (they share the bus position and the same
# road), so plain inverse variance (power 2) under-rewards the better source;
# power 4 lets a source that is measurably better clearly lead.
WEIGHT_POWER = 4


def _shrink(m: Optional[dict], key: str, parent: float) -> float:
    if not m or m.get(key) is None:
        return parent
    n = float(m.get("n") or 0)
    return (n * float(m[key]) + PRIOR_N * parent) / (n + PRIOR_N)


def calibration(route_acc: Optional[dict], source: str, stop_id: Optional[str] = None, tod: Optional[str] = None) -> tuple:
    """(relative error after bias removal, bias) of a source, from the MEASURED
    accuracy on this route: prior -> route -> this stop -> this stop at this time
    of day, each level shrunk toward the one above while it has few
    measurements (eta_metrics.route_accuracy). A source that keeps predicting
    15 % too early for one stop in the morning gets corrected there."""
    acc = route_acc or {}
    if "route" not in acc:  # flat {source: stats}
        acc = {"route": acc}
    rel, b = PRIOR_REL[source], 0.0
    levels = [(acc.get("route") or {}).get(source)]
    if stop_id is not None:
        levels.append(((acc.get("stop") or {}).get(stop_id) or {}).get(source))
        if tod is not None:
            levels.append(((acc.get("stop_tod") or {}).get(f"{stop_id}|{tod}") or {}).get(source))
    for m in levels:
        if m:
            rel = _shrink({**m, "v": m.get("rel_db", m.get("rel"))}, "v", rel)
            b = _shrink(m, "bias", b)
    return rel, max(-0.5, min(0.5, b))


def rel_error(route_acc: Optional[dict], source: str) -> float:
    """Route-level measured relative error of a source (see calibration())."""
    return calibration(route_acc, source)[0]


def _sigma(rel: float, secs: float) -> float:
    return rel * max(secs, 0.0) + 30.0


def predict(ctx: dict, model: Optional[dict], mapbox: Optional[dict], route_acc: Optional[dict]) -> dict:
    """ctx: now (datetime), stops [{id, name, stop_order, dwell_s}], k (next stop
    index), at_stop (bus waiting at stop k), arrived_at (datetime | None),
    dep_prev_at (departure from stop k-1 | None), rem_m (distance left to stop
    k), stretch_m [distance stop j -> j+1 for every j], first_m (distance stop
    k-1 -> k, or None before stop 1), speed (m/s | None).
    mapbox: {"cur": {"s", "rem_m"}, "legs": {"a>b": s}} (any part may be missing).
    Returns {"stops": [...], "delay": {...} | None, "weights": {...}}."""
    now = ctx["now"]
    stops = ctx["stops"]
    k = ctx["k"]
    n = len(stops)
    if k >= n:
        return {"stops": [], "delay": None, "weights": {}}
    speed = ctx.get("speed")
    v_live = min(LIVE_MAX_MPS, max(LIVE_MIN_MPS, speed or 0.0))
    rem_m = max(0.0, ctx.get("rem_m") or 0.0)
    at_stop = bool(ctx.get("at_stop"))
    stretch = ctx.get("stretch_m") or [None] * n
    first_m = ctx.get("first_m")
    dep = ctx.get("dep_prev_at")

    # -- the stretch being driven (k-1 -> k): [value, came from the source itself]
    live0 = 0.0 if at_stop else rem_m / v_live
    part = {"live": (live0, True), "history": (live0, False), "mapbox": (live0, False)}
    delay = None
    if at_stop:
        part = {s: (0.0, True) for s in SOURCES}
    else:
        if k > 0 and first_m:
            h = el.lookup(model, "travel", stops[k - 1]["id"], stops[k]["id"], dep or now)
            if h:
                frac_left = min(1.0, rem_m / first_m) if first_m > 0 else 1.0
                part["history"] = (h["median"] * frac_left, True)
                if dep is not None and h["median"] > 0:
                    late = (now - dep).total_seconds() - (1.0 - frac_left) * h["median"]
                    usual_v = first_m / h["median"]
                    if late >= max(120.0, 0.5 * h["median"]) and (speed or 0.0) < 0.5 * usual_v:
                        # A jam's remaining length is best guessed by how long it
                        # has lasted so far (heavy-tailed durations), capped.
                        extra = min(late, 2.0 * h["median"])
                        delay = {"from_stop_id": stops[k - 1]["id"], "to_stop_id": stops[k]["id"],
                                 "late_s": round(late), "usual_s": round(h["median"]), "extra_s": round(extra),
                                 "factor": round(1.0 + 0.25 * min(1.0, late / h["median"]), 3)}
        mcur = (mapbox or {}).get("cur") or {}
        if mcur.get("s") is not None and mcur.get("rem_m"):
            part["mapbox"] = (float(mcur["s"]) * min(1.5, rem_m / float(mcur["rem_m"])), True)
        if delay:
            part = {s: (v + delay["extra_s"], c) for s, (v, c) in part.items()}
    factor = delay["factor"] if delay else 1.0
    legs = (mapbox or {}).get("legs") or {}

    tod_now = el.tod(now)
    tot = {s: part[s][0] for s in SOURCES}
    cov = {s: (part[s][0] if part[s][1] else 0.0) for s in SOURCES}
    out = []
    for j in range(k, n):
        if j > k:
            when = now + timedelta(seconds=tot["live"])
            # dwell at stop j-1 (the first stop's wait follows the schedule: not added)
            dw, dw_hist = 0.0, False
            if j - 1 > 0 and not stops[j - 1].get("skip_dwell"):  # skip_dwell: nobody to pick up there today
                st = el.lookup(model, "dwell", stops[j - 1]["id"], stops[j - 1]["id"], when)
                planned = stops[j - 1].get("dwell_s")
                dw, dw_hist = (st["median"], True) if st else ((float(planned) if planned else DEFAULT_DWELL_S), False)
                if j - 1 == k and at_stop and ctx.get("arrived_at") is not None:
                    dw = max(0.0, dw - (now - ctx["arrived_at"]).total_seconds())
            dist = stretch[j - 1] or 0.0
            live_leg = dist / v_live * factor
            h = el.lookup(model, "travel", stops[j - 1]["id"], stops[j]["id"], when)
            m_leg = legs.get(f"{stops[j - 1]['id']}>{stops[j]['id']}")
            add = {"live": (live_leg, True),
                   "history": ((h["median"] * factor, True) if h else (live_leg, False)),
                   "mapbox": ((float(m_leg) * factor, True) if m_leg is not None else (live_leg, False))}
            for s in SOURCES:
                v, own = add[s]
                tot[s] += dw + v
                cov[s] += (v if own else 0.0) + (dw if (s != "history" or dw_hist) else 0.0)
        est = {s: max(0.0, tot[s]) for s in SOURCES
               if s == "live" or (tot[s] <= 0 and cov[s] >= 0) or cov[s] >= 0.5 * tot[s]}
        if not ((mapbox or {}).get("cur") or legs):
            est.pop("mapbox", None)
        if model is None:
            est.pop("history", None)
        # calibration: each source's own measured bias (this route / stop / time
        # of day) is removed, and its measured error sets its weight
        cal = {s: calibration(route_acc, s, stops[j]["id"], tod_now) for s in est}
        est = {s: v / (1.0 + cal[s][1]) for s, v in est.items()}
        measured = dict(est)  # every source keeps being recorded and measured
        rels = {s: cal[s][0] for s in est}
        # A source measured more than twice as wrong as the best one here only
        # adds noise to the blend (it is still measured, so it can come back).
        best = min(rels.values())
        est = {s: v for s, v in est.items() if rels[s] <= 2.0 * best}
        rels = {s: rels[s] for s in est}
        ws = {s: 1.0 / (_sigma(rels[s], est[s]) ** WEIGHT_POWER) for s in est}
        tw = sum(ws.values())
        blend = sum(ws[s] * est[s] for s in est) / tw if tw else 0.0
        dis = sum(ws[s] * (est[s] - blend) ** 2 for s in est) / tw if tw else 0.0
        sig_b = min((_sigma(rels[s], est[s]) for s in est), default=0.0)
        spread = math.sqrt(sig_b * sig_b + dis)
        here = j == k and at_stop
        if here:
            blend, spread = 0.0, 0.0
        approx = (not here) and (spread > APPROX_SPREAD_S or (blend > 240 and spread / blend > 0.25) or set(est) <= {"live"})
        out.append({"stop_id": stops[j]["id"], "stop_order": stops[j].get("stop_order"), "name": stops[j].get("name"),
                    "eta_s": round(blend), "eta_at": (now + timedelta(seconds=blend)).isoformat(),
                    "spread_s": round(spread), "approx": bool(approx), "at_stop": here,
                    "sources": {s: round(v) for s, v in measured.items()},
                    "weights": {s: round(ws[s] / tw, 3) for s in est} if tw else {}})
    return {"stops": out, "delay": delay,
            "weights": {s: round(rel_error(route_acc, s), 3) for s in SOURCES}}


def context_from_state(state: dict, stops: list, route: Optional[dict], now: datetime) -> dict:
    """The prediction inputs from the SHARED stop rule's state (the server's
    trips.progress_state, or a replay): where the bus is on the route, the stop
    it heads to, whether it is waiting there, when it left the previous stop."""
    import stop_progress as sp
    n = len(stops)
    k = min(int(state.get("k") or 0), n)
    recs = state.get("stops") or {}
    lf = state.get("last_fix")
    ok = bool(route and route.get("ok"))
    rm = state.get("rm") if ok else None
    pl = (route or {}).get("stops") or {}
    stretch = [el.stretch_distance(route, stops[j], stops[j + 1]) for j in range(n - 1)] + [None]
    ctx = {"now": now, "k": k, "stops": [{"id": s["id"], "name": s.get("name"), "stop_order": s.get("stop_order"),
                                          "dwell_s": s.get("dwell_s")} for s in stops],
           "stretch_m": stretch, "speed": state.get("speed_ema"), "at_stop": False, "arrived_at": None,
           "dep_prev_at": None, "rem_m": None, "first_m": None}
    if k >= n:
        return ctx
    rec = recs.get(stops[k]["id"]) or {}
    if state.get("inside") == stops[k]["id"] and rec.get("arrived"):
        ctx["at_stop"] = True
        ctx["arrived_at"] = el._parse(rec["entered_at"]) if rec.get("entered_at") else None
    if k > 0:
        prev = recs.get(stops[k - 1]["id"]) or {}
        t = prev.get("last_inside_at") if prev.get("status") == "visited" and prev.get("arrived") else prev.get("closest_at")
        ctx["dep_prev_at"] = el._parse(t) if t else None
        ctx["first_m"] = stretch[k - 1]
    if rm is not None and rm.get("on") and stops[k]["id"] in pl:
        ctx["rem_m"] = max(0.0, pl[stops[k]["id"]]["along"] - rm["a"])
    elif lf:
        ctx["rem_m"] = sp.haversine_m(lf["lat"], lf["lng"], stops[k]["lat"], stops[k]["lng"]) * 1.3
    return ctx
