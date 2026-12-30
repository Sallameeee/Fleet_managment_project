"""TRANSPORT MODULE — one trip, from the plan to its last minute.

The same answer for a running and a finished trip, whatever tracked it: the
stops against the plan, the speed second by second against the road's limit,
where the bus stood without a reason, where the signal was lost, and one
timeline with everything that happened and who did it. A trip carried by another
line (a merge) shows that line's visit to its stops.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Optional

import transport_core as tc
import transport_cover as cover
import transport_engine as eng
import transport_plan as tp
from database import supabase

MAX_PTS = 2200
GAP_S = 150
_done: "OrderedDict[str, tuple]" = OrderedDict()
_lock = threading.Lock()


def _apart(plan: Optional[datetime], real: Optional[datetime]) -> Optional[int]:
    """Early or late, in whole minutes of the two times as they are shown (2:18 and 2:25 are 7 apart)."""
    return (int(real.timestamp() // 60) - int(plan.timestamp() // 60)) * 60 if plan and real else None


def code(no) -> Optional[str]:
    return f"TR-{no}" if no else None


def _live(trip: dict, row: dict) -> Optional[eng.Live]:
    lv = eng.by_row(row["id"])
    if lv is not None:
        return lv
    with _lock:
        hit = _done.get(trip["id"])
        if hit and hit[0] == trip.get("ended_at"):
            _done.move_to_end(trip["id"])
            return hit[1]
    got = tc.rows(supabase.table("tr_tracks").select("data, t0").eq("trip_id", trip["id"]).limit(1))
    if not got:
        return None
    lv = eng.Live(trip, row, light=True)
    eng._load_points(lv, got[0])
    with eng._lock:
        eng._visits[:] = [z for z in eng._visits if z["trip_id"] != trip["id"]]
    end = eng._dt(trip.get("ended_at")) or lv.last
    if end and lv.stops:
        lv._stood(end)
        lv.state, ds = eng.sp.finalize(lv.state, lv.stops, end.isoformat(), lv.cfg)
        lv.light = True
        lv._keep(ds)
        with eng._lock:
            eng._visits[:] = [z for z in eng._visits if z["trip_id"] != trip["id"]]
    lv.ended = True
    with _lock:
        _done[trip["id"]] = (trip.get("ended_at"), lv)
        while len(_done) > 60:
            _done.popitem(last=False)
    return lv


def _iso(v) -> Optional[str]:
    return v.isoformat() if isinstance(v, datetime) else v


def track(lv: eng.Live) -> dict:
    """{t (s from t0), lat, lng, kmh, limit}: every shape kept, never more than MAX_PTS."""
    lim = lv.limiter()
    if lim is not None:
        lim.reset()
    rows = []
    for x in lv.pts:
        v = round(x[3] * 3.6, 1)
        li = name = None
        if lim is not None:
            p = {"lat": x[1], "lng": x[2], "speed": x[3], "heading": x[4], "accuracy": 8.0, "recorded_dt": lv.t0 + timedelta(seconds=x[0])}
            try:
                li = lim(p)
                name = (lim.info.get(p["recorded_dt"]) or {}).get("name")
            except Exception:
                li = None
        rows.append((round(x[0]), round(x[1], 5), round(x[2], 5), v, round(li) if li else None, name))
    if len(rows) > MAX_PTS:
        k = -(-len(rows) // MAX_PTS)
        keep = set(range(0, len(rows), k)) | {len(rows) - 1}
        for i in range(0, len(rows), k):
            keep.add(max(range(i, min(len(rows), i + k)), key=lambda j: rows[j][3]))
        rows = [rows[i] for i in sorted(keep)]
    return {"t0": lv.t0.isoformat(), "t": [r[0] for r in rows], "lat": [r[1] for r in rows], "lng": [r[2] for r in rows], "kmh": [r[3] for r in rows], "limit": [r[4] for r in rows],
            "_road": [r[5] for r in rows]}


def _road_at(tr: dict, sec: float) -> Optional[str]:
    if not tr["t"]:
        return None
    i = min(range(len(tr["t"])), key=lambda j: abs(tr["t"][j] - sec))
    return tr["_road"][i]


def detail(user: dict, plan_id: str, with_track: bool = True) -> dict:
    org_id = user["org_id"]
    got = tc.rows(supabase.table("tr_trips").select("*").eq("org_id", org_id).eq("id", plan_id).limit(1))
    tc.need(got, 404, "This trip does not exist.")
    r = got[0]
    day = date.fromisoformat(r["plan_date"])
    eng.load_org(org_id)
    refs = tc.refs(org_id)
    now = tc.now_utc()
    trip = tc.rows(supabase.table("trips").select("*").eq("org_id", org_id).eq("id", r["trip_id"]).limit(1)) if r.get("trip_id") else []
    trip = trip[0] if trip else None
    lv = _live(trip, r) if trip else None
    c = r.get("cover") or {}
    merges = tc.rows(supabase.table("tr_merges").select("*").eq("org_id", org_id).eq("plan_date", r["plan_date"]))
    mine = next((m for m in merges if m["id"] in (r.get("merge_id"), c.get("merge_id"))), None)
    added = {s["id"]: m for m in ([mine] if mine and c.get("kind") == "helper" else []) for h in m["helpers"] if h["plan_id"] == r["id"] for s in h["stops"]}

    # stops
    stops = []
    src = lv.stops if lv else [{**s, "arrival_time": None} for s in cover._stops(refs, r["route_id"])] if r.get("route_id") else []
    for i, s in enumerate(src):
        v = (lv.visits.get(s["id"]) or {}) if lv else {}
        plan = lv.planned.get(s["id"]) if lv else tc.at(day, r["depart_min"] + (s.get("at_min") or 0))
        arr, dep = eng._dt(v.get("arrival_time")), eng._dt(v.get("departure_time"))
        ref = (dep or arr) if i == 0 else arr
        stops.append({"id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"], "planned": _iso(plan), "arrived": _iso(arr), "left": _iso(dep),
                      "delta_s": _apart(plan, ref), "stood_s": round((dep - arr).total_seconds()) if arr and dep else None,
                      "status": v.get("status") or ("next" if lv and not lv.ended and lv.state.get("k") == i else None), "added": s["id"] in added})
    if r["status"] == "merged" and mine:                     # carried by another line: when that bus was at these stops
        for h in mine["helpers"]:
            hr = tc.rows(supabase.table("tr_trips").select("id, trip_id, line_id, plan_date").eq("id", h["plan_id"]).limit(1))
            ht = tc.rows(supabase.table("trips").select("*").eq("id", hr[0]["trip_id"]).limit(1)) if hr and hr[0].get("trip_id") else []
            hl = _live(ht[0], tc.rows(supabase.table("tr_trips").select("*").eq("id", h["plan_id"]).limit(1))[0]) if ht else None
            for s in h["stops"]:
                me = next((x for x in stops if x["name"] == s["name"] and abs(x["lat"] - s["lat"]) < 1e-4), None)
                if me is None:
                    continue
                v = (hl.visits.get(s["id"]) or {}) if hl else {}
                arr, dep = eng._dt(v.get("arrival_time")), eng._dt(v.get("departure_time"))
                plan = eng._dt(me["planned"])
                me.update(by=h["plan_id"], expected=_iso(tc.at(day, s["new"])), arrived=_iso(arr), left=_iso(dep), status=v.get("status"),
                          delta_s=_apart(plan, arr), stood_s=round((dep - arr).total_seconds()) if arr and dep else None)

    out = {"trip": {**tp.row_out(r), "outcome": r.get("outcome"), "facts": r.get("facts"), "started_at": r.get("started_at"), "ended_at": r.get("ended_at"), "cover": r.get("cover"),
                    "code": code((trip or {}).get("trip_no")), "plan_date": r["plan_date"], "trip_id": r.get("trip_id"), "published_at": r.get("published_at"), "source_gps": lv.source if lv else None},
           "now": now.isoformat(), "running": bool(trip and trip["status"] == "active"), "stops": stops, "live": lv.view(now) if lv and not lv.ended else None}
    if not _money(user):
        out["trip"]["price"] = None
    if mine:
        out["merge"] = {"id": mine["id"], "status": mine["status"], "plan_id": mine["plan_id"], "helpers": mine["helpers"], "by": mine["created_by_name"], "at": mine["created_at"],
                        "can_undo": mine["status"] == "active" and cover.can_undo(tp.get_day(org_id, day), mine)}
    route = eng.road_of(org_id, r["route_id"]) if r.get("route_id") else None
    out["route"] = [[round(p[0], 5), round(p[1], 5)] for p in (route[3] or [])] if route else []
    if lv and lv.pts:
        tr = track(lv)
        for kind in ("speeding", "offs"):
            for e in getattr(lv, kind).values():
                e.setdefault("road", _road_at(tr, (eng._dt(e.get("peak_at") or e["at"]) - lv.t0).total_seconds()))
        out["speeding"] = sorted(({**e} for e in lv.speeding.values() if e["s"] >= 5), key=lambda e: e["at"])
        out["off_route"] = sorted(({**e} for e in lv.offs.values() if e["s"] >= 60), key=lambda e: e["at"])
        out["stands"] = [{**s, "road": _road_at(tr, (eng._dt(s["at"]) - lv.t0).total_seconds())} for s in lv.stands]
        gaps = [(a, b) for a, b in zip(lv.pts, lv.pts[1:]) if b[0] - a[0] > GAP_S]
        out["gaps"] = [{"at": (lv.t0 + timedelta(seconds=a[0])).isoformat(), "s": round(b[0] - a[0])} for a, b in gaps]
        out["totals"] = _totals(lv, trip, now)
        tr.pop("_road")
        out["track"] = tr if with_track else None
        out["has_limits"] = any(x is not None for x in tr["limit"])
    else:
        out.update(speeding=[], off_route=[], stands=[], gaps=[], totals=None, track=None, has_limits=False)
    out["timeline"] = _timeline(refs, r, out, day)
    out["near"] = _near(org_id, r)
    return out


def _money(u: dict) -> bool:
    return u.get("role") in tc.ADMINS


def _totals(lv: eng.Live, trip: dict, now: datetime) -> dict:
    km = sum(eng.dist_m(a[1], a[2], b[1], b[2]) for a, b in zip(lv.pts, lv.pts[1:]) if b[0] - a[0] <= GAP_S) / 1000
    moving = sum(b[0] - a[0] for a, b in zip(lv.pts, lv.pts[1:]) if b[0] - a[0] <= 30 and (b[3] or 0) > 0.8)
    end = eng._dt(trip.get("ended_at")) or now
    i = max(range(len(lv.pts)), key=lambda j: lv.pts[j][3])
    f = trip.get("summary") or {}
    return {"km": round(f.get("distance_km") if f.get("distance_km") and lv.ended else km, 1), "dur_s": round((end - lv.started).total_seconds()), "moving_s": round(moving),
            "top_kmh": round(lv.pts[i][3] * 3.6), "top_at": (lv.t0 + timedelta(seconds=lv.pts[i][0])).isoformat(), "avg_kmh": round(km / (moving / 3600), 0) if moving > 60 else None}


CH = {"driver_id": "driver", "vehicle_id": "bus", "depart_min": "time", "status": "status"}


def _timeline(refs: tc.Refs, r: dict, out: dict, day: date) -> list:
    ev: list = []

    def add(at, kind, **x):
        if at:
            ev.append({"at": _iso(at), "kind": kind, **{k: v for k, v in x.items() if v is not None}})
    log = tc.rows(supabase.table("tr_changes").select("at, actor_name, source, note, before, after").eq("org_id", refs.org_id).eq("plan_id", r["id"]).order("at").limit(80))
    first = [eng._dt(x) for x in (r.get("created_at"), log[0]["at"] if log else None, r.get("sent_at")) if x]
    born = next((c for c in log if c.get("before") is None), None)     # made from a sheet or by hand: that is its beginning, not a change
    add(min(first) - timedelta(seconds=1) if first else None, "planned", driver=(r.get("base") or {}).get("driver_id"), by=born and born.get("actor_name"), src=born and born["source"])
    for c in log:
        a, b = c.get("after") or {}, c.get("before") or {}
        if c is born or c["source"] in ("publish", "prepare", "system", "driver"):
            continue
        for k, w in CH.items():
            if k in a and b.get(k) != a[k]:
                if w == "status" and a[k] == "merged":
                    continue
                add(c["at"], f"change_{w}", by=c.get("actor_name"), was=b.get(k), now=a[k], src=c["source"])
    p = r.get("pub") or {}
    if r.get("sent_at") or p:
        add(r.get("sent_at") or r.get("published_at"), "sent", driver=p.get("driver_id"))
    f = r.get("facts") or {}
    if f.get("confirmed_by") == "start":
        pass
    else:
        add(r.get("seen_at"), "seen", driver=p.get("driver_id"))
        add(r.get("confirmed_at"), "confirmed", driver=p.get("driver_id"), how=f.get("confirmed_by"))
    pr = r.get("problem") or {}
    if pr.get("at"):
        add(pr["at"], "problem", problem=pr.get("kind"), note=pr.get("note"), driver=pr.get("driver_id"))
        add(pr.get("resolved_at"), "problem_done", by="driver" if pr.get("resolved_by") == "driver" else "office")
    c = r.get("cover") or {}
    if c.get("kind") in ("driver", "swap"):
        add(c.get("at"), "covered", by=c.get("by"), was=c.get("from_driver_id"), now=r.get("driver_id"), reason=c.get("reason"))
    m = out.get("merge")
    if m:
        add(m["at"], "merged" if r["id"] == m["plan_id"] else "added_stops", by=m["by"], lines=[h.get("line_id") for h in m["helpers"]] if r["id"] == m["plan_id"] else None,
            line=c.get("for_line_id"), stops=len(next((h["stops"] for h in m["helpers"] if h["plan_id"] == r["id"]), [])) or None)
        if m["status"] == "undone":
            add(m.get("undone_at"), "merge_undone")
    go = next((s for s in out["stops"][:1] if s.get("arrived") and s.get("left")), None)     # leaving is leaving the first stop
    add((go or {}).get("left") or r.get("started_at"), "started", how=f.get("started_by"), delta_s=go["delta_s"] if go else f.get("start_delay_s"))
    if f.get("driver_start"):
        add(f["driver_start"], "driver_start")
    for i, s in enumerate(out["stops"]):
        if s.get("arrived") and s["status"] in ("visited", "passed"):
            add(s["arrived"], "arrived" if s["status"] == "visited" or i == 0 else "passed", stop=s["name"], delta_s=s["delta_s"] if i else None, stood_s=s["stood_s"], first=i == 0 or None, last=i == len(out["stops"]) - 1 or None,
                lat=s["lat"], lng=s["lng"], added=s.get("added") or None)
        elif s["status"] == "skipped" and not out["running"]:
            add(s["planned"], "skipped", stop=s["name"], lat=s["lat"], lng=s["lng"])
    for e in out["speeding"]:
        add(e["at"], "speeding", s=e["s"], peak=e["peak"], limit=e["limit"], road=e.get("road"), lat=e.get("lat"), lng=e.get("lng"))
    for e in out["off_route"]:
        add(e["at"], "off_route", s=e["s"], peak=e["peak"], lat=e.get("lat"), lng=e.get("lng"))
    for e in out["stands"]:
        add(e["at"], "stand", s=e["s"], near=e.get("near"), near_m=e.get("near_m"), road=e.get("road"), lat=e["lat"], lng=e["lng"])
    for e in out["gaps"]:
        add(e["at"], "gap", s=e["s"], why=f.get("gap_cause"))
    add(r.get("ended_at"), "ended", how=f.get("ended_by"), delta_s=f.get("end_delay_s"), late=r.get("outcome") == "late" or None)
    if r.get("outcome") == "missed":
        add(tc.at(day, r["depart_min"]), "missed")
    if r["status"] == "cancelled":
        add(r.get("updated_at"), "cancelled", note=r.get("cancel_reason"))
    ev.sort(key=lambda e: e["at"].replace("Z", "+00:00"))
    return ev


def _near(org_id: str, r: dict) -> dict:
    """The same trip on the days around it."""
    if not r.get("run_id"):
        return {}
    q = lambda: supabase.table("tr_trips").select("id, plan_date").eq("org_id", org_id).eq("run_id", r["run_id"]).not_.is_("pub", "null")
    got = tc.parallel(p=lambda: tc.rows(q().lt("plan_date", r["plan_date"]).order("plan_date", desc=True).limit(1)),
                      n=lambda: tc.rows(q().gt("plan_date", r["plan_date"]).order("plan_date").limit(1)))
    return {"prev": got["p"][0] if got["p"] else None, "next": got["n"][0] if got["n"] else None}


LIST = "id, plan_date, line_id, client_id, site_id, zone_ids, shift_min, points, direction, name, depart_min, duration_min, driver_id, vehicle_id, status, outcome, cancel_reason, started_at, ended_at, facts, cover, merge_id, trip_id, expected, trips(trip_no)"


def search(org_id: str, *, d_from: date, d_to: date, client: Optional[str] = None, line: Optional[str] = None, driver: Optional[str] = None, bus: Optional[str] = None,
           state: Optional[str] = None, q: Optional[str] = None, page: int = 0, size: int = 60) -> dict:
    today = tc.today()
    minute = int(tc.minute_of(today))

    def build(sel=LIST, count=None):
        x = supabase.table("tr_trips").select(sel, count=count).eq("org_id", org_id).gte("plan_date", d_from.isoformat()).lte("plan_date", d_to.isoformat()).not_.is_("pub", "null")
        for k, v in (("client_id", client), ("line_id", line), ("driver_id", driver), ("vehicle_id", bus)):
            if v:
                x = x.eq(k, v)
        if state in ("done", "late", "missed"):
            x = x.eq("outcome", state) if state != "done" else x.in_("outcome", ["done", "late"])
        elif state == "covered":
            x = x.in_("cover->>kind", ["driver", "swap"])
        elif state == "merged":
            x = x.in_("cover->>kind", ["merged", "helper"])
        elif state == "cancelled":
            x = x.eq("status", "cancelled")
        elif state == "running":
            x = x.not_.is_("started_at", "null").is_("ended_at", "null")
        elif state == "speeding":
            x = x.gt("facts->speeding", 0)
        if d_to >= today and state in (None, "", "upcoming"):  # the history is what has left or was due; the rest only when asked for
            if state == "upcoming":
                x = x.is_("started_at", "null").is_("outcome", "null").neq("status", "cancelled").or_(f"plan_date.gt.{today},depart_min.gt.{minute}").gte("plan_date", today.isoformat())
            else:
                x = x.or_(f"plan_date.lt.{today},started_at.not.is.null,outcome.not.is.null,and(plan_date.eq.{today},depart_min.lte.{minute})")
        return x
    if q:
        s = tc.en_digits(tc.clean(q)).upper().replace(" ", "")
        no = s[3:] if s.startswith("TR-") else s[2:] if s.startswith("TR") else s
        if no.isdigit() and (s.startswith("TR") or len(no) >= 4):
            t = tc.rows(supabase.table("trips").select("id").eq("org_id", org_id).eq("trip_no", int(no)).limit(1))
            got = tc.rows(supabase.table("tr_trips").select(LIST).eq("org_id", org_id).in_("trip_id", [t[0]["id"]]).limit(5)) if t else []
            return {"rows": [_li(r) for r in got], "total": len(got), "page": 0, "size": size}
        refs = tc.refs(org_id)
        n = tc.norm(q)
        hit = lambda name: n and n in tc.norm(name)
        ln = [x["id"] for x in refs.lines.values() if hit(x["name"]) or hit(x["code"])]
        dr = [x["id"] for x in refs.drivers.values() if hit(x["name"])]
        bs = [x["id"] for x in refs.vehicles.values() if tc.en_digits(q).strip() == str(x["no"]) or hit(x.get("plate") or "")]
        cl = [x["id"] for x in refs.clients.values() if hit(x["name"])]
        st = [x["id"] for x in refs.sites.values() if hit(x["name"])]
        zn = [x["id"] for x in refs.zones.values() if hit(x["name"])]
        parts = [f"{k}.in.({','.join(v[:80])})" for k, v in (("line_id", ln), ("driver_id", dr), ("vehicle_id", bs), ("client_id", cl), ("site_id", st)) if v] + [f'zone_ids.cs.["{z}"]' for z in zn[:20]]
        if not parts:
            return {"rows": [], "total": 0, "page": 0, "size": size}
        base = build
        build = lambda sel=LIST, count=None: base(sel, count).or_(",".join(parts))
    res = build(LIST, "exact").order("plan_date", desc=True).order("depart_min", desc=True).order("id").range(page * size, page * size + size - 1).execute()
    return {"rows": [_li(r) for r in res.data or []], "total": res.count or 0, "page": page, "size": size}


def _li(r: dict) -> dict:
    t = r.pop("trips", None) or {}
    r["code"] = code(t.get("trip_no"))
    f = r.pop("facts", None) or {}
    r["delay_s"], r["km"], r["speeding"], r["top"] = f.get("delay_s"), f.get("km"), f.get("speeding"), f.get("top")
    return r
