"""TRANSPORT MODULE — the daily plan.

A day's rows (tr_trips) are prepared from the dispatcher's OWN latest published
plan of a comparable working day, adjusted for days of operation, holidays,
leave and maintenance (`prepare`). A trip whose driver is off is left empty:
nothing is ever assigned that the dispatcher did not choose.

Every change is one atomic batch (`apply`, SQL tr_plan_apply) with a log, so any
batch can be undone (`revert`). `publish` turns the plan into ordinary
assignments and tells only the drivers whose trips changed.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
import transport_msgs as msgs
import transport_rules as rules
from database import supabase

log = logging.getLogger("transport_plan")

# what a person may set on a row; SYS = written by the system itself
USER_FIELDS = {"driver_id", "vehicle_id", "depart_min", "duration_min", "status", "cancel_reason", "locked", "note", "expected", "ack", "name", "vehicle_kind", "outside"}
PUB_KEYS = ("driver_id", "vehicle_id", "depart_min", "duration_min", "route_id", "status")
CARRY = ("driver_id", "vehicle_id", "depart_min")
OUT = ("id", "line_id", "run_id", "client_id", "direction", "route_id", "name", "depart_min", "duration_min", "expected", "min_seats", "driver_id",
       "vehicle_id", "status", "cancel_reason", "source", "locked", "note", "base", "pub", "published_at", "sent_at", "seen_at", "confirmed_at",
       "problem", "cover", "merge_id", "outcome", "started_at", "ended_at", "trip_id", "rev", "ack", "keep", "sim", "updated_at", "updated_by", "facts",
       "site_id", "zone_ids", "import_id", "shift_min", "vehicle_kind", "points", "duration_est", "outside")


# ── a day in memory ─────────────────────────────────────────────────────────
class Day:
    def __init__(self, org_id: str, day: date):
        self.org_id, self.day = org_id, day
        self.rows: dict = {}
        self.meta: dict = {}
        self.at = 0.0
        self.lock = threading.RLock()

    @property
    def revision(self) -> int:
        return int(self.meta.get("revision") or 0)

    def read(self) -> "Day":
        d = self.day.isoformat()
        m = tc.rows(supabase.table("tr_days").select("*").eq("org_id", self.org_id).eq("plan_date", d).limit(1))
        rs = tc.all_rows(lambda: supabase.table("tr_trips").select("*").eq("org_id", self.org_id).eq("plan_date", d).order("depart_min").order("id"))
        with self.lock:
            self.meta = m[0] if m else {}
            self.rows = {r["id"]: r for r in rs}
            self.at = time.monotonic()
        return self

    def sync(self) -> "Day":
        """Another process or a script may have written: compare the revision (one small read, at most every 3 s)."""
        if time.monotonic() - self.at < 3:
            return self
        m = tc.rows(supabase.table("tr_days").select("*").eq("org_id", self.org_id).eq("plan_date", self.day.isoformat()).limit(1))
        rev = int((m[0] if m else {}).get("revision") or 0)
        if rev != self.revision:
            return self.read()
        self.meta = m[0] if m else self.meta
        self.at = time.monotonic()
        return self


_days: dict = {}
_days_lock = threading.Lock()


def get_day(org_id: str, day: date, fresh: bool = False) -> Day:
    key = (org_id, day)
    with _days_lock:
        d = _days.get(key)
        if d is None:
            if len(_days) > 60:
                for k in sorted(_days, key=lambda k: _days[k].at)[:20]:
                    _days.pop(k, None)
            d = _days[key] = Day(org_id, day)
    return d.read() if fresh or not d.at else d.sync()


def forget_day(org_id: str, day: Optional[date] = None) -> None:
    with _days_lock:
        for k in [k for k in _days if k[0] == org_id and (day is None or k[1] == day)]:
            _days.pop(k)


def row_out(r: dict) -> dict:
    return {k: r.get(k) for k in OUT}


def dirty(r: dict) -> bool:
    """Is what the driver was told different from the plan now?"""
    p = r.get("pub")
    if not p:
        return False
    if r["status"] == "cancelled" and p.get("status") == "cancelled":
        return False
    return any(p.get(k) != r.get(k) for k in PUB_KEYS)


# ── preparing a day ─────────────────────────────────────────────────────────
def due_runs(refs: tc.Refs, day: date) -> list:
    d = tc.dow(day)
    out = []
    for run in refs.runs.values():
        line = refs.lines.get(run["line_id"])
        if not line or not run["active"] or not line["active"] or line.get("archived_at") or d not in (line.get("days") or []):
            continue
        if refs.holiday(line.get("client_id"), day):
            continue
        out.append(run)
    return out


def _wanted(refs: tc.Refs, day: date, source: Optional[date] = None) -> tuple:
    """(source_day, {run_id: row fields}) — what this day should look like before anybody touches it."""
    runs = due_runs(refs, day)
    if not runs:
        return None, {}
    got = tc.rpc("tr_source", {"p": {"org": refs.org_id, "date": day.isoformat(), "runs": [r["id"] for r in runs],
                                     "day": source.isoformat() if source else None}}) or {}
    src = {r["run_id"]: r for r in got.get("rows") or []}
    iso = day.isoformat()
    over: dict = {}
    for o in refs.overrides:
        if o["from_date"] <= iso <= o["to_date"]:
            over.setdefault(o["run_id"], {}).update(o.get("set_fields") or {})
    out: dict = {}
    for run in runs:
        line = refs.lines[run["line_id"]]
        s = src.get(run["id"])
        usual = {"driver_id": run.get("default_driver_id") or line.get("default_driver_id"),
                 "vehicle_id": run.get("default_vehicle_id") or line.get("default_vehicle_id")}
        if s and line.get("defaults_at") and s.get("published_at") and line["defaults_at"] > s["published_at"]:
            s = None                                    # the line's own page was changed after that plan
        cover: dict = {}
        depart = run["depart_min"]
        if s:
            keep, base0 = s.get("keep") or {}, s.get("base") or {}
            for k in ("driver_id", "vehicle_id"):
                usual[k] = keep[k] if k in keep else s.get(k)
                if k in keep and s.get(k) and s.get(k) != keep[k]:
                    cover[k] = s[k]                      # who stood in last time, if the usual one is still off
            if "depart_min" not in keep and base0.get("depart_min") is not None and s["depart_min"] != base0["depart_min"]:
                depart = s["depart_min"]                 # a time the dispatcher moved on purpose carries on
        now = {**usual, "depart_min": depart}
        base = dict(now)
        kept: dict = {}
        for k, v in over.get(run["id"], {}).items():
            if k in CARRY and v != now[k]:
                kept[k] = now[k]
                now[k] = v
        if now["driver_id"] and refs.driver_off(now["driver_id"], day):
            alt = cover.get("driver_id")
            alt = alt if alt and not refs.driver_off(alt, day) else None
            if alt:
                kept.setdefault("driver_id", now["driver_id"])
            now["driver_id"] = alt
        if now["vehicle_id"] and refs.vehicle_off(now["vehicle_id"], day):
            alt = cover.get("vehicle_id")
            alt = alt if alt and not refs.vehicle_off(alt, day) else None
            if alt:
                kept.setdefault("vehicle_id", now["vehicle_id"])
            now["vehicle_id"] = alt
        out[run["id"]] = {
            "line_id": line["id"], "run_id": run["id"], "client_id": line.get("client_id"), "direction": run["direction"], "route_id": run.get("route_id"),
            "duration_min": run["duration_min"], "expected": run.get("expected") if run.get("expected") is not None else line.get("expected"),
            "min_seats": line.get("min_seats"), "price": line.get("price"), "source": "default", "base": base, "keep": kept or None, **now}
    return (date.fromisoformat(got["day"]) if got.get("day") else None), out


REFRESH = ("driver_id", "vehicle_id", "depart_min", "duration_min", "expected", "min_seats", "route_id", "client_id", "base", "keep", "price")


def prepare(org_id: str, day: date, *, source: Optional[date] = None, force: bool = False) -> Day:
    """Make sure the day has its rows. Rows nobody touched follow the latest
    published plan, leave, maintenance and line changes; everything a person set
    or published stays exactly as it is."""
    d = get_day(org_id, day)
    if day < tc.today() and not force:
        return d
    refs = tc.refs(org_id)
    with d.lock:
        if d.meta.get("sim"):
            return d
        chosen = source or (date.fromisoformat(d.meta["source_date"]) if (d.meta.get("meta") or {}).get("chosen") and d.meta.get("source_date") else None)
        src_day, want = _wanted(refs, day, chosen)
        have = {r["run_id"]: r for r in d.rows.values() if r.get("run_id")}
        changes: list = []
        for rid, w in want.items():
            r = have.get(rid)
            if r is None:
                changes.append({"new": w})
            elif r["source"] == "default" and not r.get("pub") and not r.get("locked") and r["status"] == "planned":
                diff = {k: w.get(k) for k in REFRESH if (r.get(k) or None) != (w.get(k) or None)}
                if diff:
                    changes.append({"id": r["id"], "set": diff})
        for rid, r in have.items():                    # no longer due (a holiday was added, the line stopped)
            if rid not in want and r["source"] == "default" and not r.get("pub"):
                changes.append({"id": r["id"], "del": True})
        if changes:
            _rpc_apply(d, changes, {"id": None, "name": None}, source="prepare", log_it=False)
        if changes or not d.meta.get("generated_at") or (src_day and d.meta.get("source_date") != src_day.isoformat()):
            fields = {"org_id": org_id, "plan_date": day.isoformat(), "generated_at": tc.now_utc().isoformat(),
                      "source_date": src_day.isoformat() if src_day else None, "meta": {**(d.meta.get("meta") or {}), "chosen": bool(chosen)}}
            supabase.table("tr_days").upsert(fields).execute()
            d.meta.update(fields)
    return d


# ── one atomic write ────────────────────────────────────────────────────────
class Conflict(Exception):
    def __init__(self, items: list):
        super().__init__("conflict")
        self.items = items


def _rpc_apply(d: Day, changes: list, who: dict, *, source: str = "manual", note: Optional[str] = None, log_it: bool = True,
               batch: Optional[str] = None) -> dict:
    res = {"revision": d.revision, "rows": [], "removed": [], "batch": batch}
    batch = batch or str(uuid.uuid4())
    for part in tc.chunks(changes, 400):
        got = tc.rpc("tr_plan_apply", {"p": {"org": d.org_id, "date": d.day.isoformat(), "batch": batch, "actor": who.get("id"),
                                             "actor_name": who.get("name"), "source": source, "note": note, "log": log_it, "changes": part}})
        if not got.get("ok"):
            for c in got.get("conflicts") or []:
                if c.get("row"):
                    d.rows[c["row"]["id"]] = c["row"]
            raise Conflict(got.get("conflicts") or [])
        with d.lock:
            for r in got["rows"]:
                d.rows[r["id"]] = r
            for i in got.get("removed") or []:
                d.rows.pop(i, None)
            d.meta["revision"] = got["revision"]
            d.at = time.monotonic()
        res["rows"] += got["rows"]
        res["removed"] += got.get("removed") or []
        res["revision"] = got["revision"]
    res["batch"] = batch
    return res


def apply(org_id: str, day: date, changes: list, who: dict, *, scope: str = "on", until: Optional[date] = None, source: str = "manual",
          note: Optional[str] = None) -> dict:
    """The dispatcher's change. scope: 'on' = carries into the next plans (they
    start from the last published one), 'day' = this day only, 'until' = until a date."""
    refs = tc.refs(org_id)
    d = get_day(org_id, day)
    todo: list = []
    until_runs: list = []
    for c in changes:
        if c.get("new"):
            todo.append({"new": _new_row(refs, day, c["new"])})
            continue
        r = d.rows.get(c.get("id"))
        tc.need(r is not None, 404, "This trip is no longer in the plan.")
        s = {k: v for k, v in (c.get("set") or {}).items() if k in USER_FIELDS}
        if s.get("driver_id"):
            tc.need(s["driver_id"] in refs.drivers, 400, "Unknown driver.")
        if s.get("vehicle_id"):
            tc.need(s["vehicle_id"] in refs.vehicles, 400, "Unknown bus.")
        if s.get("status") not in (None, "planned", "cancelled"):
            raise tc.bad("حالة غير معروفة.", "Unknown status.")
        if "depart_min" in s:
            tc.need(isinstance(s["depart_min"], int) and 0 <= s["depart_min"] < 1800, 400, "Bad time.")
        if "duration_min" in s:
            tc.need(isinstance(s["duration_min"], int) and 5 <= s["duration_min"] <= 480, 400, "Bad duration.")
        if not s:
            continue
        if s.get("outside"):                             # a trip has a driver, or a vehicle from outside, not both
            s.update(driver_id=None, vehicle_id=None)
        elif s.get("driver_id") and r.get("outside"):
            s["outside"] = False
        keep = dict(r.get("keep") or {})
        base = r.get("base") or {}
        for k in CARRY:
            if k not in s:
                continue
            # "this day only", or standing in for someone who is off: the next plan goes back to the usual one
            usual = keep.get(k, r.get(k) if r.get(k) else base.get(k))
            stand_in = k in ("driver_id", "vehicle_id") and base.get(k) and s[k] != base.get(k) and (
                refs.driver_off(base[k], day) if k == "driver_id" else refs.vehicle_off(base[k], day))
            if scope in ("day", "until") or (stand_in and scope != "force"):
                back = base.get(k) if stand_in else usual
                if back is not None and back != s[k]:
                    keep[k] = back
                else:
                    keep.pop(k, None)
            else:
                keep.pop(k, None)
        if any(k in s for k in CARRY) and (keep or None) != (r.get("keep") or None):
            s["keep"] = keep or None
        if any(k in s for k in ("driver_id", "vehicle_id", "depart_min", "status")):
            s.setdefault("source", source if source != "manual" else "manual")
            if "ack" not in s and r.get("ack"):
                s["ack"] = None                      # accepted warnings belong to the old choice
        ch = {"id": r["id"], "set": s}
        if c.get("was") is not None:
            ch["was"] = {k: v for k, v in c["was"].items() if k in USER_FIELDS}
        todo.append(ch)
        if scope == "until" and until and r.get("run_id"):
            f = {k: s[k] for k in CARRY if k in s}
            if f:
                until_runs.append({"org_id": org_id, "run_id": r["run_id"], "from_date": day.isoformat(), "to_date": until.isoformat(),
                                   "set_fields": f, "created_by": who.get("id")})
    if not todo:
        return {"revision": d.revision, "rows": [], "removed": [], "batch": None}
    res = _rpc_apply(d, todo, who, source=source, note=note)
    if until_runs:
        supabase.table("tr_overrides").insert(until_runs).execute()
        tc.forget(org_id)
    return res


def _new_row(refs: tc.Refs, day: date, n: dict) -> dict:
    """A one-off extra trip: on an existing line, or for a work site's zone."""
    for k, pool in (("driver_id", refs.drivers), ("vehicle_id", refs.vehicles)):
        tc.need(not n.get(k) or n[k] in pool, 400, "Unknown driver or bus.")
    if n.get("site_id"):
        import transport_sheet
        return transport_sheet.new_row(refs, n)
    line = refs.lines.get(n.get("line_id"))
    tc.need(line is not None, 400, "Choose a line for the extra trip.")
    direction = n.get("direction") if n.get("direction") in ("in", "out") else "in"
    run = next((r for r in refs.runs_of.get(line["id"], []) if r["direction"] == direction), None) or next(iter(refs.runs_of.get(line["id"], [])), {})
    dep = n.get("depart_min")
    tc.need(isinstance(dep, int) and 0 <= dep < 1800, 400, "Choose a departure time.")
    return {"line_id": line["id"], "client_id": line.get("client_id"), "direction": direction, "route_id": run.get("route_id"),
            "depart_min": dep, "duration_min": int(n.get("duration_min") or run.get("duration_min") or 60), "driver_id": n.get("driver_id"),
            "vehicle_id": n.get("vehicle_id"), "expected": n.get("expected") if n.get("expected") is not None else line.get("expected"),
            "min_seats": line.get("min_seats"), "price": line.get("price"), "source": "extra", "note": n.get("note"), "name": n.get("name")}


def reopened(r: dict, driver_id: Optional[str]) -> dict:
    """What an undone cover gives back: a problem that only the cover had closed is open again for the driver who reported it."""
    p = r.get("problem") or {}
    if p.get("resolved_by") != "office" or not driver_id or p.get("driver_id") not in (None, driver_id):
        return {}
    return {"problem": {k: v for k, v in p.items() if k not in ("resolved_at", "resolved_by")}}


def revert(org_id: str, day: date, batch: str, who: dict) -> dict:
    """Undo one batch (and, by reverting the undo, redo it)."""
    d = get_day(org_id, day)
    log_rows = tc.all_rows(lambda: supabase.table("tr_changes").select("*").eq("org_id", org_id).eq("plan_date", day.isoformat())
                           .eq("batch_id", batch).order("id"))
    tc.need(bool(log_rows), 404, "Nothing to undo.")
    changes: list = []
    for c in reversed(log_rows):
        if c["before"] is None:                         # it was added
            changes.append({"id": c["plan_id"], "del": True} if not (d.rows.get(c["plan_id"]) or {}).get("pub")
                           else {"id": c["plan_id"], "set": {"status": "cancelled", "cancel_reason": "undo"}})
        elif c["after"] is None:                        # it was removed
            changes.append({"new": c["before"]})
        else:
            was = {k: v for k, v in c["after"].items() if k in USER_FIELDS and k not in ("ack", "note")}
            changes.append({"id": c["plan_id"], "set": c["before"], **({"was": was} if was else {})})
    res = _rpc_apply(d, changes, who, source="undo", note=batch)
    supabase.table("tr_changes").update({"reverted_by": res["batch"]}).eq("org_id", org_id).eq("batch_id", batch).execute()
    back = []
    for i in {c["plan_id"] for c in log_rows if c.get("source") == "cover"}:
        r = d.rows.get(i) or {}
        if (r.get("cover") or {}).get("from_driver_id") and r["cover"]["from_driver_id"] == r.get("driver_id"):
            back.append({"id": i, "set": {"cover": None, **reopened(r, r["driver_id"])}})
    if back:                                            # the first driver has the line again, and so has the office their problem
        _rpc_apply(d, back, who, source="undo", log_it=False)
        res = {**res, "rows": [d.rows.get(r["id"], r) for r in res["rows"]]}
    return res


# ── judging a day ───────────────────────────────────────────────────────────
def _edges(org_id: str, day: date) -> tuple:
    a, b = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
    got = tc.all_rows(lambda: supabase.table("tr_trips").select("plan_date, driver_id, depart_min, duration_min, status").eq("org_id", org_id)
                      .in_("plan_date", [a, b]).not_.is_("driver_id", "null").order("plan_date").order("id"))
    prev = rules.rest_edges([r for r in got if r["plan_date"] == a])[0]
    nxt = rules.rest_edges([r for r in got if r["plan_date"] == b])[1]
    return {k: v - 1440 for k, v in prev.items()}, nxt


_edge_cache: dict = {}


def edges(org_id: str, day: date) -> tuple:
    hit = _edge_cache.get((org_id, day))
    if hit and time.monotonic() - hit[0] < 45:
        return hit[1]
    e = _edges(org_id, day)
    if len(_edge_cache) > 200:
        _edge_cache.clear()
    _edge_cache[(org_id, day)] = (time.monotonic(), e)
    return e


def issues(refs: tc.Refs, d: Day) -> dict:
    prev, nxt = edges(refs.org_id, d.day)
    return rules.check(list(d.rows.values()), day=d.day, drivers=refs.drivers, vehicles=refs.vehicles, lines=refs.lines, driver_off=refs.driver_off,
                       vehicle_off=refs.vehicle_off, pref=refs.pref, place=refs.ends, settings=tc.settings(refs.org_id), prev_last=prev, next_first=nxt)


_ins_cache: dict = {}


def insights(org_id: str, day: date) -> dict:
    """{fam, load, rating} — the dispatcher's own history, for the picker and suggestions."""
    hit = _ins_cache.get((org_id, day))
    if hit and time.monotonic() - hit[0] < 300:
        return hit[1]
    got = tc.parallel(ins=lambda: tc.rpc("tr_insights", {"p": {"org": org_id, "date": day.isoformat()}}) or {},
                      rt=lambda: tc.rows(supabase.table("tr_ratings").select("driver_id, score, period_start").eq("org_id", org_id)
                                         .eq("status", "rated").order("period_start", desc=True).limit(600)))
    rating: dict = {}
    for r in got["rt"]:
        rating.setdefault(r["driver_id"], float(r["score"]))
    out = {"fam": got["ins"].get("fam") or {}, "load": got["ins"].get("load") or {}, "rating": rating}
    if len(_ins_cache) > 100:
        _ins_cache.clear()
    _ins_cache[(org_id, day)] = (time.monotonic(), out)
    return out


def kw(refs: tc.Refs, d: Day) -> dict:
    ins = insights(refs.org_id, d.day)
    return dict(day=d.day, drivers=refs.drivers, vehicles=refs.vehicles, driver_off=refs.driver_off, vehicle_off=refs.vehicle_off, pref=refs.pref,
                place=refs.ends, settings=tc.settings(refs.org_id), fam=ins["fam"], load=ins["load"], rating=ins["rating"],
                prev_last=edges(refs.org_id, d.day)[0])


def suggest(refs: tc.Refs, d: Day, ids: list, limit: int = 3) -> dict:
    """{first_id: {driver: […], bus: […]}} for the uncovered trips asked about (a line's empty trips together)."""
    rows = list(d.rows.values())
    seen: set = set()
    out: dict = {}
    for i in ids:
        r = d.rows.get(i)
        if not r or i in seen:
            continue
        take = [x for x in rows if x["id"] in ids and (x["id"] == i or r.get("line_id") and x.get("line_id") == r["line_id"]) and x["status"] == "planned"
                and (x.get("driver_id") or None) == (r.get("driver_id") or None)]
        seen |= {x["id"] for x in take}
        got = {"ids": [x["id"] for x in take]}
        if any(not x.get("driver_id") for x in take):
            got["driver"] = rules.suggest(take, rows, limit=limit, **kw(refs, d))
        if any(not x.get("vehicle_id") for x in take):
            got["bus"] = rules.suggest_bus(take, rows, day=d.day, vehicles=refs.vehicles, vehicle_off=refs.vehicle_off, place=refs.ends,
                                           settings=tc.settings(refs.org_id), limit=limit)
        out[take[0]["id"]] = got
    return out


# ── ready-made changes (proposals the dispatcher sees before applying) ───────
def _diff(d: Day, r: dict, new: dict, fields=("driver_id", "vehicle_id", "depart_min", "status")) -> Optional[dict]:
    s = {k: new[k] for k in fields if k in new and new[k] != r.get(k)}
    return {"id": r["id"], "set": s, "was": {k: r.get(k) for k in s}} if s else None


def from_day(refs: tc.Refs, d: Day, src: date) -> dict:
    """Changes that would make this day like another day of the dispatcher's (same trips only)."""
    rows = {r["run_id"]: r for r in get_day(refs.org_id, src).rows.values() if r.get("run_id")}
    return _like(refs, d, rows)


def from_template(refs: tc.Refs, d: Day, tpl: dict) -> dict:
    return _like(refs, d, {r["run_id"]: r for r in tpl.get("rows") or [] if r.get("run_id")})


def _like(refs: tc.Refs, d: Day, rows: dict) -> dict:
    out, off, same = [], [], 0
    for r in d.rows.values():
        s = rows.get(r.get("run_id"))
        if not s or r["status"] == "merged" or r.get("locked") or r.get("trip_id"):
            continue
        new = {"driver_id": s.get("driver_id"), "vehicle_id": s.get("vehicle_id"), "depart_min": s["depart_min"],
               "status": "cancelled" if s.get("status") == "cancelled" else "planned"}
        for k, why in (("driver_id", refs.driver_off), ("vehicle_id", refs.vehicle_off)):
            if new[k] and why(new[k], d.day):
                off.append({"id": r["id"], k: new[k], **(why(new[k], d.day) or {})})
                new[k] = None
        ch = _diff(d, r, new)
        if ch:
            out.append(ch)
        else:
            same += 1
    return {"changes": out, "off": off, "same": same, "missing": sum(1 for r in d.rows.values() if r.get("run_id") and r["run_id"] not in rows)}


def template_rows(d: Day) -> list:
    return [{"run_id": r["run_id"], "driver_id": r.get("driver_id"), "vehicle_id": r.get("vehicle_id"), "depart_min": r["depart_min"],
             "status": "cancelled" if r["status"] == "cancelled" else "planned"} for r in d.rows.values() if r.get("run_id")]


# ── publishing ──────────────────────────────────────────────────────────────
def _assignment(refs: tc.Refs, d: Day, r: dict) -> dict:
    day = d.day + timedelta(days=int(r["depart_min"] // 1440))
    start = int(r["depart_min"] % 1440)
    end = min(1439, start + int(r["duration_min"]))
    if end <= start:
        start = max(0, end - 1)
    return {"id": r.get("assignment_id") or str(uuid.uuid4()), "org_id": refs.org_id, "driver_id": r["driver_id"], "route_id": r["route_id"],
            "vehicle_id": r["vehicle_id"], "trip_date": day.isoformat(), "start_time": tc.hm(start) + ":00", "end_time": tc.hm(end) + ":00",
            "shift_label": (refs.lines.get(r.get("line_id")) or {}).get("code")}


def snapshot(r: dict) -> dict:
    return {k: r.get(k) for k in PUB_KEYS}


def publish(org_id: str, day: date, who: dict, ids: Optional[list] = None, *, kind: str = "publish", quiet: bool = False,
            extra_set: Optional[dict] = None) -> dict:
    """Tell the drivers. Only trips that are new or changed since they were last
    told go out; everyone else hears nothing and keeps their confirmation.
    Trips without a driver or a bus, or with one driver or bus in two places,
    stay unpublished and are returned in `left`."""
    refs = tc.refs(org_id)
    d = get_day(org_id, day)
    iss = issues(refs, d)
    now = tc.now_utc()
    stop: list = []
    changes: list = []
    ups: list = []
    gone: list = []
    notes: list = []
    told: dict = {"publish": {}, "change": {}, "cancel": {}}
    pick = set(ids) if ids is not None else None
    for r in list(d.rows.values()):
        if pick is not None and r["id"] not in pick:
            continue
        pub = r.get("pub") or {}
        was_d = pub.get("driver_id") if pub.get("status") == "planned" else None
        if r["status"] in ("cancelled", "merged"):
            if not pub or pub.get("status") != "planned":
                if r["status"] == "cancelled" and pub.get("status") != "cancelled":
                    changes.append({"id": r["id"], "set": {"pub": snapshot(r), "published_at": now.isoformat()}})
                continue
            gone.append(r)
            if was_d:
                told["cancel"].setdefault(was_d, []).append({**r, **{k: pub[k] for k in PUB_KEYS if k in pub}, "status": "planned"})
                notes.append({"driver_id": was_d, "plan_id": r["id"], "kind": "cancelled", "payload": {"reason": r.get("cancel_reason"), "was": pub}})
            changes.append({"id": r["id"], "set": {"pub": snapshot(r), "published_at": now.isoformat(), "assignment_id": None,
                                                   "sent_at": None, "seen_at": None, "confirmed_at": None, **(extra_set or {})}})
            continue
        if pub and not dirty(r):
            continue
        blocked = [i["code"] for i in iss.get(r["id"]) or [] if i["sev"] in (rules.STOP, rules.EMPTY)]
        if blocked or not r.get("route_id"):
            stop.append({"id": r["id"], "why": blocked or ["no_route"]})
            if was_d and was_d != r.get("driver_id"):       # the old driver must not go; the trip itself is now open
                gone.append(r)
                told["cancel"].setdefault(was_d, []).append({**r, "driver_id": was_d, "vehicle_id": pub.get("vehicle_id"), "depart_min": pub.get("depart_min", r["depart_min"])})
                notes.append({"driver_id": was_d, "plan_id": r["id"], "kind": "cancelled", "payload": {"was": pub}})
                changes.append({"id": r["id"], "set": {"pub": {**snapshot(r)}, "published_at": now.isoformat(), "assignment_id": None, "sent_at": None,
                                                       "seen_at": None, "confirmed_at": None, **(extra_set or {})}})
            continue
        a = _assignment(refs, d, r)
        ups.append(a)
        same_driver = was_d == r["driver_id"]
        k = "change" if same_driver else ("publish" if kind == "publish" else "change")
        told[k].setdefault(r["driver_id"], []).append(r)
        notes.append({"driver_id": r["driver_id"], "plan_id": r["id"], "kind": "changed" if same_driver else "assigned",
                      "payload": {"was": pub} if same_driver else {}})
        if was_d and not same_driver:
            told["cancel"].setdefault(was_d, []).append({**r, "driver_id": was_d, "vehicle_id": pub.get("vehicle_id"), "depart_min": pub.get("depart_min", r["depart_min"])})
            notes.append({"driver_id": was_d, "plan_id": r["id"], "kind": "cancelled", "payload": {"was": pub}})
        changes.append({"id": r["id"], "set": {"pub": snapshot(r), "published_at": now.isoformat(), "assignment_id": a["id"], "sent_at": now.isoformat(),
                                               "seen_at": None, "confirmed_at": None, **(extra_set or {})}})
    for part in tc.chunks(ups, 200):
        supabase.table("assignments").upsert(part, on_conflict="id").execute()
    if changes:
        _rpc_apply(d, changes, who, source="publish", log_it=True, note=kind)
    dead = [r["assignment_id"] for r in gone if r.get("assignment_id")]
    if dead:
        _drop_assignments(org_id, dead)
    # running trips follow their row (a driver replaced while the bus is out)
    for r in list(d.rows.values()):
        if r.get("trip_id") and r["status"] == "planned" and any(c["id"] == r["id"] for c in changes) and not r.get("ended_at"):
            supabase.table("trips").update({"driver_id": r["driver_id"], "vehicle_id": r["vehicle_id"], "route_id": r["route_id"]}) \
                .eq("id", r["trip_id"]).eq("status", "active").execute()
            import transport_engine
            transport_engine.follow(r["trip_id"], driver_id=r["driver_id"], vehicle_id=r["vehicle_id"], route_id=r["route_id"])
    first = not d.meta.get("published_at")
    only_sites = not ups and not gone and stop and all(d.rows[x["id"]].get("site_id") for x in stop)
    if first and kind == "publish" and not only_sites:       # nobody was told anything: the day is not published
        f = {"org_id": org_id, "plan_date": day.isoformat(), "published_at": now.isoformat(), "published_by": who.get("id")}
        supabase.table("tr_days").upsert(f).execute()
        d.meta.update(f)
    # one driver hears one thing: their whole day as it is now
    for did in list(told["publish"]):
        if did in told["change"]:
            told["change"][did] += told["publish"].pop(did)
    for k in ("publish", "change"):
        for did in told[k]:
            told["cancel"].pop(did, None)
            told[k][did] = [r for r in d.rows.values() if r.get("driver_id") == did and r["status"] == "planned" and r.get("pub")]
    msgs.notices(refs, day, notes)
    wa = {"active": msgs.wa_state(refs)["active"], "sent": 0, "failed": 0, "not_sent": 0, "off": True}
    cfg = tc.settings(org_id)["whatsapp"]
    for k, per in told.items():
        if not per:
            continue
        if not quiet:
            msgs.push(refs, day, list(per), k)
        if cfg.get("on_publish") and not cfg.get("only_unconfirmed"):
            got = msgs.whatsapp(refs, day, k, per, who.get("id"))
            wa = {"active": got["active"], "off": False, **{x: wa[x] + got[x] for x in ("sent", "failed", "not_sent")}}
    return {"published": len(ups), "cancelled": len(gone), "left": stop, "drivers": len(set(told["publish"]) | set(told["change"]) | set(told["cancel"])),
            "whatsapp": wa, "first": first, "revision": d.revision}


def _drop_assignments(org_id: str, ids: list) -> None:
    from routers.trips import cancel_active_trips
    for part in tc.chunks(ids, 100):
        for t in tc.rows(supabase.table("trips").select("id, assignment_id").eq("org_id", org_id).eq("status", "active").in_("assignment_id", part)):
            cancel_active_trips(org_id, assignment_id=t["assignment_id"])
            import transport_engine
            transport_engine.drop(t["id"])
        supabase.table("assignments").delete().eq("org_id", org_id).in_("id", part).execute()


# ── what drivers answer ─────────────────────────────────────────────────────
def answer(org_id: str, driver_id: str, kind: str, ids: list, at: datetime, extra: Optional[dict] = None) -> int:
    """seen / confirmed / problem, from the driver app. Repeated answers change nothing."""
    done = 0
    todo: dict = {}
    for r in tc.rows(supabase.table("tr_trips").select("id, plan_date, driver_id, seen_at, confirmed_at, problem, pub").eq("org_id", org_id)
                     .eq("driver_id", driver_id).in_("id", ids[:60])):
        if not r.get("pub") or (r["pub"] or {}).get("driver_id") != driver_id:
            continue
        s: dict = {}
        if kind in ("seen", "confirmed") and not r.get("seen_at"):
            s["seen_at"] = at.isoformat()
        if kind == "confirmed" and not r.get("confirmed_at"):
            s["confirmed_at"] = at.isoformat()
        if kind == "problem" and not ((r.get("problem") or {}).get("at") and not (r["problem"] or {}).get("resolved_at")):
            s["problem"] = {**(extra or {}), "at": at.isoformat(), "driver_id": driver_id}
            s["seen_at"] = r.get("seen_at") or at.isoformat()
        if s:
            todo.setdefault(r["plan_date"], []).append({"id": r["id"], "set": s})
    who = {"id": driver_id, "name": None}
    for day, ch in todo.items():
        _rpc_apply(get_day(org_id, date.fromisoformat(day)), ch, who, source="driver", note=kind, log_it=kind == "problem")
        done += len(ch)
    return done


def set_fields(org_id: str, day: date, changes: list, *, who: Optional[dict] = None, source: str = "system", log_it: bool = False,
               note: Optional[str] = None) -> dict:
    """The system's own writes (trip started, outcome …). changes: [{id, set}]"""
    return _rpc_apply(get_day(org_id, day), changes, who or {"id": None, "name": None}, source=source, log_it=log_it, note=note)


# ── the nightly helper ──────────────────────────────────────────────────────
def prepare_ahead() -> None:
    """Tomorrow's plan is waiting before anyone opens it (from settings.prepare_hour)."""
    import module_orgs
    import transport_sheet
    local = tc.now_utc().astimezone(tc.LOCAL_TZ)
    try:
        transport_sheet.forget_names(local.date() - timedelta(days=1))
    except Exception as exc:
        log.warning("names of old sheets: %s", str(exc)[:200])
    for org in module_orgs.transport_ids():
        try:
            prepare(org, local.date())
            if local.hour >= int(tc.settings(org).get("prepare_hour") or 12):
                prepare(org, local.date() + timedelta(days=1))
        except Exception as exc:
            log.warning("prepare %s failed: %s", org, str(exc)[:200])
