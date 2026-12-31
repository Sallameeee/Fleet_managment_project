"""/transport/itrack — which tracking device is on which vehicle, and whether the tracking account answers."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import transport_core as tc
import transport_itrack as it
from routers.transport_day import _uuid

router = APIRouter(prefix="/transport/itrack", tags=["transport"])


@router.get("")
def state(user: dict = Depends(tc.caller)):
    return it.state(user["org_id"])


class LinkIn(BaseModel):
    vehicle_id: str = Field(..., max_length=40)
    device: str = Field(..., max_length=40)


class LinksIn(BaseModel):
    links: list[LinkIn] = Field(..., min_length=1, max_length=500)


@router.post("/link")
def link(body: LinksIn, user: dict = Depends(tc.editor)):
    """One pair typed by hand, or the suggested pairs a person has just confirmed."""
    for x in body.links:
        it.link(user["org_id"], _uuid(x.vehicle_id), x.device)
    return {"linked": len(body.links)}


@router.delete("/link/{vehicle_id}")
def unlink(vehicle_id: str, user: dict = Depends(tc.editor)):
    it.unlink(user["org_id"], _uuid(vehicle_id))
    return {"ok": True}
