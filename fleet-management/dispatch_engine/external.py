"""How many outside vehicles the open trips need, and which trips each one drives.

A vehicle from outside has no home and no hours here, but one person drives it: the
drive times, the turnaround and the longest allowed day are the same as for the
company's own drivers. Trips of one or two riders may go in a car, the rest need a bus."""

from __future__ import annotations

import time
from dataclasses import replace

from .board import Board
from .model import DayInput, Driver, Window
from .result import ExternalVehicle

BUS, CAR = 100000, 70000               # one vehicle less is worth more than any number of empty kilometres
ALL_DAY = Window((-10 ** 5, -10 ** 5), (10 ** 5, 10 ** 5), end_exact=True)


def external(day: DayInput, travel, ids: list, seconds: float = 200.0, steps: int = 250, known: tuple = ()) -> dict:
    """steps: how much searching, so that the same trips give the same vehicles. seconds: only a safety net, ten times what it takes.
    known: the vehicles of the plan before a change, as lists of trips. The count goes on from them, so that it is quick
    and moves only by what the change really costs."""
    b = _board(day, travel, ids)
    if b is None:
        return {"buses": 0, "cars": 0, "at_least": 0, "vehicles": [], "cut": False}
    slot = b.slots[0]
    fits = lambda c: b.run(slot, c) is not None                      # noqa: E731
    chains = _greedy(b, fits)
    if known:
        warm = _greedy(b, fits, [q for c in known for q in _split([b.at[t] for t in c if t in b.at], fits)])
        chains = min(warm, chains, key=lambda c: _count(b, c))
    t0 = time.monotonic()
    try:
        better = _route(b, chains, seconds, steps)
    except Exception:                                      # the first count stands: it is a valid one, only less tight
        better = None
    cut = time.monotonic() - t0 >= seconds * 0.98
    if better:
        better = [q for c in better for q in _split(c, fits)]
        if _count(b, better) < _count(b, chains):
            chains = better
    out = []
    for c in sorted(chains, key=lambda c: (b.e[c[0]], c[0])):
        r = b.run(slot, c)
        out.append(ExternalVehicle("car" if all(b.small[i] for i in c) else "bus",
                                   [{"trip": b.trips[i].id, "start_min": t, "end_min": t + b.busy[i]} for i, t in zip(c, r.starts)],
                                   r.starts[0], r.end, round(sum(b.K[x][y] for x, y in zip(c, c[1:])), 1)))
    return {"buses": sum(v.kind == "bus" for v in out), "cars": sum(v.kind == "car" for v in out), "at_least": b.n - _pairs(b), "vehicles": out,
            "cut": cut}


def quick_count(day: DayInput, travel, ids: list) -> int:
    """About how many vehicles these trips need: a count in one pass, never less than the careful one starts from."""
    b = _board(day, travel, ids)
    return len(_greedy(b, lambda c: b.run(b.slots[0], c) is not None)) if b else 0


def _board(day: DayInput, travel, ids: list):
    """These trips, and one person who may drive any of them."""
    ids = set(ids)
    trips = tuple(t for t in day.trips if t.id in ids)
    return Board(replace(day, trips=trips, locks=(), yesterday=(), history=(), buses=(), drivers=(Driver("*", car_only=False, windows=(ALL_DAY,)),)), travel, anyone=True) if trips else None


def refit(day: DayInput, travel, vehicles: list, ids: list) -> list:
    """The day has changed a little after its vehicles were counted: each of them keeps what it still has and can still drive, and
    the trips of `ids` that are in none go where they fit with the fewest empty kilometres, or into a new one.
    vehicles: lists of trip ids. Gives [{"kind", "trips": [(trip, start, minutes)]}] in the same order (one may be empty now), the new ones after them."""
    b = _board(day, travel, ids)
    if b is None:
        return [{"kind": "bus", "trips": []} for _ in vehicles]
    slot = b.slots[0]
    fits = lambda c: b.run(slot, c) is not None                      # noqa: E731
    km = lambda c: sum(b.K[x][y] for x, y in zip(c, c[1:]))          # noqa: E731
    out, loose, seen = [], [], set()
    for v in vehicles:
        mine = b.order([b.at[t] for t in dict.fromkeys(v) if t in b.at and t not in seen])
        seen |= {b.trips[i].id for i in mine}
        parts = _split(mine, fits)
        best = max(range(len(parts)), key=lambda n: (len(parts[n]), -n), default=None)
        out.append(parts[best] if parts else [])
        loose += [i for n, p in enumerate(parts) if n != best for i in p]
    for i in b.order([*loose, *(i for i in range(b.n) if b.trips[i].id not in seen)]):
        ways = [(km(c[:a] + [i] + c[a:]) - km(c), n, a) for n, c in enumerate(out) if c for a in b.places_for(c, i) if fits(c[:a] + [i] + c[a:])]
        if ways:
            _km, n, a = min(ways)
            out[n].insert(a, i)
        elif [] in out:
            out[out.index([])] = [i]
        else:
            out.append([i])
    return [{"kind": "car" if c and all(b.small[i] for i in c) else "bus", "trips": [(b.trips[i].id, int(t), int(b.busy[i])) for i, t in zip(c, b.run(slot, c).starts)] if c else []} for c in out]


def _count(b: Board, chains: list) -> tuple:
    return sum(BUS if not all(b.small[i] for i in c) else CAR for c in chains), sum(b.K[x][y] for c in chains for x, y in zip(c, c[1:]))


def _greedy(b: Board, fits, chains: list = ()) -> list:
    chains = [list(c) for c in chains]
    have = {i for c in chains for i in c}
    for i in b.order([i for i in range(b.n) if i not in have]):
        best = None
        for n, c in enumerate(chains):
            if b.can_follow[c[-1]] >> i & 1 and fits(c + [i]):
                key = (b.e[i] - b.e[c[-1]] - b.T[c[-1]][i] + 2 * b.K[c[-1]][i], n)
                if best is None or key < best:
                    best = key
        if best:
            chains[best[1]].append(i)
        else:
            chains.append([i])
    return chains


def _split(c: list, fits) -> list:
    out: list = []
    for i in c:
        if out and fits(out[-1] + [i]):
            out[-1].append(i)
        else:
            out.append([i])
    return out


def _pairs(b: Board) -> int:
    """The largest number of trips that could follow directly after another one. No plan can use fewer vehicles
    than trips minus this."""
    to: dict = {}

    def find(i: int, seen: set) -> bool:
        m = b.can_follow[i]
        while m:
            j = (m & -m).bit_length() - 1
            m &= m - 1
            if j not in seen:
                seen.add(j)
                if j not in to or find(to[j], seen):
                    to[j] = i
                    return True
        return False
    return sum(find(i, set()) for i in range(b.n))


def _route(b: Board, start: list, seconds: float, steps: int):
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    n, cars = b.n, min(len(start), sum(b.small))
    V = len(start) + cars
    mgr = pywrapcp.RoutingIndexManager(n + 1, V, n)
    R = pywrapcp.RoutingModel(mgr)
    w, base = b.st.weights, -min(0, *b.e) + 60 if n > 1 else 1500
    cost = [[round(w.empty_km * b.K[i][j]) if b.can_follow[i] >> j & 1 else 10 ** 6 for j in range(n)] + [0] for i in range(n)] + [[0] * (n + 1)]
    move = [b.T[i] + [b.busy[i]] for i in range(n)] + [[0] * (n + 1)]
    R.SetArcCostEvaluatorOfAllVehicles(R.RegisterTransitMatrix(cost))
    R.AddDimension(R.RegisterTransitMatrix(move), 10 ** 5, 10 ** 5, False, "time")
    t = R.GetDimensionOrDie("time")
    for v in range(V):
        R.SetFixedCostOfVehicle(BUS if v < len(start) else CAR, v)
        if b.st.hard_length_min is not None:
            t.SetSpanUpperBoundForVehicle(int(b.st.hard_length_min), v)
    for i in range(n):
        x = mgr.NodeToIndex(i)
        t.CumulVar(x).SetRange(b.e[i] + base, b.l[i] + base)
        if not b.small[i]:
            R.VehicleVar(x).SetValues(list(range(len(start))))
    q = pywrapcp.DefaultRoutingSearchParameters()
    q.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    q.time_limit.FromMilliseconds(int(seconds * 1000))
    q.solution_limit = steps
    q.lns_time_limit.FromSeconds(30)
    R.CloseModelWithParameters(q)
    first = R.ReadAssignmentFromRoutes([[mgr.NodeToIndex(i) for i in c] for c in start] + [[]] * cars, True)
    sol = R.SolveFromAssignmentWithParameters(first, q) if first else R.SolveWithParameters(q)
    if sol is None:
        return None
    out = []
    for v in range(V):
        c, x = [], sol.Value(R.NextVar(R.Start(v)))
        while not R.IsEnd(x):
            c.append(mgr.IndexToNode(x))
            x = sol.Value(R.NextVar(x))
        if c:
            out.append(c)
    return out
