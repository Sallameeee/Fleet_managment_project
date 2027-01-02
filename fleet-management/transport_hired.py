"""TRANSPORT MODULE — the vehicles from outside the company on one day: each has a number and, once a person has written it, a name.

  take(...)      a plan was applied: the outside vehicles it counted are kept, each with its trips and its number
  of_day(...)    the vehicles as the day stands now. A trip that got a driver leaves its vehicle, a trip that lost its driver goes to one
                 that can still drive it. Numbers never move, and a person who has a name keeps exactly the trips he was given.
  name(...)      writes a name on one vehicle. Its trips are his from then on: no plan gives them to anybody else.
  release(...)   before a plan is taken back: what the names had fixed is as it was. clear(...): its vehicles go.
  known(...)     the names used before, each with the areas it went to.

A named vehicle is a promise to a person, so its trips are marked as covered from outside and locked, at the times he was given.
What they were before is kept beside them, to be put back. Nobody is told anything from here."""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Optional

import dispatch_engine as de
import transport_core as tc
import transport_dispatch as td
import transport_learn as learn
import transport_plan as tp
import transport_rules as rules
from database import supabase
from dispatch_engine.external import refit
from dispatch_engine.travel import Travel


def _rows(org_id: str, day: date) -> list:
    return tc.rows(supabase.table("tr_hired").select("n, kind, name, trips, zone_ids").eq("org_id", org_id).eq("plan_date", day.isoformat()).order("n"))


def _store(org_id: str, day: date, old: list, new: list, by: Optional[str] = None) -> None:
    """Only what differs is written."""
    was, now = {v["n"]: v for v in old}, {v["n"]: v for v in new}
    gone = [n for n in was if n not in now]
    if gone:
        supabase.table("tr_hired").delete().eq("org_id", org_id).eq("plan_date", day.isoformat()).in_("n", gone).execute()
    put = [{**{k: v[k] for k in ("n", "kind", "name", "trips", "zone_ids")}, "org_id": org_id, "plan_date": day.isoformat(), "updated_at": tc.now_utc().isoformat(), "updated_by": by}
           for n, v in now.items() if was.get(n) != v]
    if put:
        supabase.table("tr_hired").upsert(put, on_conflict="org_id,plan_date,n").execute()


def _needs(refs: tc.Refs, rows: dict, sites: Optional[set], cfg: dict) -> set:
    """The trips somebody from outside has to drive: no driver of ours, not in a reserved zone, and complete."""
    held = {i for i, z in refs.zones.items() if z.get("reserved")}
    return {i for i, r in rows.items() if rules.live(r) and not r.get("driver_id") and (sites is None or r.get("site_id") in sites)
            and not held & set(r.get("zone_ids") or []) and td._missing(refs, r, cfg) is None}


def _zones(rows: dict, trips: list) -> list:
    n = Counter(z for t in trips for z in (rows.get(t["trip"]) or {}).get("zone_ids") or [])
    return [z for z, _ in sorted(n.items(), key=lambda x: (-x[1], x[0]))]


def _fit(org_id: str, day: date, sites: Optional[list], have: list, free: list, need: set) -> list:
    """have: the rows of before; the named ones stay. free: [(number or None, [trip ids])] for the others."""
    rows = tp.get_day(org_id, day).rows
    inp = de.DayInput.from_json(td._plain(td.build(org_id, day, sites=sites)["input"]))
    out = [{**v, "trips": [t for t in v["trips"] if t["trip"] in need]} for v in have if v["name"]]
    out = [{**v, "zone_ids": _zones(rows, v["trips"])} for v in out if v["trips"]]
    his = {t["trip"] for v in out for t in v["trips"]}
    ids = (need & {t.id for t in inp.trips}) - his           # a trip the engine is not given cannot be put in a vehicle
    got = refit(inp, Travel(inp), [[t for t in x if t in ids] for _n, x in free], sorted(ids))
    new, taken = [], {v["n"] for v in out}
    for i, x in enumerate(got):
        if not x["trips"]:
            continue
        v = {"n": free[i][0] if i < len(free) else None, "kind": x["kind"], "name": None, "trips": [{"trip": t, "start": s, "min": m} for t, s, m in x["trips"]]}
        v["zone_ids"] = _zones(rows, v["trips"])
        if v["n"] is None:
            new.append(v)
        else:
            out.append(v)
            taken.add(v["n"])
    n = 0                                                    # new numbers: first those who stand in this day's own list, by their start
    for v in sorted(new, key=lambda v: (all(td.late_sheet(rows.get(t["trip"]), day) for t in v["trips"]), v["trips"][0]["start"], v["trips"][0]["trip"])):
        n = next(k for k in range(n + 1, 10 ** 4) if k not in taken)
        out.append({**v, "n": n})
    return sorted(out, key=lambda v: v["n"])


def take(org_id: str, day: date, vehicles: list, by: Optional[str] = None) -> list:
    """The vehicles a plan has counted. One that mostly has the trips of a vehicle of before keeps its number."""
    refs, have, plan = tc.refs(org_id), _rows(org_id, day), td._applied(org_id, day)
    lists = [[t["trip"] for t in v["trips"]] for v in vehicles]
    pairs = sorted((-len({t["trip"] for t in v["trips"]} & set(ids)), v["n"], i) for v in have if not v["name"] for i, ids in enumerate(lists))
    number: dict = {}
    for common, n, i in pairs:
        if common and i not in number and n not in number.values():
            number[i] = n
    need = _needs(refs, tp.get_day(org_id, day).rows, td.scope(refs, td._day_sites(plan)), tc.settings(org_id))
    new = _fit(org_id, day, td._day_sites(plan), have, [(number.get(i), ids) for i, ids in enumerate(lists)], need)
    _store(org_id, day, have, new, by)
    return _now(org_id, day, new)


def _now(org_id: str, day: date, vehicles: list) -> list:
    """A person with a name drives at the times written on his trips, whoever wrote them."""
    rows = tp.get_day(org_id, day).rows
    return [{**v, "trips": sorted(({**t, "start": rows[t["trip"]]["depart_min"], "min": rows[t["trip"]]["duration_min"]} for t in v["trips"] if t["trip"] in rows), key=lambda t: t["start"])} if v["name"] else v for v in vehicles]


def of_day(org_id: str, day: date) -> list:
    """[{n, kind, name, trips: [{trip, start, min}], zone_ids}]: empty until a plan is in the day."""
    plan = td._applied(org_id, day)
    if not plan:
        return []
    have = _rows(org_id, day)
    if not have and (plan.get("external") or {}).get("vehicles"):
        return take(org_id, day, plan["external"]["vehicles"])
    refs = tc.refs(org_id)
    need = _needs(refs, tp.get_day(org_id, day).rows, td.scope(refs, td._day_sites(plan)), tc.settings(org_id))
    if {t["trip"] for v in have for t in v["trips"]} == need:
        return _now(org_id, day, have)
    new = _fit(org_id, day, td._day_sites(plan), have, [(v["n"], [t["trip"] for t in v["trips"]]) for v in have if not v["name"]], need)
    _store(org_id, day, have, new)
    return _now(org_id, day, new)


def external(vehicles: list, rows: dict) -> dict:
    """The vehicles in the shape a plan counts them, with their numbers and names."""
    out = []
    for v in vehicles:
        trips = [{"trip": t["trip"], "start_min": t["start"], "end_min": t["start"] + t["min"]} for t in v["trips"] if t["trip"] in rows]
        if trips:
            out.append({"n": v["n"], "name": v["name"], "kind": v["kind"], "start_min": trips[0]["start_min"], "end_min": max(t["end_min"] for t in trips), "trips": trips})
    return {"buses": sum(v["kind"] == "bus" for v in out), "cars": sum(v["kind"] == "car" for v in out), "vehicles": out}


def known(refs: tc.Refs, day: date) -> list:
    """[{name, days, zones: [{zone, n}]}]: whoever drove for the company before without being one of its drivers here."""
    ours = {tc.norm(w) for d in refs.drivers.values() if d["status"] != "removed" for w in [d["name"], *(d.get("name_aliases") or [])]}
    ours |= {tc.norm(z["reserved_name"]) for z in refs.zones.values() if z.get("reserved_name")}
    got = [(r["other_name"], r["day"], r["zone_ids"]) for r in learn.lists(refs.org_id) if r.get("other_name")]
    got += [(r["name"], r["plan_date"], r["zone_ids"]) for r in tc.all_rows(lambda: supabase.table("tr_hired").select("name, plan_date, zone_ids").eq("org_id", refs.org_id)
                                                                         .not_.is_("name", "null").neq("plan_date", day.isoformat()).order("plan_date").order("n"))]
    got += [(s["name"], d, []) for (_i, d), s in refs.stand_ins.items() if d != day.isoformat()]
    out: dict = {}
    for name, d, zones in got:
        k = tc.norm(name)
        if k and k not in ours:
            x = out.setdefault(k, {"name": name, "days": set(), "n": Counter()})
            x["days"].add(d)
            x["n"].update(z for z in zones or [] if z in refs.zones)
    return [{"name": x["name"], "days": len(x["days"]), "zones": [{"zone": z, "n": n} for z, n in x["n"].most_common()]} for _k, x in sorted(out.items())]


def _change(org_id: str, day: date, who: dict, changes: list) -> None:
    if not changes:
        return
    try:
        tp._rpc_apply(tp.get_day(org_id, day, fresh=True), changes, who, source="manual", note="hired")
    except tp.Conflict:
        raise tc.bad("غيّر شخص آخر بعض هذه الرحلات. حدّث الصفحة.", "Somebody else changed some of these trips. Refresh the page.", 409)


def _back(v: dict, rows: dict, only: Optional[set] = None) -> list:
    """What a name had fixed, as it was. A trip that has a driver by now stays as it is."""
    return [{"id": t["trip"], "set": t["was"]} for t in v["trips"] if t.get("was") and (only is None or t["trip"] in only) and t["trip"] in rows and not rows[t["trip"]].get("driver_id")]


def name(org_id: str, day: date, n: int, user: dict, text: Optional[str]) -> dict:
    """Writes, changes or takes away the name on one vehicle."""
    who, refs, now = tc.actor(user), tc.refs(org_id), of_day(org_id, day)
    have, rows = _rows(org_id, day), tp.get_day(org_id, day, fresh=True).rows
    v = next((v for v in have if v["n"] == n), None)
    tc.need(v is not None and any(x["n"] == n for x in now), 404, "This vehicle is no longer in the day.")
    text = tc.clean(text)[:60] or None
    if text:
        k = tc.norm(text)
        if any(tc.norm(s["name"]) == k for (_i, d), s in refs.stand_ins.items() if d == day.isoformat()):
            raise tc.bad("هذا الاسم يعمل مكان أحد السائقين في اليوم نفسه.", "This person works in a driver's place on this day.", 409)
        if any(o["n"] != n and tc.norm(o["name"]) == k for o in have if o["name"]):
            raise tc.bad("هذا الاسم مكتوب على سيارة أخرى في اليوم نفسه.", "This name is already on another vehicle of this day.", 409)
        if any(k == tc.norm(w) for d in refs.drivers.values() if d["status"] != "removed" for w in [d["name"], *(d.get("name_aliases") or [])]):
            raise tc.bad("هذا الاسم لأحد سائقي الشركة. اختره من الرحلة نفسها.", "This is one of the company's own drivers. Choose them on the trip itself.", 409)
    trips, changes = [dict(t) for t in v["trips"]], []
    if text and not v["name"]:
        for t in trips:
            r = rows.get(t["trip"])
            if r is None or r.get("driver_id"):
                raise tc.bad("تغيّرت رحلات هذه السيارة الآن. حدّث الصفحة.", "The trips of this vehicle have just changed. Refresh the page.", 409)
            t["was"] = {k: r.get(k) for k in ("depart_min", "duration_min", "locked", "outside")}
            changes.append({"id": r["id"], "set": {"outside": True, "locked": True, "depart_min": int(t["start"]), "duration_min": int(t["min"])}, "was": {"driver_id": None, **t["was"]}})
    elif not text and v["name"]:
        changes = _back(v, rows)
        for t in trips:
            t.pop("was", None)
    _change(org_id, day, who, changes)
    _store(org_id, day, have, [{**o, "name": text, "trips": trips} if o["n"] == n else o for o in have], who["id"])
    return external(of_day(org_id, day), tp.get_day(org_id, day).rows)


def release(org_id: str, day: date, user: dict, only: Optional[set] = None) -> list:
    """What the names have fixed is as it was, for all trips or for these. Gives what hold() needs to fix it again."""
    have = _rows(org_id, day)
    if not any(v["name"] for v in have):
        return []
    rows = tp.get_day(org_id, day, fresh=True).rows
    out = [c for v in have if v["name"] for c in _back(v, rows, only)]
    fixed = [{"id": c["id"], "set": {k: rows[c["id"]].get(k) for k in c["set"]}} for c in out]
    _change(org_id, day, tc.actor(user), out)
    return fixed


def hold(org_id: str, day: date, user: dict, fixed: list) -> None:
    """The plan could not be taken back after all: the names keep their trips."""
    _change(org_id, day, tc.actor(user), fixed)


def clear(org_id: str, day: date) -> None:
    supabase.table("tr_hired").delete().eq("org_id", org_id).eq("plan_date", day.isoformat()).execute()
