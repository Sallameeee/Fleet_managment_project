"""/transport/learned — old lists of the company, pasted as they were sent, and what the system knows of each driver's areas."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

import transport_core as tc
import transport_learn as learn
from routers.transport import _day, packed
from routers.transport_day import _uuid

router = APIRouter(prefix="/transport/learned", tags=["transport"])


class FixIn(BaseModel):
    kind: Literal["driver", "place", "line"]
    said: str = Field(max_length=300)
    driver: Optional[str] = None                             # none = somebody who is not one of ours
    zones: list[str] = Field(default_factory=list, max_length=10)
    skip: bool = False                                       # leave these lines out this time


class ListIn(BaseModel):
    day: str
    site: str
    text: str = Field(max_length=learn.MAX_TEXT)
    fixes: list[FixIn] = Field(default_factory=list, max_length=400)


@router.get("")
def learned_days(request: Request, user: dict = Depends(tc.caller)):
    return packed(request, {"days": learn.days(tc.refs(user["org_id"]))})


@router.post("/read")
def learned_read(body: ListIn, request: Request, user: dict = Depends(tc.editor)):
    """What the text says, line by line. Nothing is kept."""
    return packed(request, learn.look(tc.refs(user["org_id"]), _uuid(body.site), _day(body.day), body.text, [f.model_dump() for f in body.fixes]))


@router.post("/save")
def learned_save(body: ListIn, user: dict = Depends(tc.editor)):
    """Keeps the lines that are clear. The same hours of the same day are replaced, never counted twice."""
    return learn.save(tc.refs(user["org_id"]), user, _uuid(body.site), _day(body.day), body.text, [f.model_dump() for f in body.fixes])


@router.delete("/{day}/{site}")
def learned_drop(day: str, site: str, user: dict = Depends(tc.editor)):
    return learn.drop(tc.refs(user["org_id"]), user, _uuid(site), _day(day))


class HoursIn(BaseModel):
    take: bool                                               # the real hours, or the written ones as they are


@router.put("/driver/{did}/hours")
def learned_hours(did: str, body: HoursIn, user: dict = Depends(tc.editor)):
    """The hours a driver really had, written for him because a person said so; or left aside, and not shown again."""
    return learn.set_hours(tc.refs(user["org_id"], fresh=True), _uuid(did), body.take)


@router.get("/driver/{did}")
def learned_driver(did: str, user: dict = Depends(tc.caller)):
    return learn.of_driver(tc.refs(user["org_id"]), _uuid(did))
