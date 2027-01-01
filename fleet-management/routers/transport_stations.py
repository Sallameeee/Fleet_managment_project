"""/transport/stations — the lines of a company that works from sheets: their stations in order, and the stations of each trip of a day."""

from __future__ import annotations

import base64
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

import transport_core as tc
import transport_stations as st
from routers.transport import _day, packed
from routers.transport_day import _uuid

router = APIRouter(prefix="/transport/stations", tags=["transport"])


class StopIn(BaseModel):
    id: Optional[str] = Field(None, max_length=40)
    name: str = Field(max_length=200)
    also: list[str] = Field(default_factory=list, max_length=60)              # other ways the sheets write it
    lat: Optional[float] = None
    lng: Optional[float] = None
    sure: bool = False                                       # a person knows that the place is right
    note: Optional[str] = Field(None, max_length=300)


class LineIn(BaseModel):
    site_id: Optional[str] = Field(None, max_length=40)
    name: Optional[str] = Field(None, max_length=200)
    zones: Optional[list[str]] = Field(None, max_length=60)
    stops: Optional[list[StopIn]] = Field(None, max_length=st.MAX_STOPS)
    rev: Optional[int] = None


def _body(x: LineIn) -> dict:
    return x.model_dump(exclude_unset=True)


@router.get("")
def all_lines(request: Request, user: dict = Depends(tc.caller)):
    return packed(request, {"lines": st.lines(user["org_id"])})


@router.get("/seen/{site_id}")
def seen(site_id: str, request: Request, user: dict = Depends(tc.caller)):
    refs = tc.refs(user["org_id"])
    tc.need(_uuid(site_id) in refs.sites, 404, "Site not found.")
    return packed(request, {"zones": st.seen(refs, site_id)})


@router.get("/day/{day}")
def day(day: str, request: Request, user: dict = Depends(tc.caller)):
    """The stations of every trip of the day, with their estimated times."""
    return packed(request, st.of_day(user["org_id"], _day(day)))


@router.post("", status_code=201)
def add(body: LineIn, user: dict = Depends(tc.editor)):
    return st.save(tc.refs(user["org_id"]), _body(body), tc.actor(user))


class FileIn(BaseModel):
    site_id: str = Field(max_length=40)
    data: str = Field(max_length=8_500_000)                  # the file, base64


@router.post("/file")
def read_file(body: FileIn, user: dict = Depends(tc.editor)):
    """What is in the file. Nothing is saved yet."""
    refs = tc.refs(user["org_id"])
    tc.need(_uuid(body.site_id) in refs.sites, 404, "Site not found.")
    try:
        raw = base64.b64decode(body.data, validate=True)
    except ValueError:
        raise tc.bad("تعذر قراءة الملف. ارفعه من جديد.", "The file could not be read. Upload it again.")
    return st.read_file(refs, raw, body.site_id)


class LinesIn(BaseModel):
    site_id: str = Field(max_length=40)
    lines: list[LineIn] = Field(min_length=1, max_length=200)


@router.post("/file/save")
def save_file(body: LinesIn, user: dict = Depends(tc.editor)):
    refs = tc.refs(user["org_id"])
    tc.need(_uuid(body.site_id) in refs.sites, 404, "Site not found.")
    return st.save_file(refs, body.site_id, [_body(x) for x in body.lines], tc.actor(user))


@router.put("/{lid}")
def edit(lid: str, body: LineIn, user: dict = Depends(tc.editor)):
    return st.save(tc.refs(user["org_id"]), _body(body), tc.actor(user), _uuid(lid))


@router.delete("/{lid}")
def remove(lid: str, user: dict = Depends(tc.editor)):
    st.remove(tc.refs(user["org_id"]), _uuid(lid))
    return {"ok": True}
