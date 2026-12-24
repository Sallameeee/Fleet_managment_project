"""/transport — the working day: live board, covering, trips, reports, devices, and the driver's phone."""

from __future__ import annotations

import base64
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

import transport_core as tc
import transport_cover as cover
import transport_devices as dev
import transport_driver as drv
import transport_live as live
import transport_msgs as msgs
import transport_plan as tp
import transport_rating as rating
import transport_reports as rep
import transport_sim as sim
import transport_trip as trip
from routers.transport import _day, _money, packed

router = APIRouter(prefix="/transport", tags=["transport"])


def _uuid(v: str) -> str:
    import uuid
    try:
        return str(uuid.UUID(str(v)))
    except ValueError:
        raise HTTPException(404, "Not found.")


# ── the day, live ───────────────────────────────────────────────────────────
@router.get("/today")
def today(request: Request, day: Optional[str] = None, user: dict = Depends(tc.caller)):
    return packed(request, live.today(user["org_id"], _day(day) if day else None))


@router.get("/cover/{plan_id}")
def cover_options(request: Request, plan_id: str, fresh: bool = False, user: dict = Depends(tc.caller)):
    return packed(request, cover.options(user["org_id"], _uuid(plan_id), fresh=fresh))


class CoverIn(BaseModel):
    key: str = Field(..., max_length=200)
    reason: Optional[str] = Field(None, max_length=40)
    also: bool = True                                        # the absent driver's other trips today, when the same person can do them


@router.post("/cover/{plan_id}")
def cover_apply(plan_id: str, body: CoverIn, user: dict = Depends(tc.editor)):
    try:
        return cover.apply(user["org_id"], _uuid(plan_id), body.key, tc.actor(user), body.reason, body.also)
    except tp.Conflict:
        raise tc.bad("غيّر زميلك هذا الخط قبل لحظة. راجع الحلول من جديد.", "A colleague changed this line a moment ago. Look at the options again.", 409)


@router.post("/merges/{mid}/undo")
def merge_undo(mid: str, user: dict = Depends(tc.editor)):
    return cover.undo(user["org_id"], _uuid(mid), tc.actor(user))


# ── trips ───────────────────────────────────────────────────────────────────
@router.get("/trips")
def trips(request: Request, start: Optional[str] = None, end: Optional[str] = None, client: Optional[str] = None, line: Optional[str] = None, driver: Optional[str] = None, bus: Optional[str] = None,
          state: Optional[str] = None, q: Optional[str] = None, page: int = 0, user: dict = Depends(tc.caller)):
    b = _day(end) if end else tc.today()
    a = _day(start) if start else b - timedelta(days=6)
    return packed(request, trip.search(user["org_id"], d_from=a, d_to=b, client=client and _uuid(client), line=line and _uuid(line), driver=driver and _uuid(driver), bus=bus and _uuid(bus), state=state,
                                       q=(q or "")[:80] or None, page=max(0, min(page, 2000))))


@router.get("/trips/{plan_id}")
def trip_detail(request: Request, plan_id: str, track: bool = True, user: dict = Depends(tc.caller)):
    return packed(request, trip.detail(user, _uuid(plan_id), track))


# ── ratings and reports ─────────────────────────────────────────────────────
def _span(start: Optional[str], end: Optional[str]) -> tuple:
    b = _day(end) if end else tc.today()
    a = _day(start) if start else b.replace(day=1)
    tc.need(a <= b and (b - a).days <= 370, 400, "Choose a shorter period.")
    return a, b


@router.get("/ratings")
def ratings(request: Request, user: dict = Depends(tc.caller)):
    return packed(request, {"drivers": rating.board(user["org_id"]), "min_trips": rating.MIN_TRIPS, "weights": rating.PARTS})


@router.get("/reports/overview")
def overview(request: Request, start: Optional[str] = None, end: Optional[str] = None, user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return packed(request, rep.overview(user["org_id"], a, b, _money(user)))


@router.get("/reports/client/{cid}")
def client_report(request: Request, cid: str, start: Optional[str] = None, end: Optional[str] = None, user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return packed(request, rep.client_report(user["org_id"], _uuid(cid), a, b, _money(user)))


@router.get("/reports/drivers")
def drivers_report(request: Request, start: Optional[str] = None, end: Optional[str] = None, user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return packed(request, {"from": a.isoformat(), "to": b.isoformat(), "rows": rep.drivers_report(user["org_id"], a, b)})


@router.get("/reports/driver/{did}")
def driver_report(request: Request, did: str, start: Optional[str] = None, end: Optional[str] = None, user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return packed(request, rep.driver_report(user["org_id"], _uuid(did), a, b))


def _file(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{name}"', "Access-Control-Expose-Headers": "Content-Disposition"})


@router.get("/reports/client/{cid}/file")
def client_file(cid: str, start: Optional[str] = None, end: Optional[str] = None, lang: str = "ar", user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return _file(*rep.client_file(user["org_id"], _uuid(cid), a, b, "en" if lang == "en" else "ar", _money(user)))


@router.get("/reports/drivers/file")
def drivers_file(start: Optional[str] = None, end: Optional[str] = None, lang: str = "ar", user: dict = Depends(tc.caller)):
    a, b = _span(start, end)
    return _file(*rep.drivers_file(user["org_id"], a, b, "en" if lang == "en" else "ar"))


# ── GPS devices ─────────────────────────────────────────────────────────────
@router.post("/ingest", summary="Positions from GPS devices", description="""Send positions of GPS devices.

**Key:** `Authorization: Bearer rmt_…` (made in Settings → Bus tracking devices).

**Body (generic format):** up to 1000 positions.
```json
{"positions": [{"device": "860000000000001", "at": "2026-12-26T05:41:07Z", "lat": 30.0444, "lng": 31.2357, "speed_kmh": 42.5, "heading": 180}]}
```
`at` may also be a Unix time in seconds or milliseconds. `speed_kmh` and `heading` are optional.
A device not linked to a bus yet is remembered and shown in Settings. Positions sent twice are ignored.""")
async def ingest(request: Request, authorization: Optional[str] = Header(None), x_api_key: Optional[str] = Header(None)):
    from starlette.concurrency import run_in_threadpool
    raw = await request.body()
    if len(raw) > 2_000_000:
        raise HTTPException(413, "Too large.")
    key = x_api_key or (authorization[7:].strip() if (authorization or "").lower().startswith("bearer ") else None)
    try:
        import json
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "The body is not JSON.")
    return await run_in_threadpool(dev.ingest, key, body)


@router.get("/devices")
def devices(user: dict = Depends(tc.caller)):
    return dev.state(user["org_id"])


class FeedIn(BaseModel):
    name: str = Field("", max_length=80)
    provider: str = Field("generic", max_length=30)


@router.post("/devices/feeds")
def feed_new(body: FeedIn, user: dict = Depends(tc.admin)):
    return dev.new_feed(user["org_id"], body.name, body.provider, user["id"])


@router.delete("/devices/feeds/{fid}")
def feed_revoke(fid: str, user: dict = Depends(tc.admin)):
    dev.revoke(user["org_id"], _uuid(fid))
    return {"ok": True}


class LinkIn(BaseModel):
    device: Optional[str] = Field(None, max_length=80)
    vehicle_id: Optional[str] = None
    label: Optional[str] = Field(None, max_length=80)
    text: Optional[str] = Field(None, max_length=60000)


@router.post("/devices/link")
def device_link(body: LinkIn, user: dict = Depends(tc.editor)):
    return dev.link_many(user["org_id"], body.text) if body.text else dev.link(user["org_id"], body.device or "", body.vehicle_id and _uuid(body.vehicle_id), body.label)


@router.delete("/devices/{did}")
def device_remove(did: str, user: dict = Depends(tc.editor)):
    dev.unlink(user["org_id"], _uuid(did))
    return {"ok": True}


# ── WhatsApp receipts (Meta calls this once the company's number is connected) ─
@router.get("/whatsapp/webhook")
def wa_verify(request: Request):
    import hmac
    import os
    q = request.query_params
    want = os.getenv("WHATSAPP_VERIFY_TOKEN") or ""
    if want and q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token") or "", want):
        return Response(q.get("hub.challenge") or "", media_type="text/plain")
    raise HTTPException(403, "Not allowed.")


@router.post("/whatsapp/webhook")
async def wa_receipts(request: Request, x_hub_signature_256: Optional[str] = Header(None)):
    from starlette.concurrency import run_in_threadpool
    raw = await request.body()
    if len(raw) > 1_000_000 or not msgs.verify_signature(raw, x_hub_signature_256):
        raise HTTPException(403, "Not allowed.")
    import json
    return {"updated": await run_in_threadpool(msgs.on_receipts, json.loads(raw or b"{}"))}


# ── the driver's phone ──────────────────────────────────────────────────────
@router.get("/driver/home")
def driver_home(request: Request, user: dict = Depends(tc.driver)):
    return packed(request, drv.home(user))


class ActIn(BaseModel):
    actions: list[dict[str, Any]] = Field(..., max_length=100)


@router.post("/driver/act")
def driver_act(body: ActIn, user: dict = Depends(tc.driver)):
    return drv.act(user, body.actions)


class StartIn(BaseModel):
    plan_id: str
    at: Optional[str] = None


@router.post("/driver/start")
def driver_start(body: StartIn, user: dict = Depends(tc.driver)):
    t = drv.start(user, _uuid(body.plan_id), body.at)
    return {"id": t["id"], "status": t["status"], "started_at": t["started_at"], "route_id": t["route_id"], "vehicle_id": t["vehicle_id"], "assignment_id": t.get("assignment_id")}


class EndIn(BaseModel):
    trip_id: str
    at: Optional[str] = None


@router.post("/driver/end")
def driver_end(body: EndIn, user: dict = Depends(tc.driver)):
    t = drv.end(user, _uuid(body.trip_id), body.at)
    return {"id": t["id"], "status": t["status"], "ended_at": t.get("ended_at")}


# ── the demo company's operating day ────────────────────────────────────────
@router.get("/operating-day")
def sim_state(user: dict = Depends(tc.caller)):
    if not sim.is_demo(user["org_id"]):
        return {"available": False}
    return {"available": True, **sim.status(user["org_id"])}


@router.post("/operating-day/start")
def sim_start(user: dict = Depends(tc.editor)):
    return {"available": True, **sim.start(user["org_id"])}


@router.post("/operating-day/reset")
def sim_reset(user: dict = Depends(tc.editor)):
    return {"available": True, **sim.reset(user["org_id"])}
