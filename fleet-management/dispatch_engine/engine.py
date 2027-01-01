"""The front door: plan_day, replan and candidates. (replan lives in changes.py.)"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional

from . import words
from .board import Board, Plan
from .checker import check
from .external import external
from .fit import explain, nobody, suggest
from .model import DayInput, InputError
from .progress import Progress
from .result import DayPlan, Duty, PlannedTrip, Uncovered, read_duties
from .solver import locked_chains, shares, solve


def as_input(day: Any) -> DayInput:
    return day if isinstance(day, DayInput) else DayInput.from_json(day)


def plan_day(day: Any, send: Optional[Callable] = None) -> DayPlan:
    """The whole day. `day` is a DayInput or its JSON. Bad input raises InputError; a day that cannot be fully
    covered does not raise, it comes back with its open trips, their reasons and the outside buses they need.
    send: told every two seconds what is happening and what the best plan so far is (progress.py)."""
    day, tell = as_input(day), Progress(send)
    tell.stage("read", trips=sum(not t.other for t in day.trips), drivers=sum(not d.absent for d in day.drivers))
    b = Board(day)
    stuck = stuck_locks(b)
    s = solve(b, tell)
    out = describe(b, s.plan, stuck, tell=tell)
    cut = out.external.pop("cut", False)
    out.solver = {"seconds": round(s.seconds, 1), "reproducible": s.reproducible and not cut, "stopped_by": s.stopped_by, "covered_after": s.stages,
                  "cost": round(s.plan.total())}
    return out


def check_plan(day: Any, plan: Any) -> dict:
    """The independent check, for any plan: the engine's own, or one changed by hand."""
    raw = day.to_json() if isinstance(day, DayInput) else DayInput.from_json(day).to_json()
    return check(raw, plan.to_json() if isinstance(plan, DayPlan) else plan)


def stuck_locks(b: Board) -> list:
    """Locks that cannot be kept together. The driver keeps exactly what the person gave him and gets nothing else,
    and whoever shares his bus works around it. [(driver, window, trips)]"""
    out: list = []
    seen: set = set()
    while True:                                              # working around one can make another impossible
        tried, new = Plan(b), []
        chains = locked_chains(b)
        for k in sorted(chains, key=lambda k: (b.slots[k].window.from_shift[0], k)):
            if not tried.put(k, chains[k]):
                new.append((b.slots[k].driver.id, b.slots[k].w, chains[k]))
        held = {i for c in chains.values() for i in c} | seen
        alone: dict = {}
        for i, k in b.lock.items():                          # the driver is absent, has no bus, or a car for five people
            if i not in held:
                alone.setdefault(k.driver, []).append(i)
        new += [(d, 0, b.order(ids)) for d, ids in alone.items()]
        if not new:
            return out
        out += new
        for d, w, ids in new:
            seen |= set(ids)
            for s in b.slots:
                for i in range(b.n):
                    if i in ids or s.driver.id == d and not (i in b.lock and tried.where[i] == s.i):
                        b.may[s.i][i] = False
            _hold_bus(b, d, sorted({i for e, v, js in out if (e, v) == (d, w) for i in js} | {
                i for s in b.slots if (s.driver.id, s.w) == (d, w) for i in tried.chain[s.i]}))


def _hold_bus(b: Board, d: str, ids: list) -> None:
    """The bus is with this driver from the first of these trips to the last; whoever shares it cannot drive then."""
    bus, starts = b.driver[d].bus, _starts(b, ids)
    first, last = min(zip(starts, ids)), max((t + b.busy[i], i) for t, i in zip(starts, ids))
    for s in b.slots:
        if bus and s.bus == bus and s.driver.id != d:
            to = max((b.tr.worst(b.d[last[1]], p, last[0], last[0] + 720) for p in b.starts), default=0.0)
            back = max((b.tr.worst(p, b.o[first[1]], first[0] - 720, first[0]) for p in set(b.d)), default=0.0)
            b.close(s, first[0] - back - b.st.handover_min, last[0] + b.st.handover_min + to, "bus_shared")


def _starts(b: Board, ids: list) -> list:
    return [b.e[i] if b.lock[i].start_min is None else int(b.lock[i].start_min) for i in ids]


def describe(b: Board, p: Plan, stuck: Optional[list] = None, quick: Optional[bool] = False, known: tuple = (), tell: Optional[Progress] = None) -> DayPlan:
    """A finished plan in words and numbers, checked by the independent checker.
    quick: count the outside vehicles with a short search, so that an answer during the day comes in seconds. None: do not count them.
    known: the outside vehicles of the plan before this one."""
    st, day = b.st, b.day
    duties, warnings = [], []
    for s in b.slots:
        if p.chain[s.i]:
            duties.append(duty_of(b, p, s, warnings))
    forced: set = set()
    for who, w, ids in stuck or []:
        d, rows = b.driver[who], []
        for i, start in sorted(zip(ids, _starts(b, ids)), key=lambda x: (x[1], x[0])):
            rows.append(PlannedTrip(b.trips[i].id, start, start + b.busy[i], locked=True, hand=b.lock[i].hand, why=_kept(b, i)))
            forced.add(i)
        old = next((x for x in duties if x.driver == d.id and x.window == w), None)
        if old:
            old.trips = sorted([*old.trips, *rows], key=lambda t: t.start_min)
            old.start_min, old.end_min = min(old.start_min, rows[0].start_min), max(old.end_min, rows[-1].end_min)
        else:
            old = Duty(d.id, w, d.bus, rows, rows[0].start_min, rows[-1].end_min)
            duties.append(old)
        run = d.windows[w].running if w < len(d.windows) else None
        old.length_min = int(round(old.end_min - (run.free_from if run else old.start_min) + (run.worked_min if run else 0)))
        warnings.append({"code": "locks_conflict", "driver": d.id, "trips": [r.trip for r in rows],
                         **words.pair("الرحلات المثبتة للسائق {who} لا يمكن تنفيذها معًا كما هي. تحتاج قرارًا.",
                                      "The trips locked to {who} cannot be done as they are. They need a decision.", who=d.name or d.id)})
    open_ = [i for i in b.order(p.open()) if i not in forced]
    lost = [i for i in open_ if b.trips[i].other]            # its driver is gone, and it is another plan's to give away
    if lost:
        warnings.append({"code": "other_open", "driver": None, "trips": [b.trips[i].id for i in lost], **words.pair(
            "رحلات خارج هذا التوزيع فقدت سائقها: {n}. وزّعها من خطة اليوم.", "Trips outside this plan lost their driver: {n}. Give them out from the day's plan.", n=len(lost))})
    uncovered, taken = [], p.copy()
    for i in open_:
        if i in lost:
            continue
        if i in b.waiting:
            uncovered.append(Uncovered(b.trips[i].id, words.pair("تركها مسؤول التشغيل بلا سائق.", "Left without a driver by a person."), {}, None, True))
            continue
        why, reasons, _k = nobody(p, i)
        uncovered.append(Uncovered(b.trips[i].id, why, reasons, suggest(p, i, taken)))
    if tell:
        tell.stage("outside")
    ext = {} if quick is None else external(replace(day, locks=()), b.tr, [*(u.trip for u in uncovered), *b.outside], *((60.0, 12 if known else 60) if quick else (200.0, 250)), known)
    idle = []
    for d in day.drivers:
        if not any(x.driver == d.id for x in duties):
            code = b.no_duty.get(d.id) or ("only_given" if d.only_given else None)
            say = words.cannot(code) if code else {"code": "not_needed", "ar": "لا يحتاجه توزيع هذا اليوم", "en": "is not needed this day"}
            idle.append({"driver": d.id, **say})
    warnings += _shared(b, p)
    out = DayPlan(True, "ok", {}, duties, uncovered, ext, b.reserved, b.outside, idle, warnings, _handoff(b, p),
                  {t.id: {"duration_min": round(b.dur[i], 1), "earliest_start": b.window[i][0], "latest_start": b.window[i][1], "from": b.o[i], "to": b.d[i]}
                   for i, t in enumerate(b.trips)})
    got = [x for d in duties for x in d.trips if not b.trips[b.at[x.trip]].other]
    out.summary = {"trips": sum(not t.other for t in b.trips), "covered": len(got), "uncovered": len(uncovered), "reserved": len(b.reserved), "outside": len(b.outside),
                   "drivers_used": len({d.driver for d in duties}), "drivers": len(day.drivers), "suggested_with_delay": sum(bool(u.suggestion) for u in uncovered),
                   "external_buses": ext.get("buses", 0), "external_cars": ext.get("cars", 0),
                   "empty_km": round(sum(d.empty_km for d in duties)), "trip_km": round(sum(b.trip_km[b.at[x.trip]] for x in got)),
                   "waiting_min": sum(d.waiting_min for d in duties), "longest_day_min": max((d.length_min for d in duties), default=0),
                   "days_over_soft": sum(d.length_min > st.soft_length_min for d in duties),
                   "kept_from_yesterday": sum(x.yesterday for x in got), "known_from_yesterday": sum(bool(w) for w in b.was)}
    if tell:
        tell.stage("check", vehicles=len(ext.get("vehicles") or []))
    out.check = check_plan(day, out)
    if not out.check["ok"]:
        out.ok = False
        out.status = "locks_break_rules" if all(x["locked"] and (stuck or x["code"] in ("needs_bus", "too_many")) for x in out.check["problems"]) else "failed_check"
    return out


def duty_of(b: Board, p: Plan, s, warnings: list) -> Duty:
    c, r, st = p.chain[s.i], p.runs[s.i], b.st
    who, rows, km, breaks = s.driver.name or s.driver.id, [], 0.0, []
    mark, longest = r.first, 0.0                           # the current stretch without a break began here
    for n, (i, t) in enumerate(zip(c, r.starts)):
        if n:
            q = c[n - 1]
            left, go, gap = r.starts[n - 1] + b.busy[q], b.D[q][i], b.K[q][i]
            ready = r.starts[n - 1] + b.T[q][i]
            spare = b.window[i][1] - ready
        else:
            left, go = r.first, max(0, b.sd[s.i][i] - r.first) if s.running else 0
            gap, ready, spare = b.sk[s.i][i] if s.running else 0.0, max(r.first, b.sd[s.i][i]) if s.running else t, None
        wait = max(0, t - ready)
        if wait >= st.break_min:
            longest = max(longest, ready - mark)
            breaks.append([int(round(ready)), t])
            mark = t
        km += gap
        rows.append(PlannedTrip(b.trips[i].id, t, t + b.busy[i], int(round(go)), round(gap, 1), int(round(wait)), None if spare is None else int(spare),
                                i in b.lock, i in b.lock and b.lock[i].hand, s.driver.id in b.was[i], reason(b, p, s, n, left, go, wait)))
    longest = max(longest, r.end - mark)
    leave = back = near = far = None
    if s.home:
        if not s.running:
            leave = int(r.starts[0] - b.tr.minutes(s.home, b.o[c[0]], r.starts[0] - 30))
            near = round(b.sk[s.i][c[0]], 1)
        if not s.window.goes_on:
            back = int(round(r.end + b.tr.minutes(b.d[c[-1]], s.home, r.end)))
            far = round(b.ek[s.i][c[-1]], 1)
    if r.length > st.soft_length_min:
        warnings.append({"code": "long_day", "driver": s.driver.id, "trips": [], **words.pair(
            "يوم {who} طوله {h}، أطول من المفضل ({soft}).", "{who} has a day of {h}, longer than the preferred {soft}.",
            who=who, h=words.hours(r.length), soft=words.hours(st.soft_length_min))})
    if longest > st.long_stretch_min:
        warnings.append({"code": "long_stretch", "driver": s.driver.id, "trips": [], **words.pair(
            "{who} يعمل {h} متواصلة بلا راحة {m}.", "{who} works {h} without a break of {m}.",
            who=who, h=words.hours(longest), m=words.minutes(st.break_min))})
    return Duty(s.driver.id, s.w, s.bus, rows, int(r.first), r.end, int(round(r.length)), leave, back, near, far, round(km, 1), r.wait,
                sum(b.points[i] for i in c), int(round(longest)), breaks)


def _kept(b: Board, i: int) -> dict:
    return words.pair("اختاره لها مسؤول التشغيل.", "A person chose this driver for it.") if b.lock[i].hand else \
        words.pair("كانت معه قبل هذه الخطة.", "It was this driver's before this plan.")


def reason(b: Board, p: Plan, s, n: int, left: float, go: float, wait: float) -> dict:
    """Why this trip goes to this driver here, and whether he knows the area."""
    out, i = _reason(b, p, s, n, left, go, wait), p.chain[s.i][n]
    best = max((b.been[s.driver.id, z] for z in b.trips[i].zones if (s.driver.id, z) in b.been), key=lambda a: (a.set == "own", a.trips), default=None)
    if best is None or best.set == "never" or best.set != "own" and not best.trips:
        return out
    say = words.pair("هذه منطقته.", "It is this driver's own area.") if best.set == "own" else \
        words.pair("يعرف المنطقة، راحها {n}.", "Knows the area: has been there {n}.", n=words.times(best.trips))
    return {k: f"{out[k]} {say[k]}" for k in out}


def _reason(b: Board, p: Plan, s, n: int, left: float, go: float, wait: float) -> dict:
    c = p.chain[s.i]
    i = c[n]
    if i in b.lock:
        return _kept(b, i)
    near = s.home and not s.window.goes_on and n == len(c) - 1 and b.ek[s.i][i] <= 8
    tail = ("، وتنتهي عند مبيت الباص", ", and it ends where the bus stays overnight") if near and b.ek[s.i][i] < 1 else \
        ("، وتنتهي على بعد {k} من مبيت الباص", ", and it ends {k} from where the bus stays overnight") if near else \
        ("، وكانت معه أمس", ", and it was the same driver yesterday") if s.driver.id in b.was[i] else ("", "")
    k = words.km(b.ek[s.i][i])
    if n == 0 and not s.running:
        if s.home and b.sk[s.i][i] < 1:
            return words.pair("أول رحلة في يومه، تبدأ من مكان مبيت الباص" + tail[0] + ".",
                              "First trip of the day, from where the bus stays overnight" + tail[1] + ".", k=k)
        if s.home:
            return words.pair("أول رحلة في يومه، تبدأ على بعد {a} من مبيت الباص" + tail[0] + ".",
                              "First trip of the day, {a} from where the bus stays overnight" + tail[1] + ".", a=words.km(b.sk[s.i][i]), k=k)
        return words.pair("أول رحلة في يومه، مع وردية {t}" + tail[0] + ".", "First trip of the day, with the {t} shift" + tail[1] + ".",
                          t=words.clock(b.trips[i].shift_min), k=k)
    at = words.clock(left)
    if go < 1:
        ar, en = "ينهي الرحلة السابقة {at}، وهذه تبدأ من المكان نفسه", "Finishes the previous trip at {at}, and this one starts at the same place"
        if n == 0:
            ar, en = "يكون متاحًا {at} في مكان بدايتها", "Free at {at}, at the place where it starts"
    else:
        ar, en = "ينهي الرحلة السابقة {at}، وهذه تبدأ على بعد {go}", "Finishes the previous trip at {at}, and this one starts {go} away"
        if n == 0:
            ar, en = "يكون متاحًا {at}، وهذه تبدأ على بعد {go}", "Free at {at}, and this one starts {go} away"
    if wait >= 30:
        tail = ("، وينتظر قبلها {w}" + tail[0], ", after a wait of {w}" + tail[1])
    return words.pair(ar + tail[0] + ".", en + tail[1] + ".", at=at, go=words.minutes(go), k=k, w=words.minutes(wait))


def _shared(b: Board, p: Plan) -> list:
    out = []
    for bus, ss in b.shared.items():
        on = [s for s in ss if p.chain[s.i]]
        name = b.bus[bus].name or bus
        for x, y in zip(on, on[1:]):
            if x.driver.id == y.driver.id:
                continue
            a, c = b.d[p.chain[x.i][-1]], b.o[p.chain[y.i][0]]
            km = b.tr.km(a, c)
            if km > b.st.handover_far_km:
                out.append({"code": "handover_far", "driver": y.driver.id, "trips": [b.trips[p.chain[x.i][-1]].id, b.trips[p.chain[y.i][0]].id], **words.pair(
                    "باص {bus}: يتركه {x} {t} على بعد {km} ({go}) من أول رحلة للسائق {y} {u}. رتّبوا مكان التسليم.",
                    "Bus {bus}: {x} leaves it at {t}, {km} ({go}) from the first trip of {y} at {u}. Agree where to hand it over.",
                    go=words.minutes(b.tr.minutes(a, c, p.runs[x.i].end)), bus=name, x=x.driver.name or x.driver.id, y=y.driver.name or y.driver.id,
                    t=words.clock(p.runs[x.i].end), u=words.clock(p.runs[y.i].starts[0]), km=words.km(km))})
    return out


def _handoff(b: Board, p: Plan) -> list:
    """A duty that goes on after this plan, as the `running` part of tomorrow's input (tomorrow's clock)."""
    out = []
    for s in b.slots:
        if s.window.goes_on and p.chain[s.i]:
            r = p.runs[s.i]
            free = r.end + b.st.turnaround_min
            out.append({"driver": s.driver.id, "running": {"place": b.d[p.chain[s.i][-1]], "free_from": free - 1440, "worked_min": free - r.first + s.worked}})
    return out


# ── one trip, dragged on the screen ─────────────────────────────────────────
def candidates(day: Any, plan: Any, trip_id: str, limit: int = 3, now_min: Optional[float] = None) -> dict:
    """The best drivers for one trip in the plan as it stands, with reasons, and why each of the others cannot.

    Without now_min the plan is still being prepared, so a driver's other trips may move inside their allowed time
    (`also_moves` says which). With now_min the times have been announced and stay as they are.
    {"trip", "best": [{"driver", "bus", "start_min", "now": has it already, "empty_km", "length_min", "also_moves", "ar", "en"}],
     "also": how many more could, "cannot": [{"driver", "code", "late_min", "ar", "en"}], the nearest first}"""
    day = as_input(day)
    trip = {t.id: t for t in day.trips}
    if trip_id not in trip:
        raise InputError([{"where": "trip_id", "message": f"there is no trip '{trip_id}'"}])
    from .travel import Travel
    tr = Travel(day)
    has: dict = {}
    starts: dict = {}
    for d, w, rows in read_duties(plan):
        for t, at in rows:
            if t in trip:
                has.setdefault(d, []).append((w, t))
                starts[t] = at
    far = {z.id for z in day.zones if z.far}
    count = lambda ts: sum(2 if far & set(trip[t].zones) else 1 for t in ts)             # noqa: E731
    share = shares(day, {d.id: d.windows for d in day.drivers if d.windows and not d.absent}, count(starts))
    groups: dict = {}                                        # drivers who share a bus are looked at together
    for d in day.drivers:
        groups.setdefault(d.bus or f"-{d.id}", []).append(d)
    can, cannot = [], []
    for ds in groups.values():
        ids = {t for d in ds for _w, t in has.get(d.id, [])} | {trip_id}
        now = next((d.id for d in ds if any(t == trip_id for _w, t in has.get(d.id, []))), None)
        sub = replace(day, drivers=tuple(ds), trips=tuple(trip[t] for t in sorted(ids)), locks=tuple(
            k for k in day.locks if k.trip in ids and k.trip != trip_id), history=(), yesterday=day.yesterday)
        b = Board(sub, tr, pins={t: starts[t] for t in ids if t != trip_id and t in starts} if now_min is not None else None)
        i = b.at.get(trip_id)
        if i is None:
            return {"trip": trip_id, "best": [], "also": 0, "cannot": [], "reserved": True}
        p = Plan(b, share=share)
        for s in b.slots:
            c = b.order([b.at[t] for w, t in has.get(s.driver.id, []) if w == s.w and t != trip_id and t in b.at])
            if c and not p.put(s.i, c):
                b.may[s.i] = [False] * b.n
                b.why_not[s.i][i] = b.why_not[s.i][i] or "busy_plan"
        for d in ds:
            if d.id in b.no_duty:
                cannot.append({"driver": d.id, **words.cannot(b.no_duty[d.id])})
                continue
            best, why = None, None
            for s in b.slots_of[d.id]:
                got = p.best_place(s.i, i) if b.may[s.i][i] else None
                if got and now_min is not None and p.attempt(s.i, got[1])[1].starts[got[1].index(i)] < now_min + b.st.notice_min:
                    got, why = None, {**words.cannot("too_soon"), "late": 0}
                if got and (best is None or got[0] < best[0]):
                    best = (got[0], s, got[1])
                elif not got and why is None or not got and why["code"] in ("before_hours", "after_hours"):
                    why = {"code": "busy_plan", "ar": "خطته الحالية فيها تعارض", "en": "has a conflict in the current plan", "late": 0} \
                        if b.why_not[s.i][i] == "busy_plan" else explain(p, s.i, i) or why
            if best is None:
                late = why.pop("late")
                cannot.append({"driver": d.id, "late_min": late or None, **why})
                continue
            cost, s, chain = best
            before = p.runs[s.i]
            q = p.copy()
            q.put(s.i, chain)
            row = duty_of(b, q, s, [])
            x = chain.index(i)
            can.append((cost, d.id, {"driver": d.id, "bus": s.bus, "window": s.w, "start_min": row.trips[x].start_min, "now": d.id == now,
                                     "empty_km": round(row.empty_km - (duty_of(b, p, s, []).empty_km if before else 0), 1), "length_min": row.length_min,
                                     "also_moves": [{"trip": r.trip, "start_min": r.start_min} for r in row.trips if starts.get(r.trip, r.start_min) != r.start_min
                                                    and r.trip != trip_id],
                                     "trips": len(chain), **row.trips[x].why}))
    can.sort(key=lambda c: (c[0], c[1]))
    cannot.sort(key=lambda c: (c.get("late_min") is None, c.get("late_min") or 0, c["code"], c["driver"]))
    return {"trip": trip_id, "best": [c[2] for c in can[:limit]], "also": max(0, len(can) - limit), "cannot": cannot}
