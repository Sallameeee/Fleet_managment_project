"""One trip and one driver: does it fit, and if not, what exactly is in the way."""

from __future__ import annotations

import math
from typing import Optional

from . import words
from .board import EPS, Board, Plan


def squeeze(p: Plan, k: int, i: int) -> Optional[tuple]:
    """(delays {trip: minutes}, chain, position) of the way to add trip i to slot k with the least delay, when
    delays were allowed. Only the clock is looked at here, not the length of the day or the rest."""
    b, s, c, best = p.b, p.b.slots[k], p.chain[k], None
    at = sum(1 for x in c if b.e[x] + b.l[x] < b.e[i] + b.l[i])
    for x in sorted({max(0, at - 1), at, min(len(c), at + 1)}):
        new, late, last = c[:x] + [i] + c[x:], {}, None
        t = b.sd[k][new[0]]
        lo = p.floor(s, new[0]) if s.before else -math.inf
        t = max(t, lo)
        for q in new:
            t = max(b.e[q], t if last is None else t + b.T[last][q])
            if t > b.l[q] + EPS:
                late[q] = math.ceil(t - b.l[q] - EPS)
            last = q
        key = (max(late.values(), default=0), sum(late.values()), abs(x - at))
        if best is None or key < best[0]:
            best = (key, late, new, x)
    return best[1:] if best else None


def with_delays(p: Plan, k: int, chain: list, late: dict) -> Optional[tuple]:
    """(cost, run) of a chain when these trips may start that much later than the rules say."""
    b = p.b
    old = {q: (b.e[q], b.l[q], b.T[q], b.D[q]) for q in late}
    for q, m in late.items():
        b.allow(q, b.e[q], b.l[q] + m)
    try:
        return p.attempt(k, chain)
    finally:
        for q, was in old.items():
            b.e[q], b.l[q], b.T[q], b.D[q] = was


def explain(p: Plan, k: int, i: int) -> Optional[dict]:
    """Why slot k cannot take trip i as {"code", "ar", "en", "late"}; None when it can."""
    b = p.b
    s, t, st = b.slots[k], b.trips[i], b.st
    code = b.why_not[k][i]
    if code:
        bus = b.bus.get(s.bus) if s.bus else None
        w = s.window
        facts = {"needs_bus": lambda: {"riders": t.riders}, "seats": lambda: {"riders": t.riders, "seats": bus.seats},
                 "before_hours": lambda: {"t": words.clock(w.from_shift[0])}, "after_hours": lambda: {"t": words.clock(w.to_shift[1])}}
        return {**words.cannot(code, **facts.get(code, dict)()), "late": None}
    if p.best_place(k, i):
        return None
    twin = next((q for q in p.chain[k] if b.twin[i] >> q & 1), None)
    if twin is not None:
        return {**words.cannot(f"same_hour_{t.direction}", t=words.clock(t.shift_min)), "code": "same_hour", "late": None}
    late, chain, x = squeeze(p, k, i)
    worst = max(late.values(), default=0)
    if worst:
        clash = [q for q in p.chain[k] if b.e[i] < b.l[q] + b.busy[q] and b.e[q] < b.l[i] + b.busy[i]]
        if clash and worst > max(30, 2 * st.slack_min):
            q = max(clash, key=lambda q: min(b.l[i] + b.busy[i], b.e[q] + b.busy[q]) - max(b.e[i], b.e[q]))
            a = p.runs[k].starts[p.chain[k].index(q)]
            return {**words.cannot("busy", a=words.clock(a), b=words.clock(a + b.busy[q])), "late": worst}
        if i in late and x:
            q = chain[x - 1]
            end = p.runs[k].starts[x - 1] + b.busy[q] if p.runs[k] else 0
            return {**words.cannot("late", late=words.minutes(late[i]), end=words.clock(end), go=words.away(b.D[q][i])), "late": worst}
        if i in late:
            if s.running:
                return {**words.cannot("not_free_yet", t=words.clock(b.sd[k][i])), "late": worst}
            return {**words.cannot("short_rest", rest=words.hours(st.rest_min)), "late": worst} if any(g[2] for g in s.before) or s.ready > -1e6 \
                else {**words.cannot("bus_shared"), "late": worst}
        q = max((q for q in chain if q in late), key=late.get)       # the first of the trips it would delay the most
        return {**words.cannot("next_late", late=words.minutes(late[q]), t=words.clock(p.runs[k].starts[p.chain[k].index(q)])), "late": worst}
    r = b.run(s, chain)                              # the clock is fine: the day is too long, or a duty around this one is in the way
    if r is None and st.hard_length_min is not None:
        length = _length(b, s, chain)
        if length > st.hard_length_min:
            return {**words.cannot("too_long", len=words.hours(length), limit=words.hours(st.hard_length_min)), "late": 0}
    if s.shut and r is None:
        return {**words.cannot(s.shut[0][2]), "late": 0}
    same = any(g[2] and p.runs[g[0]] for g in (*s.before, *s.after))
    other = any(not g[2] and p.runs[g[0]] for g in (*s.before, *s.after))
    return {**(words.cannot("bus_shared") if other and not same else words.cannot("short_rest", rest=words.hours(st.rest_min))), "late": 0}


def _length(b: Board, s, chain: list) -> float:
    """How long the day would be, limit or not."""
    t = back = None
    starts = []
    for q in chain:
        t = max(b.e[q], b.sd[s.i][q] if t is None else t + b.T[starts[-1][0]][q])
        starts.append((q, t))
    end = t + b.busy[chain[-1]]
    if s.running:
        return end - s.ready + s.worked
    back = t
    for x, y in zip(reversed(chain[:-1]), reversed(chain[1:])):
        back = min(b.l[x], back - b.T[x][y])
    return end - max(back, starts[0][1])


def nobody(p: Plan, i: int) -> tuple:
    """(sentence, {code: drivers}, the nearest driver's slot) for an open trip."""
    b, st = p.b, p.b.st
    found: dict = {}                                 # driver -> his best answer
    rank = {None: 0, "costly": 0, "late": 1, "next_late": 1, "not_free_yet": 1, "too_long": 2, "short_rest": 2, "bus_shared": 2,
            "busy": 3, "same_hour": 3, "away": 4, "not_his_area": 5, "needs_bus": 5, "seats": 5, "before_hours": 6, "after_hours": 6}
    for s in b.slots:
        e = explain(p, s.i, i)
        if e is None:
            cost, chain = p.best_place(s.i, i)
            r = p.attempt(s.i, chain)[1]
            x = chain.index(i)
            extra = (b.K[chain[x - 1]][i] if x else b.sk[s.i][i]) + (b.K[i][chain[x + 1]] if x + 1 < len(chain) else 0)
            e = {**words.cannot("costly", km=words.km(extra), len=words.hours(r.length)), "late": 0, "cost": cost}
        key = (rank.get(e["code"], 7), e["late"] or 0, e.get("cost", 0))
        old = found.get(s.driver.id)
        if old is None or key < old[0]:
            found[s.driver.id] = (key, e, s.i)
    reasons: dict = {}
    for d, code in b.no_duty.items():
        reasons[code] = reasons.get(code, 0) + 1
    for _k, e, _s in found.values():
        reasons[e["code"]] = reasons.get(e["code"], 0) + 1
    if not found:
        return words.pair("لا يوجد سائق متاح في هذا اليوم.", "No driver is available this day."), reasons, None
    (_r, e, k) = min(found.values(), key=lambda v: (v[0], v[2]))
    off = sum(reasons.get(c, 0) for c in ("before_hours", "after_hours", "only_given"))
    here = len(found) - off
    who = b.slots[k].driver.name or b.slots[k].driver.id
    if here <= 0:
        return words.pair("لا يعمل أي سائق في وردية {t}.", "No driver works at the {t} shift.", t=words.clock(b.trips[i].shift_min)), reasons, None
    if e["code"] in ("needs_bus", "seats"):
        return words.pair("السائق المتاح في هذا الوقت معه سيارة، وفي الرحلة {r} ركاب.", "Only a car is free then, and this trip has {r} riders.",
                          r=b.trips[i].riders), reasons, None
    hard = e["code"] in ("busy", "same_hour")
    head_ar = "كل السائقين العاملين في هذا الوقت ({n}) في رحلات أخرى." if hard else "لا يلحق بها أحد من السائقين العاملين في هذا الوقت ({n})."
    head_en = "All drivers working then ({n}) are on other trips." if hard else "None of the drivers working then ({n}) can make it."
    if e["code"] == "costly":
        head_ar, head_en = "لم يأخذها أحد لأنها تطيل يوم السائق أكثر مما تفيد.", "Left open because it would make a driver's day too long or too empty."
    if hard:
        return words.pair(head_ar, head_en, n=here), reasons, k
    return words.pair(head_ar + " أقربهم {who}: {why}.", head_en + " The nearest, {who}, {why}.", n=here, who=who, why=(e["ar"], e["en"])), reasons, k


def suggest(p: Plan, i: int, taken: Plan) -> Optional[dict]:
    """The driver who could take open trip i if trips move by at most the slack. `taken` holds the suggestions
    already made, so that all of them can be accepted together."""
    b, st, best = p.b, p.b.st, None
    if not st.slack_min:
        return None
    for s in b.slots:
        if not b.may[s.i][i]:
            continue
        late, chain, _x = squeeze(taken, s.i, i)
        if not late or max(late.values()) > st.slack_min or any(q in b.lock for q in late):
            continue
        late = {**taken_delays(taken, s.i), **late}
        got = with_delays(taken, s.i, chain, late)
        if not got:
            continue
        key = (len(late), sum(late.values()), got[0] - taken.cost[s.i], s.i)
        if best is None or key < best[0]:
            best = (key, s, chain, late, got)
    if not best:
        return None
    _key, s, chain, late, got = best
    keep_delays(taken, s.i, chain, late, got)
    start = got[1].starts[chain.index(i)]
    worst = max(late.values())
    other = [q for q in late if q != i]
    why = words.pair("يأخذها {who} إذا تأخر موعدها {m}.", "{who} can take it if it starts {m} later.", who=s.driver.name or s.driver.id, m=words.minutes(worst)) \
        if not other else words.pair("يأخذها {who} إذا قبلنا تأخيرًا حتى {m} في {n}.", "{who} can take it if {n} may start up to {m} later.",
                                     who=s.driver.name or s.driver.id, m=words.minutes(worst), n=words.of_his_trips(len(late)))
    return {"driver": s.driver.id, "bus": s.bus, "window": s.w, "start_min": start,
            "delays": [{"trip": b.trips[q].id, "minutes": m} for q, m in late.items()], "why": why}


def taken_delays(p: Plan, k: int) -> dict:
    return getattr(p, "late", {}).get(k, {})


def keep_delays(p: Plan, k: int, chain: list, late: dict, got: tuple) -> None:
    if not hasattr(p, "late"):
        p.late = {}
    p.late[k] = late
    for q in chain:
        p.where[q] = k
    p.chain[k], (p.cost[k], p.runs[k]) = list(chain), got
