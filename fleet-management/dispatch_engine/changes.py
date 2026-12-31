"""Something changed after the plan was made. Mend it, touching as few drivers as possible.

replan(day, plan, change, now_min) -> Change

`change` is one dict or a list of them:
  {"kind": "driver_absent", "driver", "from_min"?, "to_min"?}
  {"kind": "bus_broken",    "bus",    "from_min"?, "to_min"?}
  {"kind": "driver_late",   "driver", "minutes"}
  {"kind": "trips_added",   "trips": [trip, …]}
  {"kind": "trips_removed", "trips": [id, …]}
  {"kind": "trip_moved",    "trip", and any of "shift_min", "earliest_start" + "latest_start", "riders", "zones", "duration_min"}
  {"kind": "trip_given",    "trip", "driver", "keep"?, "start_min"?, "hand"?}   a person chose: the trip is locked to this driver (None = someone outside).
                            What this driver can no longer do goes to others; with "keep" he keeps all of it and is late instead
  {"kind": "trip_open",     "trip"}     a person wants it to wait: nobody gets it
  {"kind": "trip_free",     "trip"}     the person's choice for this trip is dropped: it stays where it is, and may move again

A trip that has started (its start is not after now_min) or that a person locked is never
given to somebody else, unless its driver or his bus can no longer do it. The search goes from the smallest change to larger ones:
  1. the free trips go into gaps; nobody else's times move
  2. a trip next to the gap moves inside its allowed time
  3. one other trip goes to another driver to make room
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Optional

from . import words
from .board import Board, Plan, up
from .engine import as_input, describe, stuck_locks
from .model import DayInput, InputError
from .result import DayPlan, read_duties
from .solver import fair_share, locked_chains
from .travel import Travel, trip_times

KINDS = {"driver_absent": {"driver", "from_min", "to_min"}, "bus_broken": {"bus", "from_min", "to_min"}, "driver_late": {"driver", "minutes"},
         "trips_added": {"trips"}, "trips_removed": {"trips"},
         "trip_moved": {"trip", "shift_min", "earliest_start", "latest_start", "riders", "zones", "duration_min"},
         "trip_given": {"trip", "driver", "keep", "start_min", "hand"}, "trip_open": {"trip"}, "trip_free": {"trip"}}
A_TRIP, A_DRIVER = 100000, 3000        # what covering one more trip and leaving one more driver alone are worth here


@dataclass
class Change:
    ok: bool
    status: str
    moves: list                        # [{"trip", "kind", "from", "to", "ar", "en"}], an open one also with "suggestion"
    drivers: list                      # the drivers who must be told
    summary: dict
    warnings: list = field(default_factory=list)
    day: Optional[DayInput] = None     # the input as it is now: keep it for the next change
    plan: Optional[DayPlan] = None     # the whole new plan

    def to_json(self) -> dict:
        """Only the difference."""
        return {k: getattr(self, k) for k in ("ok", "status", "moves", "drivers", "summary", "warnings")}


def replan(day: Any, plan: Any, change: Any, now_min: Optional[float] = None) -> Change:
    day = as_input(day)
    changes = change if isinstance(change, list) else [change]
    raw, tr = day.to_json(), Travel(day)
    trip = {t.id: t for t in day.trips}
    was: dict = {}                                          # trip -> (driver, window, start)
    for d, w, rows in read_duties(plan):
        for t, at in rows:
            if t in trip:
                was[t] = (d, w, at)
    length = {t: trip_times(tr, day.settings, trip[t])[1] for t in was}
    gone = {t for t, x in was.items() if now_min is not None and x[2] <= now_min}       # already started
    notes: list = []
    loose: set = set()                                      # trips whose time may move inside what is allowed
    removed: list = []
    errors = [e for c in changes for e in _bad(c, day)]
    if errors:
        raise InputError(errors)
    people = {d["id"]: d for d in raw["drivers"]}
    busses = {b["id"]: b for b in raw["buses"]}
    rows = {t["id"]: t for t in raw["trips"]}

    def after(ids: list, start: Optional[float]) -> Optional[float]:
        """A trip on the road is finished first."""
        ends = [up(was[t][2] + length[t]) for t in ids if t in gone]
        start = now_min if start is None else start
        return start if start is None else max([start, *ends])

    free_of: dict = {}                                      # locked trips that can no longer be kept: trip -> driver
    again: set = set()                                      # trips nobody has that may be given out again
    delayed: dict = {}                                      # driver who is late -> when he can start

    def unlock(drivers: set, a: Optional[float], z: Optional[float]) -> None:
        for k in raw["locks"]:
            t = k["trip"]
            if k["driver"] in drivers and t not in gone:
                start = was[t][2] if t in was else k["start_min"] if k["start_min"] is not None else trip[t].shift_min if t in trip else None
                if start is None or (z is None or start < z) and (a is None or start + length.get(t, 0.0) > a):
                    free_of[t] = k["driver"]

    for c in changes:
        kind = c["kind"]
        if kind == "driver_absent":
            mine = [t for t, x in was.items() if x[0] == c["driver"]]
            a, z = after(mine, c.get("from_min")), c.get("to_min")
            if a is not None and z is not None and z <= a:
                continue                                    # it is over already
            if z is None and (a is None or not any(t in gone for t in mine)) and (a is None or all(was[t][2] >= a for t in mine)):
                people[c["driver"]]["absent"] = True
            else:
                people[c["driver"]]["away"].append([a, z])
            unlock({c["driver"]}, a, z)
        elif kind == "bus_broken":
            mine = [t for t, x in was.items() if people[x[0]]["bus"] == c["bus"]]
            a = after(mine, c.get("from_min"))
            if a is not None and c.get("to_min") is not None and c["to_min"] <= a:
                continue
            busses[c["bus"]]["out"].append([a, c.get("to_min")])
            unlock({d for d, x in people.items() if x["bus"] == c["bus"]}, a, c.get("to_min"))
            for t in mine:
                if t in gone and now_min is not None and was[t][2] + length[t] > now_min:
                    notes.append({"code": "on_the_road", "driver": was[t][0], "trips": [t], **words.pair(
                        "تعطل الباص أثناء رحلة بدأت {t}. ركابها يحتاجون وسيلة الآن.", "The bus broke down during the trip that began at {t}. Its riders need a vehicle now.",
                        t=words.clock(was[t][2]))})
        elif kind == "driver_late":
            mine = sorted((x[2], t) for t, x in was.items() if x[0] == c["driver"])
            road = [t for s, t in mine if t in gone and s + length[t] > now_min]
            todo = [(s, t) for s, t in mine if t not in gone]
            if road:                                        # the trip he is on takes longer
                rows[road[-1]]["duration_min"] = round(length[road[-1]] + c["minutes"], 2)
            elif todo:
                delayed[c["driver"]] = todo[0][0] + c["minutes"]
                people[c["driver"]]["away"].append([now_min, delayed[c["driver"]]])
            loose |= {t for _s, t in todo}
        elif kind == "trips_added":
            for t in c["trips"]:
                if t.get("id") in rows:
                    raise InputError([{"where": "change.trips", "message": f"there is already a trip '{t.get('id')}'"}])
                raw["trips"].append(t)
        elif kind == "trips_removed":
            for t in c["trips"]:
                if t in gone:
                    notes.append({"code": "already_started", "driver": was[t][0], "trips": [t], **words.pair(
                        "الرحلة بدأت بالفعل، فلم تُحذف.", "The trip has already started, so it was not removed.")})
                    continue
                removed.append(t)
            raw["trips"] = [t for t in raw["trips"] if t["id"] not in removed]
            raw["locks"] = [k for k in raw["locks"] if k["trip"] not in removed]
        elif kind == "trip_moved":
            t = c["trip"]
            if t in gone:
                notes.append({"code": "already_started", "driver": was[t][0], "trips": [t], **words.pair(
                    "الرحلة بدأت بالفعل، فلم يتغير موعدها.", "The trip has already started, so it was not moved.")})
                continue
            if "shift_min" in c and "earliest_start" not in c:
                rows[t].update(earliest_start=None, latest_start=None)
            rows[t].update({k: v for k, v in c.items() if k not in ("kind", "trip")})
            for k in raw["locks"]:
                if k["trip"] == t:
                    k["start_min"] = None
            loose.add(t)
        elif kind == "trip_given":
            t = c["trip"]
            if t in gone:
                notes.append({"code": "already_started", "driver": was[t][0], "trips": [t], **words.pair(
                    "الرحلة بدأت بالفعل، فلم يتغير سائقها.", "The trip has already started, so its driver was not changed.")})
                continue
            free_of.pop(t, None)
            raw["locks"] = [k for k in raw["locks"] if k["trip"] != t] + [{"trip": t, "driver": c["driver"], "start_min": c.get("start_min"), "hand": c.get("hand", True)}]
            loose.add(t)
            if c.get("keep") and c["driver"]:
                _keep_all(raw, tr, was, gone, t, c["driver"], now_min)
        elif kind in ("trip_open", "trip_free"):
            t = c["trip"]
            if t in gone:
                continue
            free_of.pop(t, None)
            raw["locks"] = [k for k in raw["locks"] if k["trip"] != t] + ([{"trip": t, "driver": None, "open": True, "hand": True}] if kind == "trip_open" else [])
            if kind == "trip_free" and t not in was:
                again.add(t)

    # a lock that can no longer be kept is given up; what has started is fixed
    free_of = {t: d for t, d in free_of.items() if t not in removed}
    chosen = {k["trip"] for k in raw["locks"] if k.get("hand")}
    raw["locks"] = [k for k in raw["locks"] if k["trip"] not in gone and k["trip"] not in free_of]
    raw["locks"] += [{"trip": t, "driver": was[t][0], "start_min": was[t][2], "hand": t in chosen} for t in sorted(gone)]
    new = DayInput.from_json(raw)
    tr = Travel(new)
    pins = {t: x[2] for t, x in was.items() if t not in loose and t not in removed}
    b = Board(new, tr, pins=pins)
    if now_min is not None:
        for i in range(b.n):
            if b.trips[i].id not in was:                    # nobody can start a new trip in the past
                b.e[i] = max(b.e[i], up(now_min + b.st.notice_min))
        b.link()
    stuck = stuck_locks(b)                                  # what has started stays as it is, even when it cannot be true
    p, freed = _keep(b, was, gone, removed)
    here = {b.trips[i].id for i in freed}
    freed = b.order([*freed, *(b.at[t] for t in free_of if t in b.at and t not in here and p.where[b.at[t]] is None)])
    for t, d in free_of.items():
        if t in chosen and t in b.at and p.where[b.at[t]] is None:
            notes.append({"code": "choice_dropped", "driver": d, "trips": [t], **words.pair(
                "كنت قد اخترت {who} لهذه الرحلة ولم يعد قادرًا عليها.", "You had chosen {who} for this trip, who can no longer take it.", who=b.driver[d].name or d)})
    todo = [i for i in freed if not b.trips[i].other]
    new_ones = again | {t["id"] for c in changes if c["kind"] == "trips_added" for t in c["trips"]}
    todo += [i for i in p.open() if b.trips[i].id not in was and b.trips[i].id in new_ones]
    for i in todo:                                          # a free trip may use all of its time, but nobody can be told in the past
        lo, hi = b.window[i]
        b.allow(i, lo if now_min is None else max(lo, up(now_min + b.st.notice_min)), hi)
    b.link()
    _gaps(b, p, todo, now_min)
    left = [i for i in todo if p.where[i] is None]
    if left:
        _nudge(b, p, left, now_min)
        left = [i for i in left if p.where[i] is None]
    if left:
        _make_room(b, p, left, now_min)
    late = [i for i in b.order(left) if p.where[i] is None and was.get(b.trips[i].id, (None,))[0] in delayed]
    if late:                                                # nobody else can: he does it late, while the riders still reach their shift
        kept = Change(True, "", [], [], {}, [], new, describe(b, p, stuck, quick=None))
        for i in late:
            t = b.trips[i].id
            d = was[t][0]
            r = replan(kept.day, kept.plan, {"kind": "trip_given", "trip": t, "driver": d, "keep": True, "start_min": delayed[d], "hand": False}, now_min)
            if r.ok and _in_time(b, r.plan, d):
                kept = r
        if kept.day is not new:
            b = Board(kept.day, Travel(kept.day), pins={t: at for _d, _w, ids in read_duties(kept.plan) for t, at in ids})
            new, p = kept.day, _keep(b, {t: (d, w, at) for d, w, ids in read_duties(kept.plan) for t, at in ids}, set(), [])[0]
            stuck = stuck_locks(b)
    out = describe(b, p, stuck, quick=True, known=_hired(plan))
    return _difference(day, new, was, out, removed, notes, now_min)


def look(day: Any, plan: Any) -> DayPlan:
    """A day as people made it, read as a plan: numbers, reasons and what breaks a rule. Nobody's trip moves."""
    raw = as_input(day).to_json()
    was = {t: (d, w, at) for d, w, ids in read_duties(plan) for t, at in ids if any(x["id"] == t for x in raw["trips"])}
    for _turn in range(4):
        new = DayInput.from_json(raw)
        b = Board(new, Travel(new), pins={t: x[2] for t, x in was.items()})
        stuck = stuck_locks(b)
        p, freed = _keep(b, was, set(), [])
        lost = {was[b.trips[i].id][0] for i in freed}
        have = {k["trip"] for k in raw["locks"]}
        more = [{"trip": t, "driver": d, "start_min": at} for t, (d, _w, at) in was.items() if d in lost and t not in have]
        if not more:                                        # what cannot be true is kept as it is, and the check says so
            break
        raw["locks"] += more
    return describe(b, p, stuck, quick=True, known=_hired(plan))


def _hired(plan: Any) -> tuple:
    """The outside vehicles a plan counts on, when it says."""
    ext = plan.get("external") if isinstance(plan, dict) else getattr(plan, "external", None)
    many = (ext or {}).get("vehicles") or []
    return tuple([t["trip"] for t in (v["trips"] if isinstance(v, dict) else v.trips)] for v in many)


def _in_time(b: Board, plan: DayPlan, driver: str) -> bool:
    """Nobody comes to work after the shift began, and nobody waits after it more than that much longer than usual."""
    return all(at <= b.window[b.at[t]][1] + b.st.arrive_before_min + 0.5 for d, _w, ids in read_duties(plan) if d == driver for t, at in ids)


def _bad(c: Any, day: DayInput) -> list:
    if not isinstance(c, dict) or c.get("kind") not in KINDS:
        return [{"where": "change.kind", "message": f"must be one of {', '.join(KINDS)}"}]
    out = [{"where": "change", "message": f"unknown field '{k}' for {c['kind']}"} for k in c if k != "kind" and k not in KINDS[c["kind"]]]
    ids = {"driver": {d.id for d in day.drivers}, "bus": {b.id for b in day.buses}, "trip": {t.id for t in day.trips}}
    for k, known in ids.items():
        if k in KINDS[c["kind"]] and c.get(k) not in known and not (c["kind"] == "trip_given" and k == "driver" and "driver" in c and c["driver"] is None):
            out.append({"where": f"change.{k}", "message": f"there is no {k} '{c.get(k)}'"})
    if c["kind"] == "driver_late" and not (isinstance(c.get("minutes"), (int, float)) and 0 < c["minutes"] < 1440):
        out.append({"where": "change.minutes", "message": "must be a number of minutes above 0"})
    if c["kind"] in ("trips_added", "trips_removed"):
        if not isinstance(c.get("trips"), list) or not c["trips"]:
            out.append({"where": "change.trips", "message": "must be a list with at least one trip"})
        elif c["kind"] == "trips_removed":
            out += [{"where": "change.trips", "message": f"there is no trip '{t}'"} for t in c["trips"] if t not in ids["trip"]]
        elif not all(isinstance(t, dict) for t in c["trips"]):
            out.append({"where": "change.trips", "message": "each trip must be an object"})
    return out


def _keep_all(raw: dict, tr: Travel, was: dict, gone: set, trip: str, driver: str, now: Optional[float]) -> None:
    """This driver takes the trip and keeps every other one: where the times do not fit, trips start later than they should,
    each as soon as he can really be there. All of it is locked, so that the plan is what will happen on the road."""
    b = Board(DayInput.from_json(raw), tr, pins={t: x[2] for t, x in was.items() if t != trip})
    i = b.at.get(trip)
    s = next((s for s in b.slots if i is not None and b.may[s.i][i]), None)
    if s is None:
        return
    mine = sorted((x[2], t) for t, x in was.items() if x[0] == driver and x[1] == s.w and t != trip and t in b.at)
    best = None
    for n in range(sum(t in gone for _at, t in mine), len(mine) + 1):
        ids = [b.at[t] for _at, t in mine]
        chain, starts, last = ids[:n] + [i] + ids[n:], [], None
        for q in chain:
            t = max(b.e[q], b.sd[s.i][q] if last is None else starts[-1] + b.T[last][q], -10 ** 6 if q != i or now is None else up(now) + 1)
            starts.append(int(up(t)))
            last = q
        late = [max(0, t - b.window[q][1]) for q, t in zip(chain, starts)]
        if best is None or (max(late), sum(late), starts[-1]) < best[0]:
            best = ((max(late), sum(late), starts[-1]), chain, starts)
    locks = {k["trip"]: k for k in raw["locks"]}
    for q, t in zip(best[1], best[2]):
        k = locks.setdefault(b.trips[q].id, {"trip": b.trips[q].id, "driver": driver, "hand": False})
        k["start_min"] = t
    raw["locks"] = list(locks.values())


def _keep(b: Board, was: dict, gone: set, removed: list) -> tuple:
    """Everyone keeps what he had, except what he can no longer do. (plan, freed trips)."""
    p, freed = Plan(b, share=fair_share(b, sum(b.points[b.at[t]] for t in was if t in b.at))), []
    mine: dict = {}
    for t, (d, w, _s) in was.items():
        if t in b.at and t not in removed:
            i = b.at[t]
            if i not in b.lock:
                mine.setdefault((d, w), []).append(i)
    for i in b.lock:                                        # a lock says where the trip goes, whoever had it before
        for s in b.slots:
            if b.may[s.i][i]:
                mine.setdefault((s.driver.id, s.w), []).append(i)
    slot = {(s.driver.id, s.w): s for s in b.slots}
    for k, ids in sorted(locked_chains(b).items(), key=lambda x: (b.slots[x[0]].window.from_shift[0], x[0])):
        p.put(k, ids)                                       # what is fixed comes first, the rest goes around it
    for key in sorted(mine, key=lambda k: (slot[k].window.from_shift[0], slot[k].i) if k in slot else (0, 0)):
        ids = b.order(mine[key])
        s = slot.get(key)
        if s is None:
            freed += ids
            continue
        keep = [i for i in ids if b.may[s.i][i]]
        freed += [i for i in ids if i not in keep]
        if not p.put(s.i, keep):
            free = [i for i in keep if i not in b.lock]
            for n in range(1, len(free)):                   # let go of as few trips as possible
                best = None
                for out in combinations(free, n):
                    got = p.attempt(s.i, [i for i in keep if i not in out])
                    if got and (best is None or got[0] < best[0]):
                        best = (got[0], out)
                if best:
                    p.put(s.i, [i for i in keep if i not in best[1]])
                    freed += best[1]
                    break
            else:
                freed += free
    return p, b.order(freed)


def _soon(b: Board, k: int, chain: list, run, new: set, now: Optional[float]) -> bool:
    """Would someone at home have to leave before he can be told?"""
    if now is None:
        return False
    s, i = b.slots[k], chain[0]
    if any(t in new and at < now + b.st.notice_min for t, at in zip(chain, run.starts)):
        return True
    if i not in new or s.running or not s.home:
        return False
    return run.starts[0] < now + b.st.notice_min + b.tr.minutes(s.home, b.o[i], now)


def _gaps(b: Board, p: Plan, todo: list, now: Optional[float]) -> None:
    """The free trips go into the gaps of as few drivers as possible, all chosen together."""
    from ortools.linear_solver import pywraplp
    if not todo:
        return
    sets = []
    for s in b.slots:
        found = {(): (p.cost[s.i], p.chain[s.i])}
        for i in b.order(todo):
            if not b.may[s.i][i]:
                continue
            for key in list(found):
                if len(key) >= 6 or len(found) > 300:
                    continue
                c = found[key][1]
                for x in b.places_for(c, i):
                    chain = c[:x] + [i] + c[x:]
                    got = p.attempt(s.i, chain)
                    if got and not _soon(b, s.i, chain, got[1], {*key, i}, now):
                        found[(*key, i)] = (got[0], chain)
                        break
        extra = lambda key: p.unfair(s.driver.id, sum(b.points[i] for i in key)) - p.unfair(s.driver.id)      # noqa: E731, B023
        sets += [(s, key, c[0] - p.cost[s.i] + extra(key), c[1]) for key, c in found.items() if key]
    if not sets:
        return
    # of all drivers who could take the same trips, only as many can matter as there are trips
    by_key: dict = {}
    for row in sorted(sets, key=lambda r: (r[2], r[0].i)):
        same = by_key.setdefault(frozenset(row[1]), [])
        if len(same) < len(todo):
            same.append(row)
    sets = [row for rows in by_key.values() for row in rows]
    m = pywraplp.Solver.CreateSolver("SCIP")
    m.SetTimeLimit(10000)
    x = [m.BoolVar("") for _ in sets]
    one: dict = {}
    for v, (s, key, _c, _n) in zip(x, sets):
        for name in (("d", s.driver.id), *(("t", i) for i in key), *((("b", s.bus),) if s.bus in b.shared else ())):
            one.setdefault(name, []).append(v)
    for vs in one.values():
        m.Add(sum(vs) <= 1)
    m.Maximize(sum(v * (A_TRIP * len(key) - A_DRIVER - c) for v, (_s, key, c, _n) in zip(x, sets)))
    if m.Solve() in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        for v, (s, _key, _c, chain) in zip(x, sets):
            if v.solution_value() > 0.5:
                p.put(s.i, chain)


def _nudge(b: Board, p: Plan, left: list, now: Optional[float]) -> None:
    """A trip beside the gap starts earlier or later, inside its allowed time."""
    for i in left:
        best = None
        for s in b.slots:
            if not b.may[s.i][i]:
                continue
            c = p.chain[s.i]
            at = sum(1 for x in c if b.e[x] + b.l[x] < b.e[i] + b.l[i])
            for x in (at, at - 1, at + 1):
                if not 0 <= x <= len(c):
                    continue
                chain = c[:x] + [i] + c[x:]
                for ids in (chain[x + 1:x + 2], chain[max(0, x - 1):x], chain[max(0, x - 1):x + 2]):
                    ids = [q for q in ids if q != i and q not in b.lock]
                    if not ids:
                        continue
                    old = {q: (b.e[q], b.l[q], b.T[q], b.D[q]) for q in ids}
                    for q in ids:
                        lo, hi = b.window[q]
                        b.allow(q, lo if now is None else min(hi, max(lo, up(now + b.st.notice_min))), hi)
                    got = p.attempt(s.i, chain)
                    for q, w in old.items():
                        b.e[q], b.l[q], b.T[q], b.D[q] = w
                    if got and not _soon(b, s.i, chain, got[1], {i}, now):
                        moved = [q for q, t in zip(chain, got[1].starts) if q in old and t != old[q][0]]
                        key = (len(moved), got[0] - p.cost[s.i], s.i)
                        if best is None or key < best[0]:
                            best = (key, s.i, chain, dict(zip(chain, got[1].starts)))
        if best:
            _key, k, chain, starts = best
            for q in chain:
                b.allow(q, starts[q], starts[q])
            p.put(k, chain)
            b.link()


def _make_room(b: Board, p: Plan, left: list, now: Optional[float]) -> None:
    """One other trip goes to another driver."""
    for i in left:
        best = None
        for s in b.slots:
            if not b.may[s.i][i]:
                continue
            for j in p.chain[s.i]:
                if j in b.lock:
                    continue
                c = [q for q in p.chain[s.i] if q != j]
                for x in b.places_for(c, i):
                    chain = c[:x] + [i] + c[x:]
                    got = p.attempt(s.i, chain)
                    if not got or _soon(b, s.i, chain, got[1], {i}, now):
                        continue
                    for o in b.slots:
                        if o.driver.id == s.driver.id or not b.may[o.i][j]:
                            continue
                        to = p.best_place(o.i, j)
                        if to and not _soon(b, o.i, to[1], p.attempt(o.i, to[1])[1], {j}, now):
                            key = (got[0] - p.cost[s.i] + to[0], s.i, o.i, j)
                            if best is None or key < best[0]:
                                best = (key, s.i, chain, o.i, to[1])
        if best:
            _key, k, chain, m, other = best
            old = list(p.chain[k])
            if p.put(k, chain) and not p.put(m, other):
                p.put(k, old)


def _difference(day: DayInput, new: DayInput, was: dict, out: DayPlan, removed: list, notes: list, now: Optional[float]) -> Change:
    is_: dict = {x.trip: (d.driver, x.start_min, x) for d in out.duties for x in d.trips}
    why = {u.trip: u for u in out.uncovered}
    name = {d.id: d.name or d.id for d in new.drivers}
    before = {t.id for t in day.trips}
    spot = lambda v: None if v is None else {"driver": v[0], "start_min": v[1]}          # noqa: E731
    moves = []
    for t in [*(t.id for t in new.trips), *removed]:
        a = (was[t][0], was[t][2]) if t in was else None
        z = is_.get(t)
        if t in removed:
            if a:
                moves.append({"trip": t, "kind": "removed", "from": spot(a), "to": None, **words.pair("حُذفت الرحلة.", "The trip was removed.")})
        elif z and (a is None or z[0] != a[0]):
            moves.append({"trip": t, "kind": "driver" if a else "added", "from": spot(a), "to": spot(z), **z[2].why})
        elif z and z[1] != a[1]:
            d = z[1] - a[1]
            moves.append({"trip": t, "kind": "time", "from": spot(a), "to": spot(z), **words.pair(
                "يتحرك {who} " + ("بعد" if d > 0 else "قبل") + " موعده بمقدار {m}.", "{who} starts {m} " + ("later" if d > 0 else "earlier") + ".",
                who=name[z[0]], m=words.minutes(abs(d)))})
        elif t in out.outside and a:
            moves.append({"trip": t, "kind": "outside", "from": spot(a), "to": None, **words.pair("أعطيت لشخص من الخارج.", "Given to someone outside.")})
        elif t in out.reserved and t not in before:
            moves.append({"trip": t, "kind": "reserved", "from": None, "to": None, **words.pair("في منطقة محجوزة لشخص آخر.", "It is in a zone reserved to someone else.")})
        elif z is None and (a is not None or t not in before) and t in why:
            moves.append({"trip": t, "kind": "open", "from": spot(a), "to": None, **why[t].why, "suggestion": why[t].suggestion})
    moves.sort(key=lambda m: ((m["to"] or m["from"] or {"start_min": 0})["start_min"], m["trip"]))
    told = sorted({x["driver"] for m in moves for x in (m["from"], m["to"]) if x})
    here = {m["trip"] for m in moves}
    notes += [{"code": n["code"], "driver": n["driver"], "trips": n["trips"], **words.pair(n["ar"] + ": {who}.", n["en"] + ": {who}.", who=name[n["driver"]])}
              for n in out.check["notes"] if n["locked"] and here & set(n["trips"]) and now is None]
    count = lambda k: sum(m["kind"] == k for m in moves)                                  # noqa: E731
    return Change(out.ok, out.status, moves, told,
                  {"given_to_others": count("driver"), "added": count("added"), "time_changed": count("time"), "left_open": count("open"), "removed": count("removed"),
                   "drivers_changed": len(told), "covered_before": len(was), "covered_now": len(is_),
                   "external_buses": out.external.get("buses", 0), "external_cars": out.external.get("cars", 0)}, notes, new, out)
