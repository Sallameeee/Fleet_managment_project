"""Fills the day, in three stages, each starting from the best plan so far:

  first_plan  every trip in order of time to the driver it costs least, yesterday's driver first
  routing     OR-Tools routing with time windows and guided local search
  rebuild     takes pieces out of a few duties and puts everything back in another
              order, on the exact cost of each duty (length of the day, waiting, the
              hand-over of a shared bus), which OR-Tools can only approximate quickly

Each stage does a fixed amount of work, so the same input gives the same plan. The
time limit is only a safety net: when it is what ended the search, the result says
so (`reproducible` is false).
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import Optional

from .board import Board, Plan, up

SCALE = 10                             # OR-Tools counts in whole numbers
BIG = 10 ** 6
ROUTING_STEPS = 150                    # how much work each stage does at effort 1, up to about 300 trips and 30 duties
REBUILDS = 20000                       # a larger day gets fewer steps, each of which takes longer


def work(b: Board, steps: int) -> int:
    return max(20, int(b.st.effort * steps * min(1.0, 10000 / (b.n * len(b.slots))) ** 0.5))


@dataclass
class Solved:
    plan: Plan
    seconds: float
    reproducible: bool
    stopped_by: str
    stages: dict                       # trips covered after each stage


def fair_share(b: Board, covered: float) -> dict:
    """How many trips each driver should have: by the hours he is available, corrected by the last days."""
    return shares(b.day, {d: [s.window for s in ss] for d, ss in b.slots_of.items() if not b.driver[d].only_given}, covered)


def shares(day, windows: dict, covered: float) -> dict:
    hours = {}
    for d, ws in windows.items():
        h = 0.0
        for w in ws:
            top = min(w.to_shift[1], 1620.0) if w.goes_on else w.to_shift[1]
            h += min(max(60.0, top - w.from_shift[0] + 60.0), day.settings.soft_length_min)
        hours[d] = h
    whole = sum(hours.values()) or 1.0
    share = {d: covered * h / whole for d, h in hours.items()}
    hist = {h.driver: h for h in day.history if h.driver in hours}
    if hist:
        rate = {d: h.points / h.days for d, h in hist.items()}
        per_hour = sum(rate.values()) / (sum(hours[d] for d in rate) or 1.0)
        for d, r in rate.items():                     # who did more lately gets a little less today
            share[d] += max(-3.0, min(3.0, per_hour * hours[d] - r))
    return {d: max(1.0, float(round(x + 0.49))) for d, x in share.items()}


def first_plan(b: Board, pinned: bool = True) -> Plan:
    """Trips in order of time, each to the driver it costs least; first the ones a driver had yesterday, back to him."""
    p = Plan(b)
    if pinned:
        for k, ids in locked_chains(b).items():
            p.put(k, ids)
    todo = b.order(p.open())
    for i, slots in [*((i, [s for s in b.slots if s.driver.id in b.was[i]]) for i in todo if b.was[i]), *((i, b.slots) for i in todo)]:
        best = None
        for s in slots if p.where[i] is None else ():
            got = p.best_place(s.i, i)
            if got and (best is None or got[0] < best[0] - 1e-6):
                best = (got[0], s.i, got[1])
        if best:
            p.put(best[1], best[2])
    return p


def locked_chains(b: Board) -> dict:
    out: dict = {}
    for i in b.lock:
        for s in b.slots:
            if b.may[s.i][i]:
                out.setdefault(s.i, []).append(i)
    return {k: b.order(v) for k, v in out.items()}


def solve(b: Board) -> Solved:
    t0 = time.monotonic()
    st = b.st
    if not b.slots or not b.n:
        return Solved(Plan(b), 0.0, True, "nothing to plan", {})
    left = lambda: st.time_limit_s - (time.monotonic() - t0)       # noqa: E731
    p = first_plan(b)
    pts = sum(b.points[i] for i in range(b.n) if p.where[i] is not None)
    p.share = fair_share(b, pts * 1.12)                    # the search usually finds this much more
    stages = {"first": len(p.where) - len(p.open())}
    try:
        q, cut = routing(b, p, max(1.0, left() * 0.4))
    except Exception as e:                                 # a plan is always given back: this stage only improves it
        q, cut = None, False
        stages["routing_error"] = f"{type(e).__name__}: {e}"[:200]
    if q is not None and q.total() < p.total() - 1e-6:
        p = q
    stages["routing"] = len(p.where) - len(p.open())
    p, late = rebuild(p, work(b, REBUILDS), lambda: left() <= 0)
    for i in b.order(p.open()):                            # nothing that is worth taking stays behind
        got = min(((*g, s.i) for s in b.slots for g in [p.best_place(s.i, i)] if g), key=lambda g: (g[0], g[2]), default=None)
        if got and got[0] - b.strange[got[2]][i] < b.worth[i]:      # never left open only because nobody there knows it
            p.put(got[2], got[1])
    stages["rebuild"] = len(p.where) - len(p.open())
    cut = cut or late
    return Solved(p, time.monotonic() - t0, not cut, "time limit" if cut else "work done", stages)


# ── OR-Tools ────────────────────────────────────────────────────────────────
def routing(b: Board, start: Plan, seconds: float) -> tuple:
    """(plan or None, was it cut by the clock)."""
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    st, w, n, S = b.st, b.st.weights, b.n, len(b.slots)
    starts, ends = [n + s for s in range(S)], [n + S + s for s in range(S)]
    N = n + 2 * S
    base = -min([0, *b.e, *(int(s.ready) for s in b.slots if s.running)]) + 60
    horizon = max(*(b.l[i] + b.busy[i] for i in range(n)), *(up(s.ready) for s in b.slots if s.ready > -1e6), 0) + base + 60
    mgr = pywrapcp.RoutingIndexManager(N, S, starts, ends)
    R = pywrapcp.RoutingModel(mgr)

    cost = [[0] * N for _ in range(N)]
    move = [[0] * N for _ in range(N)]
    for i in range(n):
        row, go, K, T = cost[i], move[i], b.K[i], b.T[i]
        for j in range(n):
            go[j] = T[j]
            if b.can_follow[i] >> j & 1:                   # waiting that no choice of start times can avoid
                row[j] = round(SCALE * (w.empty_km * K[j] + w.waiting_min * max(0, b.e[j] - b.l[i] - T[j])))
            else:
                row[j] = BIG
        for s in b.slots:
            row[ends[s.i]] = round(SCALE * w.home_km * b.ek[s.i][i])
            go[ends[s.i]] = b.busy[i]
    for s in b.slots:
        km = w.empty_km if s.running else w.home_km
        for i in range(n):
            cost[starts[s.i]][i] = round(SCALE * km * b.sk[s.i][i])
            if s.running:
                move[starts[s.i]][i] = b.sd[s.i][i] - up(s.ready)
    R.SetArcCostEvaluatorOfAllVehicles(R.RegisterTransitMatrix(cost))
    R.AddDimension(R.RegisterTransitMatrix(move), horizon, horizon, False, "time")
    time_ = R.GetDimensionOrDie("time")
    solver = R.solver()
    locked = locked_chains(b)
    slot_of = {i: k for k, ids in locked.items() for i in ids}
    for i in range(n):
        idx = mgr.NodeToIndex(i)
        time_.CumulVar(idx).SetRange(b.e[i] + base, b.l[i] + base)
        ok = [s.i for s in b.slots if b.may[s.i][i]]
        if i in slot_of:
            R.VehicleVar(idx).SetValues([slot_of[i]])
        else:
            R.AddDisjunction([idx], round(SCALE * b.worth[i]))
            if len(ok) < S:
                R.VehicleVar(idx).SetValues([-1, *ok])
    for s in b.slots:
        a, z = R.Start(s.i), R.End(s.i)
        if s.running:
            time_.CumulVar(a).SetValue(up(s.ready) + base)
            time_.SlackVar(a).SetRange(0, horizon)
        elif s.ready > -1e6:
            time_.CumulVar(a).SetMin(max(0, up(s.ready) + base))
        if st.hard_length_min is not None:
            time_.SetSpanUpperBoundForVehicle(max(0, int(st.hard_length_min - s.worked)), s.i)
        R.AddVariableMinimizedByFinalizer(time_.CumulVar(z))
        for o, gap, same in s.before:                      # rest, or the bus of another driver
            solver.Add(time_.CumulVar(a) + 10 * BIG * (2 - R.ActiveVehicleVar(o) - R.ActiveVehicleVar(s.i))
                       >= time_.CumulVar(R.End(o)) + up(gap))
    if any(x for row in b.extra for x in row):
        vec = [R.RegisterUnaryTransitVector([round(SCALE * x) for x in b.extra[s.i]] + [0] * (2 * S)) for s in b.slots]
        R.AddDimensionWithVehicleTransits(vec, 0, BIG, True, "extra")
        extra = R.GetDimensionOrDie("extra")
        for s in b.slots:
            extra.SetCumulVarSoftUpperBound(R.End(s.i), 0, 1)
    if w.unfair_trip:
        R.AddDimension(R.RegisterUnaryTransitVector(b.points + [0] * (2 * S)), 0, 2 * n + 1, True, "load")
        load = R.GetDimensionOrDie("load")
        for d, ss in b.slots_of.items():
            for s, top in zip(ss, _split(b, ss, start.share.get(d, n))):
                load.SetCumulVarSoftUpperBound(R.End(s.i), top, round(SCALE * w.unfair_trip * 2))

    q = pywrapcp.DefaultRoutingSearchParameters()
    q.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    q.time_limit.FromMilliseconds(int(seconds * 1000))
    q.solution_limit = work(b, ROUTING_STEPS)
    q.lns_time_limit.FromSeconds(30)                       # never cut one step by the clock: it would change the plan
    R.CloseModelWithParameters(q)
    first = R.ReadAssignmentFromRoutes([[mgr.NodeToIndex(i) for i in c] for c in start.chain], True)
    t0 = time.monotonic()
    sol = R.SolveFromAssignmentWithParameters(first, q) if first else R.SolveWithParameters(q)
    timed = time.monotonic() - t0 >= seconds * 0.98
    if sol is None:
        return None, timed
    chains = []
    for s in range(S):
        c, x = [], sol.Value(R.NextVar(R.Start(s)))
        while not R.IsEnd(x):
            c.append(mgr.IndexToNode(x))
            x = sol.Value(R.NextVar(x))
        chains.append(c)
    return exact(b, chains, start.share), timed


def _split(b: Board, ss: list, share: float) -> list:
    """A night driver's fair share over his two duties, by how many trips each could hold."""
    if len(ss) == 1:
        return [int(share)]
    room = [sum(b.may[s.i]) or 1 for s in ss]
    return [max(1, round(share * x / sum(room))) for x in room]


def exact(b: Board, chains: list, share: dict) -> Plan:
    """The same chains with exact times. A trip that does not fit exactly is taken out again."""
    p = Plan(b, share=share)
    for s in sorted(b.slots, key=lambda s: (s.window.from_shift[0], s.i)):
        c = list(chains[s.i])
        while c and not p.put(s.i, c):
            best = None
            for x in range(len(c)):
                if c[x] in b.lock:
                    continue
                got = p.attempt(s.i, c[:x] + c[x + 1:])
                if got and (best is None or got[0] < best[0]):
                    best = (got[0], x)
            c.pop(best[1] if best else len(c) - 1)
    return p


# ── take out and put back ───────────────────────────────────────────────────
def rebuild(p: Plan, steps: int, late, seed: int = 1, hot: float = 200.0, cold: float = 4.0) -> tuple:
    """(best plan, was it cut by the clock). Small pieces of up to four duties around one moment are taken out,
    then every open trip is offered again, each time in another order. A slightly worse plan is accepted at
    first and hardly ever at the end."""
    b, rnd = p.b, random.Random(seed)
    worth, S, pts = b.worth, len(b.slots), b.points
    who = [[k for k in range(S) if b.may[k][i]] for i in range(b.n)]
    mid = [(b.e[i] + b.l[i]) / 2 for i in range(b.n)]
    near = [sorted(range(b.n), key=lambda j: (abs(mid[j] - mid[i]) + 3 * min(b.K[i][j], b.K[j][i]), j))[:80] for i in range(b.n)]
    linked = [{k, *(o for o, _g, _s in b.slots[k].before), *(o for o, _g, _s in b.slots[k].after)} for k in range(S)]
    name = [s.driver.id for s in b.slots]
    fits: list = [{} for _ in range(S)]                    # slot -> trip -> what adding it costs, until the slot changes

    def put(k: int, chain: list) -> bool:
        for o in linked[k]:
            fits[o].clear()
        return p.put(k, chain)

    def fit(k: int, i: int) -> Optional[tuple]:
        c, best = p.chain[k], None
        for x in b.places_for(c, i):
            new = c[:x] + [i] + c[x:]
            got = p.attempt(k, new)
            if got and (best is None or got[0] < best[0]):
                best = (got[0], new)
        return None if best is None else (best[0] - p.cost[k], best[1])

    now = p.total()
    best, keep = now, p.copy()
    heat, cool = hot, (cold / hot) ** (1 / max(1, steps))
    for step in range(steps):
        if step % 16 == 0 and late():
            return keep, True
        old: dict = {}
        seed_, want = rnd.randrange(b.n), rnd.randint(1, 4)
        for j in (seed_, *near[seed_]):
            k = p.where[j]
            if k is None or k in old:
                continue
            c = p.chain[k]
            size = rnd.randint(1, min(4, len(c)))
            x = c.index(j)
            a = rnd.randint(max(0, x - size + 1), min(x, len(c) - size))
            rest = c[:a] + [q for q in c[a:a + size] if q in b.lock] + c[a + size:]
            if len(rest) == len(c):
                continue
            if put(k, rest):
                old[k] = c
                if len(old) == want:
                    break
        todo, r = p.open(), rnd.random()
        rnd.shuffle(todo)
        if r < 0.35:
            todo.sort(key=lambda i: len(who[i]))
        elif r < 0.6:
            todo.sort(key=lambda i: mid[i])
        elif r < 0.7:
            todo.sort(key=lambda i: -mid[i])
        elif r < 0.85:
            todo.sort(key=lambda i: -b.dur[i])
        for i in todo:
            pick = None
            for k in who[i]:
                got = fits[k].get(i, 0)
                if got == 0:
                    got = fits[k][i] = fit(k, i)
                if got is None or rnd.random() < 0.01:     # now and then look past the obvious choice
                    continue
                cost = got[0] + p.unfair(name[k], pts[i]) - p.unfair(name[k])
                if cost < worth[i] and (pick is None or cost < pick[0]):
                    pick = (cost, k, got[1])
            if pick:
                old.setdefault(pick[1], p.chain[pick[1]])
                put(pick[1], pick[2])
        new = p.total()
        if new < now - heat * math.log(max(1e-12, rnd.random())):
            now = new
            if new < best - 1e-6:
                best, keep = new, p.copy()
        else:
            for k in old:
                put(k, [])
            for k in sorted(old, key=lambda k: (b.slots[k].window.from_shift[0], k)):
                put(k, old[k])
            now = p.total()
        heat *= cool
    return keep, False
