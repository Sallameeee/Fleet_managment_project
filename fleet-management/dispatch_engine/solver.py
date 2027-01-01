"""Fills the day, in two stages:

  first_plan  every trip in order of time to the driver it costs least, yesterday's driver first
  rebuild     takes pieces out of a few duties and puts everything back in another
              order, on the exact cost of each duty (length of the day, waiting, the
              hand-over of a shared bus)

(OR-Tools routing once ran between the two. On real days it took 40% of the time and never found
a better plan than the one it was given, so the time now goes to the second stage.)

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

from .board import Board, Plan
from .progress import Progress

REBUILDS = 20000                       # how much work it does at effort 1, up to about 300 trips and 30 duties; a larger day gets fewer steps, each of which takes longer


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
    usual = {u.driver: u.points for u in day.usual if u.driver in hours and u.points > 0}
    if usual:                                          # what he usually has says more than his hours; the others are measured by the same rate
        rate = sum(usual.values()) / (sum(hours[d] for d in usual) or 1.0)
        hours = {d: usual.get(d, h * rate) for d, h in hours.items()}
    whole = sum(hours.values()) or 1.0
    share = {d: covered * h / whole for d, h in hours.items()}
    hist = {h.driver: h for h in day.history if h.driver in hours and not usual}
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


def solve(b: Board, tell: Optional[Progress] = None) -> Solved:
    tell = tell or Progress()
    t0 = time.monotonic()
    st = b.st
    if not b.slots or not b.n:
        return Solved(Plan(b), 0.0, True, "nothing to plan", {})
    left = lambda: st.time_limit_s - (time.monotonic() - t0)       # noqa: E731
    p = first_plan(b)
    pts = sum(b.load[i] for i in range(b.n) if p.where[i] is not None)
    p.share = fair_share(b, pts * 1.12)                    # the search usually finds this much more
    stages = {"first": len(p.where) - len(p.open())}
    tell.stage("first")
    tell.look(p, 0, now=True)
    tell.stage("improve")
    steps = work(b, REBUILDS)
    p, cut = rebuild(p, steps, lambda: left() <= 0, tell=tell)
    for i in b.order(p.open()):                            # nothing that is worth taking stays behind
        got = min(((*g, s.i) for s in b.slots for g in [p.best_place(s.i, i)] if g), key=lambda g: (g[0], g[2]), default=None)
        if got and got[0] - b.strange[got[2]][i] < b.worth[i]:      # never left open only because nobody there knows it
            p.put(got[2], got[1])
    stages["rebuild"] = len(p.where) - len(p.open())
    tell.look(p, tell.said.get("tried", 0) if cut else steps, now=True)
    return Solved(p, time.monotonic() - t0, not cut, "time limit" if cut else "work done", stages)


# ── take out and put back ───────────────────────────────────────────────────
def rebuild(p: Plan, steps: int, late, seed: int = 1, hot: float = 200.0, cold: float = 4.0, tell: Optional[Progress] = None) -> tuple:
    """(best plan, was it cut by the clock). Small pieces of up to four duties around one moment are taken out,
    then every open trip is offered again, each time in another order. A slightly worse plan is accepted at
    first and hardly ever at the end."""
    b, rnd = p.b, random.Random(seed)
    worth, S, load = b.worth, len(b.slots), b.load
    who = [[k for k in range(S) if b.may[k][i]] for i in range(b.n)]
    mid = [(b.e[i] + b.l[i]) / 2 for i in range(b.n)]
    near = [sorted(range(b.n), key=lambda j: (abs(mid[j] - mid[i]) + 3 * min(b.K[i][j], b.K[j][i]), j))[:80] for i in range(b.n)]
    linked = [sorted({k, *(o for o, _g, _s in b.slots[k].before), *(o for o, _g, _s in b.slots[k].after)}) for k in range(S)]
    name = [s.driver.id for s in b.slots]
    fits: list = [{} for _ in range(S)]                    # slot -> trip -> what adding it costs, while the slot is as it is
    known: list = [{} for _ in range(S)]                   # the same for the duties it had before: most changes are taken back, and then nothing is worked out twice
    beside = [x | y for x, y in zip(b.can_follow, b.can_precede)]      # the trips that can be in one duty with it at all
    mask = [sum(1 << i for i in c) for c in p.chain]

    def put(k: int, chain: list) -> bool:
        ok = p.put(k, chain)
        if ok:
            m = 0
            for i in chain:
                m |= 1 << i
            mask[k] = m
            for o in linked[k]:
                key = tuple(p.chain[o]) if len(linked[o]) == 1 else tuple(tuple(p.chain[q]) for q in linked[o])
                if len(known[o]) > 400:
                    known[o].clear()
                fits[o] = known[o].setdefault(key, {})
        return ok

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
        if step % 16 == 0:
            if late():
                return keep, True
            if tell:
                tell.look(keep, step)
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
                    got = fits[k][i] = None if mask[k] & ~beside[i] else fit(k, i)
                if got is None or rnd.random() < 0.01:     # now and then look past the obvious choice
                    continue
                if got[0] >= (worth[i] if pick is None else pick[0]):     # dear enough before his number of trips is looked at
                    continue
                cost = got[0] + p.unfair(name[k], load[i]) - p.unfair(name[k])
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
