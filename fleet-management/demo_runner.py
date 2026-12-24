"""DEMO RUNNER — runs the virtual phones on the server (demo organisations only).

A worker thread claims due rows of demo_runs (one lease per run, renewed every
15 s, so a redeploy hands a trip to the new container, which uploads what was
missed as a buffered batch, exactly like a phone whose server was away), builds
the drive (demo_sim) and lets a VirtualPhone (demo_phone) live through it
against this very server's public endpoints on localhost.

The daily schedule gives each demo organisation ordinary trips every morning
and afternoon on working days: ordinary assignments (created by the ordinary
endpoint's function, as the organisation's own admin) and one run per
assignment. Mostly normal trips, with a believable share of problems, drawn
from the date so the same day always has the same story.

SAFETY: every entry point checks organizations.is_demo. A run can never start
for a real organisation, and the retention only deletes demo rows.

Flags (ON unless set to 0): DEMO_SIMULATOR (everything), DEMO_SCHEDULE (the
daily trips). LIFECYCLE_SWEEP=0 also keeps the worker off (local use).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import random
import threading
import time as _time
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import demo_sim
from database import is_transient, retry_transient, supabase

log = logging.getLogger("demo")

LOCAL_TZ = ZoneInfo("Africa/Cairo")
WORKER = uuid.uuid4().hex[:12]
LEASE_S = 50
SAVE_EVERY_S = 15
POLL_S = 10
MAX_ACTIVE = 12
MAX_PER_ORG = 8
FLEET_CAP_KMH = 80.0         # the product's default fleet limit (demo organisations keep the defaults)
WAKE_BEFORE_S = 240          # the driver sits in the bus 2-4 min before the departure
LATE_SKIP_S = 40 * 60        # a scheduled run found this late is not started any more
BUFFER_MIN = 25              # assignment window = route time + this
NO_SHOW_MIN = 48
DEFAULT_RETENTION = {"pings_days": 14, "trips_days": 45, "runs_days": 45}
WORKDAYS = (6, 0, 1, 2, 3)   # Sunday .. Thursday (Python: Monday = 0)

# The daily story: scenario -> weight. About two trips in three are ordinary.
DAILY_MIX = (("normal", 66), ("speeding_mild", 8), ("network_gap", 6), ("running_late", 5), ("late_start", 4),
             ("missed_stop", 3), ("early_departure", 3), ("app_closed", 2), ("location_off", 2), ("speeding_serious", 1))
FLEET_MIX = ("normal", "speeding_mild", "network_gap", "normal")


def _flag(name: str) -> bool:
    return os.getenv(name, "1").strip().lower() not in ("0", "false", "off", "no")


def enabled() -> bool:
    return _flag("DEMO_SIMULATOR")


_available: Optional[bool] = None


def available() -> bool:
    """Migration 067 applied?"""
    global _available
    if _available:
        return True
    try:
        supabase.table("demo_runs").select("id").limit(1).execute()
        _available = True
    except Exception:  # noqa: BLE001
        _available = False
    return bool(_available)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ── demo organisations ──────────────────────────────────────────────────────
_orgs_cache: Optional[tuple] = None


def orgs(fresh: bool = False) -> list:
    global _orgs_cache
    if not fresh and _orgs_cache and _time.monotonic() - _orgs_cache[0] < 60:
        return _orgs_cache[1]
    try:
        rows = supabase.table("organizations").select("id, name, slug, module, status").eq("is_demo", True).execute().data or []
    except Exception:  # noqa: BLE001 — keep the last answer; before migration 067 there are none
        rows = _orgs_cache[1] if _orgs_cache else []
    _orgs_cache = (_time.monotonic(), rows)
    return rows


def org_ids() -> set:
    """Every demo organisation, the transport one included (kept out of the platform's numbers)."""
    return {o["id"] for o in orgs()}


def own_orgs(fresh: bool = False) -> list:
    """The ones THIS runner drives: the transport module has its own simulated day (transport_sim.py)."""
    return [o for o in orgs(fresh) if o.get("module") != "transport"]


def demo_org(org_id: Optional[str]) -> Optional[dict]:
    if not org_id:
        return None
    return next((o for o in orgs() if o["id"] == org_id), None) or next((o for o in orgs(True) if o["id"] == org_id), None)


def settings(org_id: str) -> dict:
    rows = supabase.table("demo_settings").select("*").eq("org_id", org_id).limit(1).execute().data
    return rows[0] if rows else {}


_secret: Optional[str] = None


def driver_password(org_id: str, username: str) -> str:
    """The virtual driver's password, derived so it is stored nowhere."""
    global _secret
    if _secret is None:
        _secret = supabase.table("demo_keys").select("secret").eq("id", 1).limit(1).execute().data[0]["secret"]
    return "D" + hmac.new(_secret.encode(), f"{org_id}:{username}".encode(), hashlib.sha256).hexdigest()[:22] + "x9"


def _owner(org_id: str) -> dict:
    rows = supabase.table("profiles").select("*").eq("org_id", org_id).eq("role", "owner").eq("is_active", True).order("created_at").limit(1).execute().data
    if not rows:
        raise RuntimeError("the demo organisation has no admin")
    return rows[0]


# ── the drive for a route ───────────────────────────────────────────────────
def _hm(v) -> Optional[int]:
    try:
        h, m = str(v).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:  # noqa: BLE001
        return None


class LimitsUnread(Exception):
    """The route's limit profile could not be read. Driving without it would mean
    80 km/h through 40 and 60 zones (seen live on 2026-12-10: TR-1004 at 62 km/h
    in a 40 street during a database outage), so the drive waits instead."""


def limits_on(route_id: str, coords: list) -> list:
    """The road limits in force along the line, from the same stored profile the
    speeding engine reads ([] only while the route has no profile yet)."""
    import speed_limits as SL
    import speed_profile
    try:
        row = retry_transient(lambda: speed_profile._db().table(speed_profile.TABLE)
                              .select("route_id, status, segments").eq("route_id", route_id).limit(1).execute().data, tries=4)
    except Exception as exc:  # noqa: BLE001
        raise LimitsUnread(f"limit profile of {route_id}: {str(exc)[:120]}") from exc
    row = row[0] if row else None
    if row and row.get("segments"):
        cap = {"kmh": FLEET_CAP_KMH, "src": "default", "fleet": FLEET_CAP_KMH}
        return SL.compose(row["segments"], SL.Line(coords).length, [], cap, grace=False)
    return []


def facts_patiently(route_id: str, wait_s: float = 180.0) -> dict:
    """route_facts, waiting out a passing database outage (a plan is never made
    from half-read facts)."""
    until = _time.monotonic() + wait_s
    while True:
        try:
            return route_facts(route_id)
        except Exception as exc:  # noqa: BLE001
            if not (isinstance(exc, LimitsUnread) or is_transient(exc)) or _time.monotonic() > until:
                raise
            log.info("demo facts %s: %s; trying again", route_id, str(exc)[:120])
            _time.sleep(8.0)


def route_facts(route_id: str) -> dict:
    """Everything the drive needs about a route (line, stops with offsets in
    seconds from the departure, limits in force)."""
    r = supabase.table("routes").select("id, org_id, name, geometry, start_time, est_minutes, total_km").eq("id", route_id).limit(1).execute().data[0]
    stops = (supabase.table("route_stops").select("id, name, lat, lng, stop_order, arrival_time, dwell_minutes")
             .eq("route_id", route_id).order("stop_order").execute().data) or []
    coords = (r.get("geometry") or {}).get("coordinates") or []
    base = _hm(r.get("start_time"))
    out = []
    for k, s in enumerate(stops):
        at = _hm(s.get("arrival_time"))
        off = 0 if k == 0 else (None if at is None or base is None else (at - base) % (24 * 60) * 60)
        out.append({"id": s["id"], "name": s["name"], "lat": float(s["lat"]), "lng": float(s["lng"]), "at": off,
                    "dwell_s": (s.get("dwell_minutes") or 0) * 60})
    return {"route": r, "coords": coords, "stops": out, "eff": limits_on(route_id, coords), "cap": FLEET_CAP_KMH,
            "minutes": max([s["at"] or 0 for s in out] + [int(r.get("est_minutes") or 30) * 60]) // 60}


def build_plan(facts: dict, scenario: str, seed: int, meta: dict, start_rel: Optional[float] = None) -> dict:
    inc, late = demo_sim.SCENARIOS[scenario]
    rnd = random.Random(seed ^ 0xA11)
    if start_rel is None:
        start_rel = (late * 60 + rnd.randint(-20, 40)) if late else -rnd.randint(95, 170)
    plan = demo_sim.drive(facts["coords"], facts["stops"], facts["eff"], seed=seed, start_rel=start_rel, incidents=inc,
                          meta=meta, cap_kmh=facts["cap"], tail_s=1000.0)
    plan["scenario"] = scenario
    return plan


# ── starting a run ──────────────────────────────────────────────────────────
class LaunchError(Exception):
    """Told to the person on the demo page. (code for the translation, English)"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _crew(org: dict, start: datetime, end: datetime, meta: dict) -> tuple:
    """A free driver, bus (and bus driver in School) for this time, the route's
    own crew first."""
    oid = org["id"]
    s_min, e_min = start.hour * 60 + start.minute, end.hour * 60 + end.minute
    busy_d, busy_v, busy_b = set(), set(), set()
    for a in (supabase.table("assignments").select("driver_id, vehicle_id, bus_driver_id, start_time, end_time")
              .eq("org_id", oid).eq("trip_date", start.date().isoformat()).execute().data) or []:
        a0, a1 = _hm(a.get("start_time")), _hm(a.get("end_time"))
        if a0 is None or a1 is None or (s_min < a1 and a0 < e_min):
            busy_d.add(a["driver_id"])
            busy_v.add(a["vehicle_id"])
            busy_b.add(a.get("bus_driver_id"))
    if start.date() == _now().astimezone(LOCAL_TZ).date():
        for t in supabase.table("trips").select("driver_id, vehicle_id").eq("org_id", oid).eq("status", "active").execute().data or []:
            busy_d.add(t["driver_id"])
            busy_v.add(t["vehicle_id"])
    crew = (meta or {}).get("crew") or {}
    drivers = [d["id"] for d in supabase.table("profiles").select("id, username").eq("org_id", oid).eq("role", "driver").eq("is_active", True).order("username").execute().data or []]
    vehicles = [v["id"] for v in supabase.table("vehicles").select("id, bus_number").eq("org_id", oid).eq("is_active", True).order("bus_number").execute().data or []]

    def pick(want, pool, busy):
        if want in pool and want not in busy:
            return want
        free = [x for x in pool if x not in busy]
        return free[-1] if free else None
    d, v = pick(crew.get("driver_id"), drivers, busy_d), pick(crew.get("vehicle_id"), vehicles, busy_v)
    if not d or not v:
        raise LaunchError("no_crew", "Every demo driver or bus is busy at this time. Wait for a trip to end, or stop one.")
    b = None
    if org.get("module") == "school":
        pool = [x["id"] for x in supabase.table("bus_drivers").select("id, name").eq("org_id", oid).order("name").execute().data or []]
        b = pick(crew.get("bus_driver_id"), pool, busy_b)
    return d, v, b


def _assign(org: dict, route_id: str, start: datetime, minutes: int, meta: dict) -> dict:
    """An ordinary assignment, through the ordinary endpoint's own function."""
    from routers import assignments as A
    local = start.astimezone(LOCAL_TZ)
    end = local + timedelta(minutes=minutes)
    if end.date() != local.date():
        end = local.replace(hour=23, minute=59)
    d, v, b = _crew(org, local, end, meta)
    body = A.AssignmentCreate(driver_id=d, route_id=route_id, vehicle_id=v, trip_date=local.date(), shift_label=_shift(org, meta),
                              start_time=time(local.hour, local.minute), end_time=time(end.hour, end.minute), bus_driver_id=b)
    from fastapi import HTTPException
    try:
        return A.create_assignment(body, current_user=_owner(org["id"]))
    except HTTPException as exc:
        if exc.status_code == 409:   # the ordinary overlap rule: someone of this crew is taken then
            raise LaunchError("no_crew", "Every demo driver or bus is busy at this time. Wait for a trip to end, or stop one.") from exc
        raise


def release_crew(assignment_id: Optional[str], at: Optional[datetime] = None) -> None:
    """The trip is over: its assignment ends now (as the dispatcher's record
    would say), so the crew can take the next demo trip at once instead of
    waiting for the planned window's end (the overlap rule then holds)."""
    if not assignment_id:
        return
    try:
        a = supabase.table("assignments").select("id, org_id, start_time, end_time").eq("id", assignment_id).limit(1).execute().data
        if not a or not demo_org(a[0]["org_id"]):
            return
        local = (at or _now()).astimezone(LOCAL_TZ) + timedelta(minutes=1)
        a0, a1, now_m = _hm(a[0].get("start_time")), _hm(a[0].get("end_time")), local.hour * 60 + local.minute
        if a0 is None or a1 is None or not (a0 < now_m < a1):
            return
        supabase.table("assignments").update({"end_time": time(local.hour, local.minute).isoformat()}).eq("id", assignment_id).execute()
    except Exception as exc:  # noqa: BLE001
        log.info("demo crew release %s: %s", assignment_id, str(exc)[:120])


def _shift(org: dict, meta: dict) -> str:
    out = (meta or {}).get("direction") == "out"
    if org.get("module") == "school":
        return "مسائي" if out else "صباحي"
    return "عودة" if out else "ذهاب"


def open_runs(org_id: str) -> list:
    """Runs on the road now, or started by hand and about to leave (the daily
    plan's future trips are not counted)."""
    rows = (supabase.table("demo_runs").select("id, org_id, scenario, source, status, route_id, scheduled_start, due_at, trip_id")
            .eq("org_id", org_id).in_("status", ["queued", "running"]).execute().data) or []
    return [r for r in rows if r["status"] == "running" or r["source"] != "schedule"]


def _suits(scenario: str, meta: dict) -> bool:
    inc = demo_sim.SCENARIOS[scenario][0]
    if "detour" in inc:
        return bool(meta.get("detour"))
    if "speed_cap" in inc or "speed_serious" in inc:
        return bool(meta.get("fast_road"))
    if "skip" in inc or "early" in inc:
        return (meta.get("stops") or 0) >= 5
    return True


def launch(org_id: str, scenario: str, route_id: Optional[str] = None, *, by: str = "", source: str = "manual", delay_min: int = 0) -> dict:
    """Start a scenario now. Returns the demo_runs row."""
    org = demo_org(org_id)
    if not org:
        raise LaunchError("not_demo", "This is not a demo organisation.")
    if not enabled():
        raise LaunchError("off", "The demo simulator is switched off (DEMO_SIMULATOR=0).")
    if scenario not in demo_sim.SCENARIOS:
        raise LaunchError("scenario", "Unknown scenario.")
    live = open_runs(org_id)
    if len(live) >= MAX_PER_ORG:
        raise LaunchError("full", f"{MAX_PER_ORG} demo trips are already running here. Stop one first.")
    # the server drives at most MAX_ACTIVE at once (both organisations, the
    # daily plan's next hour included); one more would wait and then show as a
    # late start (seen live on 2026-12-10: a School detour "started 13 min late")
    soon = _now() + timedelta(minutes=60)
    busy = [r for r in (supabase.table("demo_runs").select("status, source, scheduled_start").in_("status", ["queued", "running"])
                        .execute().data or [])
            if r["status"] == "running" or r["source"] != "schedule" or _dt(r["scheduled_start"]) <= soon]
    if len(busy) >= MAX_ACTIVE:
        raise LaunchError("full", f"{MAX_ACTIVE} demo trips are already running on the server. Stop one first.")
    routes = {r["id"] for r in supabase.table("routes").select("id").eq("org_id", org_id).execute().data or []}
    metas = settings(org_id).get("routes") or {}
    if route_id and route_id not in routes:
        raise LaunchError("route", "That route is not in this demo organisation.")
    if not route_id:
        used = {r["route_id"] for r in live}
        good = [rid for rid in routes if rid in metas and _suits(scenario, metas[rid])] or [rid for rid in routes if rid in metas]
        if not good:
            raise LaunchError("route", "This demo organisation has no prepared route.")
        # the demo rider's own line first, so the parent / student screen shows it
        route_id = min(good, key=lambda rid: (rid in used, metas[rid].get("rank", 99)))
    meta = metas.get(route_id) or {}
    if "detour" in demo_sim.SCENARIOS[scenario][0] and not meta.get("detour"):
        raise LaunchError("detour", "This route has no detour road prepared. Pick another route.")
    try:
        facts = route_facts(route_id)
    except Exception as exc:  # noqa: BLE001
        if not (isinstance(exc, LimitsUnread) or is_transient(exc)):
            raise
        raise LaunchError("db", "The database did not answer just now. Try again in a minute.") from exc
    if len(facts["coords"]) < 2 or len(facts["stops"]) < 2:
        raise LaunchError("route", "This route has no line or stops to drive on.")
    late = demo_sim.SCENARIOS[scenario][1]
    leave = _now() + timedelta(minutes=delay_min)
    start = leave.replace(second=0, microsecond=0)
    if scenario == "no_show" or (late or 0) > 8:
        start -= timedelta(minutes=8)              # it was already due: the demo does not wait for the delay
    elif late:
        start -= timedelta(minutes=max(0, late - 2))
    else:
        start += timedelta(minutes=3)              # an ordinary trip: the driver waits 2-3 min at the first stop
    window = NO_SHOW_MIN + 15 if scenario == "no_show" else facts["minutes"] + (late or 0) + BUFFER_MIN
    a = _assign(org, route_id, start, window, meta)
    row = {"org_id": org_id, "scenario": scenario, "source": source, "route_id": route_id, "driver_id": a["driver_id"],
           "vehicle_id": a["vehicle_id"], "assignment_id": a["id"], "scheduled_start": start.isoformat(),
           "due_at": leave.isoformat(), "created_by": by[:120] or None,
           "params": {"seed": random.randrange(1, 1 << 30), "end_mode": "driver" if scenario in ("early_departure", "breakdown") else "auto"}}
    out = supabase.table("demo_runs").insert(row).execute().data[0]
    wake()
    return out


def launch_fleet(org_id: str, *, by: str = "") -> list:
    """A small fleet at once: four buses on different routes, two with a story."""
    if not demo_org(org_id):
        raise LaunchError("not_demo", "This is not a demo organisation.")
    metas = settings(org_id).get("routes") or {}
    used = {r["route_id"] for r in open_runs(org_id)}
    routes = sorted((rid for rid in metas if rid not in used), key=lambda rid: metas[rid].get("rank", 99))
    out, err = [], None
    for k, rid in enumerate(routes[: len(FLEET_MIX)]):
        try:
            out.append(launch(org_id, FLEET_MIX[k], rid, by=by, source="fleet", delay_min=k))
        except LaunchError as exc:
            err = exc
    if not out:
        raise err or LaunchError("full", "Every route already has a demo trip.")
    return out


def request_stop(run: dict) -> None:
    if run["status"] == "queued":
        got = (supabase.table("demo_runs").update({"status": "stopped", "stop_requested": True, "ended_at": _now().isoformat()})
               .eq("id", run["id"]).eq("status", "queued").execute().data)
        if got:
            _drop_assignment(run)
            return
    supabase.table("demo_runs").update({"stop_requested": True}).eq("id", run["id"]).execute()


def _drop_assignment(run: dict) -> None:
    """An assignment whose trip will not run would become a false 'not started' alert."""
    if run.get("assignment_id") and not run.get("trip_id") and demo_org(run["org_id"]):
        try:
            if not supabase.table("trips").select("id").eq("assignment_id", run["assignment_id"]).limit(1).execute().data:
                supabase.table("assignments").delete().eq("id", run["assignment_id"]).eq("org_id", run["org_id"]).execute()
        except Exception as exc:  # noqa: BLE001
            log.warning("demo assignment %s: %s", run.get("assignment_id"), str(exc)[:120])


# ── one run ─────────────────────────────────────────────────────────────────
def _save(run_id: str, upd: dict) -> Optional[dict]:
    """Progress + lease. None when another worker owns the run now."""
    upd = {**upd, "lease_until": (_now() + timedelta(seconds=LEASE_S)).isoformat()}
    rows = supabase.table("demo_runs").update(upd).eq("id", run_id).eq("leased_by", WORKER).execute().data
    return rows[0] if rows else None


def _finish(run_id: str, status: str, progress: dict, error: Optional[str] = None, trip_id: Optional[str] = None) -> None:
    upd = {"status": status, "progress": progress, "ended_at": _now().isoformat(), "plan": None, "lease_until": None, "error": error}
    if trip_id:
        upd["trip_id"] = trip_id
    retry_transient(lambda: supabase.table("demo_runs").update(upd).eq("id", run_id).execute())


def base_url() -> str:
    return os.getenv("DEMO_BASE_URL") or f"http://127.0.0.1:{os.getenv('PORT', '8080')}"


def make_phone(run: dict, org: dict, plan: dict, facts: dict, *, http, clock=_time.time):
    from demo_phone import VirtualPhone
    prof = supabase.table("profiles").select("id, username").eq("id", run["driver_id"]).limit(1).execute().data[0]
    pw = driver_password(org["id"], prof["username"])

    def relogin() -> str:       # someone changed the demo driver's password in the dashboard
        supabase.auth.admin.update_user_by_id(prof["id"], {"password": pw})
        return pw
    start = _dt(run["scheduled_start"])
    params = run.get("params") or {}
    return VirtualPhone(plan, start.timestamp(), http=http, login=f"{prof['username']}@{org['slug']}", password=pw,
                        assignment_id=run["assignment_id"], vehicle_id=run["vehicle_id"], stops=facts["stops"],
                        seed=int(params.get("seed") or 1), progress=run.get("progress") or {}, end_mode=params.get("end_mode") or "auto",
                        clock=clock, relogin=relogin, school=org.get("module") == "school",
                        afternoon=start.astimezone(LOCAL_TZ).hour >= 12, route_coords=facts["coords"])


def _drive(run: dict) -> None:
    import httpx
    rid = run["id"]
    phone = None
    try:
        org = demo_org(run["org_id"])
        if not org:
            raise RuntimeError("not a demo organisation")
        if run["scenario"] == "no_show":
            return _no_show(run)
        if not run.get("assignment_id"):
            raise RuntimeError("the run has no assignment")
        facts = facts_patiently(run["route_id"])
        plan = run.get("plan")
        if not plan:
            meta = (settings(org["id"]).get("routes") or {}).get(run["route_id"]) or {}
            plan = build_plan(facts, run["scenario"], int((run.get("params") or {}).get("seed") or 1), meta)
            if retry_transient(lambda: _save(rid, {"plan": plan, "started_at": run.get("started_at") or _now().isoformat()})) is None:
                return
        with httpx.Client(base_url=base_url(), timeout=30.0, headers={"User-Agent": "fleet-demo-phone/1.0"}) as http:
            phone = make_phone(run, org, plan, facts, http=http)
            saved = -1e9
            hard_end = _dt(run["scheduled_start"]).timestamp() + plan["end_s"] + 25 * 60
            while not phone.ended:
                phone.tick()
                if _time.monotonic() - saved >= SAVE_EVERY_S:
                    saved = _time.monotonic()
                    try:
                        row = _save(rid, {"progress": phone.progress(), "trip_id": phone.trip_id})
                    except Exception as exc:  # noqa: BLE001 — a dropped connection: the phone drives on, saved next time
                        if not is_transient(exc):
                            raise
                        row = {}
                    if row is None:
                        log.info("demo run %s moved to another worker", rid)
                        return
                    if row.get("stop_requested"):
                        phone.stop()
                        _finish(rid, "stopped", phone.progress(), trip_id=phone.trip_id)
                        release_crew(run.get("assignment_id"))
                        _drop_assignment({**run, "trip_id": phone.trip_id})
                        return
                if _time.time() > hard_end:
                    raise RuntimeError("the trip did not end in time")
                _time.sleep(1.0)
            phone.drain()
        _finish(rid, "done", phone.progress(), trip_id=phone.trip_id)
        release_crew(run.get("assignment_id"))
    except Exception as exc:  # noqa: BLE001
        log.warning("demo run %s failed: %s", rid, str(exc)[:200])
        try:
            _finish(rid, "failed", phone.progress() if phone else (run.get("progress") or {}), f"{type(exc).__name__}: {str(exc)[:300]}",
                    phone.trip_id if phone else None)
            if not (phone and phone.trip_id):
                _drop_assignment(run)
        except Exception:  # noqa: BLE001
            pass
    finally:
        with _lock:
            _active.pop(rid, None)


def _no_show(run: dict) -> None:
    """Nobody drives: the assignment's time passes. The run only keeps the page honest."""
    start = _dt(run["scheduled_start"])
    until = start + timedelta(minutes=NO_SHOW_MIN)
    while _now() < until:
        row = _save(run["id"], {"progress": {"at": round((_now() - start).total_seconds())}, "started_at": run.get("started_at") or _now().isoformat()})
        if row is None:
            return
        if row.get("stop_requested"):
            _drop_assignment(run)
            return _finish(run["id"], "stopped", row.get("progress") or {})
        _time.sleep(SAVE_EVERY_S)
    _finish(run["id"], "done", {"at": NO_SHOW_MIN * 60})


# ── the worker ──────────────────────────────────────────────────────────────
_active: dict = {}
_lock = threading.Lock()
_wake = threading.Event()
_started = False
_status = {"running": False, "last_tick": None, "error": None}


def wake() -> None:
    _wake.set()


def status() -> dict:
    return {**_status, "active": len(_active), "enabled": enabled(), "schedule": _flag("DEMO_SCHEDULE")}


def _claim_due() -> None:
    now = _now()
    rows = (supabase.table("demo_runs").select("id, org_id, status, source, scheduled_start, lease_until, assignment_id, trip_id")
            .in_("status", ["queued", "running"]).lte("due_at", now.isoformat()).order("due_at").limit(40).execute().data) or []
    for r in rows:
        if len(_active) >= MAX_ACTIVE:
            return
        if r["id"] in _active or (r.get("lease_until") and _dt(r["lease_until"]) > now):
            continue
        if r["status"] == "queued" and r["source"] == "schedule" and now - _dt(r["scheduled_start"]) > timedelta(seconds=LATE_SKIP_S):
            supabase.table("demo_runs").update({"status": "failed", "ended_at": now.isoformat(), "error": "the server was away at this time"}).eq("id", r["id"]).execute()
            _drop_assignment(r)
            continue
        q = (supabase.table("demo_runs").update({"status": "running", "leased_by": WORKER, "lease_until": (now + timedelta(seconds=LEASE_S)).isoformat()})
             .eq("id", r["id"]).in_("status", ["queued", "running"]))
        q = q.eq("lease_until", r["lease_until"]) if r.get("lease_until") else q.is_("lease_until", "null")
        got = q.execute().data
        if not got:
            continue
        with _lock:
            _active[r["id"]] = True
        threading.Thread(target=_drive, args=(got[0],), name=f"demo-{r['id'][:8]}", daemon=True).start()


def _loop() -> None:
    _time.sleep(8)
    last_plan = last_prune = -1e9
    while True:
        try:
            if enabled() and available() and own_orgs():
                _claim_due()
                if _flag("DEMO_SCHEDULE") and _time.monotonic() - last_plan > 300:
                    last_plan = _time.monotonic()
                    plan_days()
                if _time.monotonic() - last_prune > 6 * 3600:
                    last_prune = _time.monotonic()
                    refresh_fast_roads()
                    prune()
            _status.update(last_tick=_now().isoformat(), error=None)
        except Exception as exc:  # noqa: BLE001 — never let the loop die
            _status["error"] = str(exc)[:160]
            log.warning("demo worker: %s", str(exc)[:200])
        _wake.wait(POLL_S if own_orgs() else 60)
        _wake.clear()


def start() -> None:
    global _started
    if _started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _started = True
    _status["running"] = True
    threading.Thread(target=_loop, name="demo-runner", daemon=True).start()


# ── the daily schedule ──────────────────────────────────────────────────────
def day_story(org_id: str, route_id: str, day: date, meta: dict) -> str:
    rnd = random.Random(f"{org_id}{route_id}{day.isoformat()}")
    x = rnd.uniform(0, sum(w for _, w in DAILY_MIX))
    for sc, w in DAILY_MIX:
        x -= w
        if x <= 0:
            return sc if _suits(sc, meta) else "normal"
    return "normal"


def _day_start(day: date, hm: int) -> datetime:
    return datetime(day.year, day.month, day.day, hm // 60, hm % 60, tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def run_id(org_id: str, route_id: str, day: date) -> str:
    """One scheduled run per organisation, route and day, whoever plans it."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"demo:{org_id}:{route_id}:{day}"))


def plan_days(ahead: int = 1) -> int:
    """Today's and the next working day's trips, once each."""
    made = 0
    now = _now()
    today = now.astimezone(LOCAL_TZ).date()
    for org in own_orgs():
        st = settings(org["id"])
        if not st or not st.get("schedule_enabled") or org.get("status") != "active":
            continue
        days = [d for d in (today + timedelta(days=k) for k in range(0, 6)) if d.weekday() in WORKDAYS][: 1 + ahead]
        metas = st.get("routes") or {}
        times = {r["id"]: r for r in supabase.table("routes").select("id, start_time, est_minutes").eq("org_id", org["id"]).execute().data or []}
        want = []
        for d in days:
            for route, meta in metas.items():
                hm = _hm((times.get(route) or {}).get("start_time"))
                if hm is None or meta.get("daily") is False:
                    continue
                start = _day_start(d, hm)
                if start >= now + timedelta(minutes=6):
                    want.append((run_id(org["id"], route, d), route, meta, d, start))
        if not want:
            continue
        have = {r["id"] for r in supabase.table("demo_runs").select("id").in_("id", [w[0] for w in want]).execute().data or []}
        for rid, route, meta, d, start in want:
            if rid in have:
                continue
            sc = day_story(org["id"], route, d, meta)
            late = demo_sim.SCENARIOS[sc][1] or 0
            seed = random.Random(rid).randrange(1, 1 << 30)
            row = {"id": rid, "org_id": org["id"], "scenario": sc, "source": "schedule", "route_id": route,
                   "scheduled_start": start.isoformat(), "due_at": (start + timedelta(seconds=late * 60 - WAKE_BEFORE_S)).isoformat(),
                   "params": {"seed": seed, "end_mode": "driver" if seed % 2 else "auto"}}
            try:
                supabase.table("demo_runs").insert(row).execute()
            except Exception:  # noqa: BLE001 — another worker planned it
                continue
            try:
                mins = int((times.get(route) or {}).get("est_minutes") or 35) + late + BUFFER_MIN
                a = _assign(org, route, start, mins, meta)
                (supabase.table("demo_runs").update({"driver_id": a["driver_id"], "vehicle_id": a["vehicle_id"], "assignment_id": a["id"]})
                 .eq("id", rid).execute())
                made += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("demo plan %s: %s", rid, str(exc)[:160])
                supabase.table("demo_runs").update({"status": "failed", "error": str(exc)[:200], "ended_at": _now().isoformat()}).eq("id", rid).execute()
    return made


def set_schedule(org_id: str, on: bool, by: str = "") -> None:
    if not demo_org(org_id):
        raise LaunchError("not_demo", "This is not a demo organisation.")
    (supabase.table("demo_settings").update({"schedule_enabled": on, "updated_at": _now().isoformat(), "updated_by": by[:120] or None})
     .eq("org_id", org_id).execute())
    if on:
        threading.Thread(target=plan_days, name="demo-plan", daemon=True).start()
        return
    for r in (supabase.table("demo_runs").select("id, org_id, status, assignment_id, trip_id").eq("org_id", org_id)
              .eq("source", "schedule").eq("status", "queued").execute().data) or []:
        # gone for good, so switching the schedule on again plans the day again
        if supabase.table("demo_runs").delete().eq("id", r["id"]).eq("status", "queued").execute().data:
            _drop_assignment(r)


def refresh_fast_roads() -> int:
    """Which routes have a road fast enough for the serious speeding scenarios,
    from the limits in force now (a route's limit profile can change after it
    was drawn: refreshed, or finished after an Overpass outage)."""
    changed = 0
    for org in orgs(True):
        st = settings(org["id"])
        metas = st.get("routes") or {}
        dirty = False
        for rid, meta in metas.items():
            try:
                f = route_facts(rid)
                if not f["eff"]:
                    continue
                fast = demo_sim.has_fast_road(f["coords"], f["stops"], f["eff"], f["cap"])
            except Exception as exc:  # noqa: BLE001
                log.warning("demo fast road %s: %s", rid, str(exc)[:120])
                continue
            if bool(meta.get("fast_road")) != fast:
                meta["fast_road"] = fast
                dirty = True
                changed += 1
        if dirty:
            supabase.table("demo_settings").update({"routes": metas}).eq("org_id", org["id"]).execute()
    return changed


# ── retention (demo organisations only) ─────────────────────────────────────
def prune() -> dict:
    """Keeps the demo small: GPS points 14 days, whole trips 45 days."""
    out = {"pings": 0, "trips": 0, "assignments": 0, "runs": 0}
    now = _now()
    for org in orgs(True):
        oid = org["id"]
        keep = {**DEFAULT_RETENTION, **(settings(oid).get("retention") or {})}
        try:
            cut = (now - timedelta(days=keep["trips_days"])).isoformat()
            for t in (supabase.table("trips").select("id").eq("org_id", oid).neq("status", "active").lt("started_at", cut).limit(200).execute().data) or []:
                # the two tables that do not follow a deleted trip by themselves
                supabase.table("attendance").delete(returning="minimal").eq("trip_id", t["id"]).execute()
                supabase.table("device_readiness").delete(returning="minimal").eq("trip_id", t["id"]).execute()
                supabase.table("trips").delete().eq("id", t["id"]).eq("org_id", oid).execute()
                out["trips"] += 1
            p1 = (now - timedelta(days=keep["pings_days"])).isoformat()
            p0 = (now - timedelta(days=keep["pings_days"] + 6)).isoformat()
            for t in (supabase.table("trips").select("id").eq("org_id", oid).neq("status", "active").lt("started_at", p1).gte("started_at", p0).execute().data) or []:
                supabase.table("location_pings").delete(returning="minimal").eq("trip_id", t["id"]).eq("org_id", oid).execute()
                supabase.table("trip_heartbeats").delete(returning="minimal").eq("trip_id", t["id"]).execute()
                out["pings"] += 1
            day = (now - timedelta(days=keep["trips_days"])).date().isoformat()
            out["assignments"] += len(supabase.table("assignments").delete().eq("org_id", oid).lt("trip_date", day).execute().data or [])
            r1 = (now - timedelta(days=keep["runs_days"])).isoformat()
            out["runs"] += len(supabase.table("demo_runs").delete().eq("org_id", oid).lt("created_at", r1).in_("status", ["done", "stopped", "failed"]).execute().data or [])
        except Exception as exc:  # noqa: BLE001
            log.warning("demo prune %s: %s", oid, str(exc)[:160])
    return out
