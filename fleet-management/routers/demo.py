"""Demo control (demo organisations only): start a scenario now, see what is
running, stop it, switch the daily trips on or off.

Who may use it
  * a platform admin (super admin): every demo organisation
  * the admin or a trip manager of a demo organisation: his own one
Everyone else, and every real organisation, gets 404: the feature does not
exist for them. See demo_runner.py for what a run does.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

import demo_runner
import demo_sim
from auth import _verify_token, bearer_scheme
from database import supabase

router = APIRouter(prefix="/demo", tags=["demo"])


def demo_actor(credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> dict:
    """{name, orgs: [the demo organisations this caller may control]}"""
    user = _verify_token(credentials)
    if not demo_runner.enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    prof = supabase.table("profiles").select("id, name, role, org_id, permissions, is_active").eq("id", user.id).limit(1).execute().data
    if prof:
        p = prof[0]
        org = demo_runner.demo_org(p.get("org_id"))
        may = p.get("role") == "owner" or (p.get("role") != "driver" and (p.get("permissions") or {}).get("manage_trips") is True)
        if org and org.get("module") != "transport" and may and p.get("is_active") is not False:
            return {"name": p.get("name") or "admin", "orgs": [org], "platform": False}
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    adm = supabase.table("super_admins").select("*").eq("id", user.id).limit(1).execute().data
    if adm and adm[0].get("is_active") is not False:
        return {"name": adm[0].get("name") or "platform", "orgs": demo_runner.own_orgs(), "platform": True}
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")


def _org(actor: dict, org_id: Optional[str]) -> dict:
    for o in actor["orgs"]:
        if o["id"] == org_id or (org_id is None and len(actor["orgs"]) == 1):
            return o
    raise HTTPException(status.HTTP_404_NOT_FOUND, "No such demo organisation.")


def _run_view(r: dict, names: dict) -> dict:
    p = r.get("progress") or {}
    st = p.get("stats") or {}
    return {
        "id": r["id"], "org_id": r["org_id"], "scenario": r["scenario"], "source": r["source"], "status": r["status"],
        "route_id": r.get("route_id"), "route_name": names.get(r.get("route_id")), "driver_name": names.get(r.get("driver_id")),
        "bus_number": names.get(r.get("vehicle_id")), "trip_id": r.get("trip_id"), "trip_number": names.get(r.get("trip_id")),
        "scheduled_start": r.get("scheduled_start"), "due_at": r.get("due_at"), "started_at": r.get("started_at"),
        "ended_at": r.get("ended_at"), "stop_requested": bool(r.get("stop_requested")), "created_by": r.get("created_by"), "error": r.get("error"),
        "phone": {"at_s": p.get("at"), "fixes": st.get("fixes"), "late_fixes": st.get("late_fixes"), "waiting": p.get("waiting"),
                  "heartbeats": st.get("heartbeats"), "end_reason": p.get("end_reason")},
    }


RUN_COLS = ("id, org_id, scenario, source, status, route_id, driver_id, vehicle_id, trip_id, scheduled_start, due_at, started_at, "
            "ended_at, stop_requested, created_by, error, progress")


@router.get("")
def overview(actor: dict = Depends(demo_actor)):
    """Each demo organisation: routes, what is running, what is next, what ran."""
    if not demo_runner.available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The demo tables are missing (migration 067).")
    now = datetime.now(timezone.utc)
    out = []
    for o in actor["orgs"]:
        st = demo_runner.settings(o["id"])
        metas = st.get("routes") or {}
        routes = supabase.table("routes").select("id, name, color, total_km, est_minutes, start_time").eq("org_id", o["id"]).execute().data or []
        live = supabase.table("demo_runs").select(RUN_COLS).eq("org_id", o["id"]).in_("status", ["queued", "running"]).order("due_at").limit(40).execute().data or []
        past = (supabase.table("demo_runs").select(RUN_COLS).eq("org_id", o["id"]).in_("status", ["done", "stopped", "failed"])
                .gte("created_at", (now - timedelta(days=7)).isoformat()).order("ended_at", desc=True).limit(15).execute().data) or []
        runs = live + past
        names = {r["id"]: r["name"] for r in routes}
        ids = lambda k: list({r[k] for r in runs if r.get(k)})  # noqa: E731
        if ids("driver_id"):
            names.update({p["id"]: p["name"] for p in supabase.table("profiles").select("id, name").in_("id", ids("driver_id")).execute().data or []})
        if ids("vehicle_id"):
            names.update({v["id"]: v["bus_number"] for v in supabase.table("vehicles").select("id, bus_number").in_("id", ids("vehicle_id")).execute().data or []})
        if ids("trip_id"):
            names.update({t["id"]: f"TR-{t['trip_no']}" if t.get("trip_no") else None for t in supabase.table("trips").select("id, trip_no").in_("id", ids("trip_id")).execute().data or []})
        out.append({
            "id": o["id"], "name": o["name"], "slug": o["slug"], "module": o.get("module") or "university",
            "schedule_enabled": bool(st.get("schedule_enabled")),
            "routes": sorted(({**r, "rank": (metas.get(r["id"]) or {}).get("rank", 99), "direction": (metas.get(r["id"]) or {}).get("direction"),
                               "scenarios": [s for s in demo_sim.SCENARIOS if r["id"] in metas and demo_runner._suits(s, metas[r["id"]])]}
                              for r in routes if r["id"] in metas), key=lambda r: r["rank"]),
            "running": [_run_view(r, names) for r in live if r["status"] == "running" or r["source"] != "schedule"],
            "next": [_run_view(r, names) for r in live if r["status"] == "queued" and r["source"] == "schedule"][:12],
            "recent": [_run_view(r, names) for r in past],
        })
    return {"now": now.isoformat(), "platform": actor["platform"], "worker": demo_runner.status(), "scenarios": list(demo_sim.SCENARIOS),
            "max_per_org": demo_runner.MAX_PER_ORG, "organizations": out}


class RunIn(BaseModel):
    org_id: Optional[str] = None
    scenario: str = Field(..., max_length=40)
    route_id: Optional[str] = None


class FleetIn(BaseModel):
    org_id: Optional[str] = None


class ScheduleIn(BaseModel):
    org_id: Optional[str] = None
    enabled: bool


def _refused(exc: demo_runner.LaunchError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, {"code": f"demo_{exc.code}", "message": str(exc)})


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def start_run(body: RunIn, actor: dict = Depends(demo_actor)):
    org = _org(actor, body.org_id)
    try:
        r = demo_runner.launch(org["id"], body.scenario, body.route_id, by=actor["name"])
    except demo_runner.LaunchError as exc:
        raise _refused(exc)
    return {"id": r["id"], "status": r["status"], "scheduled_start": r["scheduled_start"], "route_id": r["route_id"]}


@router.post("/fleet", status_code=status.HTTP_201_CREATED)
def start_fleet(body: FleetIn, actor: dict = Depends(demo_actor)):
    org = _org(actor, body.org_id)
    try:
        rows = demo_runner.launch_fleet(org["id"], by=actor["name"])
    except demo_runner.LaunchError as exc:
        raise _refused(exc)
    return {"started": len(rows), "ids": [r["id"] for r in rows]}


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str, actor: dict = Depends(demo_actor)):
    try:
        rows = supabase.table("demo_runs").select("id, org_id, status, assignment_id, trip_id").eq("id", run_id).limit(1).execute().data
    except Exception:  # noqa: BLE001 — not a uuid
        rows = []
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such demo trip.")
    _org(actor, rows[0]["org_id"])
    if rows[0]["status"] not in ("queued", "running"):
        return {"id": run_id, "status": rows[0]["status"]}
    demo_runner.request_stop(rows[0])
    return {"id": run_id, "status": "stopping"}


@router.put("/schedule")
def put_schedule(body: ScheduleIn, actor: dict = Depends(demo_actor)):
    org = _org(actor, body.org_id)
    demo_runner.set_schedule(org["id"], body.enabled, actor["name"])
    return {"org_id": org["id"], "schedule_enabled": body.enabled}
