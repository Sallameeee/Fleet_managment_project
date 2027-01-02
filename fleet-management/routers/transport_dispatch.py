"""/transport/dispatch — plans made by the engine: ask, look, correct, apply, undo; and what to do when something happens.

A plan is made in the background: POST …/plan answers at once with an id, GET …/plans/{id} says how far it is."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

import transport_core as tc
import transport_dispatch as td
import transport_hired as hired
import transport_texts as texts
from routers.transport import _day, packed
from routers.transport_day import _uuid

router = APIRouter(prefix="/transport/dispatch", tags=["transport"])


class PlanIn(BaseModel):
    keep: Literal["given", "locked"] = "given"               # trips that already have a driver stay his / only the locked ones do
    sites: Optional[list[str]] = Field(None, max_length=50)  # the work sites of this plan; none = what the company chose, [] = all


@router.post("/{day}/plan", status_code=202)
def plan_ask(day: str, body: PlanIn, request: Request, user: dict = Depends(tc.editor)):
    return td.start(user["org_id"], _day(day), user, body.keep, body.sites)


@router.get("/{day}")
def plans_of_day(day: str, request: Request, user: dict = Depends(tc.caller)):
    return packed(request, {"plans": td.of_day(user["org_id"], _day(day)), **td.before_asking(user["org_id"], _day(day))})


@router.get("/{day}/live")
def day_live(day: str, request: Request, user: dict = Depends(tc.caller)):
    """The day as it stands now, in the shape of a plan."""
    return packed(request, td.live(user["org_id"], _day(day)))


@router.get("/{day}/messages")
def day_messages(day: str, request: Request, user: dict = Depends(tc.caller)):
    """The list for the group and each driver's message, ready to paste, and which of them are old. Nothing is sent."""
    return packed(request, texts.of_day(user["org_id"], _day(day)))


class ConfirmIn(BaseModel):
    marks: dict[str, str] = Field(default_factory=dict, max_length=2000)      # every text as the person saw it
    undo: bool = False


@router.post("/{day}/messages/confirm")
def day_confirm(day: str, body: ConfirmIn, request: Request, user: dict = Depends(tc.editor)):
    """The day's assignment is approved. Before this, no text can be copied or opened in WhatsApp."""
    return packed(request, texts.confirm(user["org_id"], _day(day), user, body.marks, body.undo))


class DidIn(BaseModel):
    did: Literal["copied", "opened", "sent", "not_sent"]
    what: Literal["group", "driver"]
    key: str = Field(max_length=80)                          # the site, the driver, or "hired:" and the name of somebody from outside
    mark: str = Field(max_length=40)


@router.post("/{day}/messages/did")
def day_did(day: str, body: DidIn, user: dict = Depends(tc.editor)):
    """What the person did with a text: copied it, opened WhatsApp with it, or says that he sent it. Nothing is sent from here."""
    return texts.record(user["org_id"], _day(day), user, body.what, body.key, body.mark, body.did)


@router.get("/{day}/hired/names")
def hired_names(day: str, request: Request, user: dict = Depends(tc.caller)):
    """The people from outside who drove for the company before, each with the areas he went to."""
    return packed(request, {"names": hired.known(tc.refs(user["org_id"]), _day(day))})


class HiredIn(BaseModel):
    name: Optional[str] = Field(None, max_length=60)         # empty = nobody again


@router.put("/{day}/hired/{n}")
def hired_name(day: str, n: int, body: HiredIn, user: dict = Depends(tc.editor)):
    """Writes a name on one outside vehicle of the day. Its trips are that person's from then on."""
    return hired.name(user["org_id"], _day(day), n, user, body.name)


@router.get("/plans/{pid}")
def plan_one(pid: str, request: Request, user: dict = Depends(tc.caller)):
    return packed(request, td.one(user["org_id"], _uuid(pid)))


@router.post("/plans/{pid}/cancel")
def plan_cancel(pid: str, user: dict = Depends(tc.editor)):
    return td.cancel(user["org_id"], _uuid(pid))


@router.post("/plans/{pid}/apply")
def plan_apply(pid: str, user: dict = Depends(tc.editor)):
    """Writes the plan's drivers, buses and times on the day's trips. Nothing is published and nobody is told."""
    return td.apply(user["org_id"], _uuid(pid), user)


@router.post("/plans/{pid}/undo")
def plan_undo(pid: str, user: dict = Depends(tc.editor)):
    return td.undo(user["org_id"], _uuid(pid), user)


class ChangeIn(BaseModel):
    kind: Literal["driver_absent", "bus_broken", "driver_late", "trip_given", "trip_open", "trip_free"]
    driver: Optional[str] = None
    bus: Optional[str] = None
    trip: Optional[str] = None
    minutes: Optional[int] = Field(None, ge=1, le=720)
    from_min: Optional[int] = Field(None, ge=0, le=2880)
    to_min: Optional[int] = Field(None, ge=0, le=2880)
    keep: Optional[bool] = None                              # trip_given: he keeps every trip he has and is late where the times do not fit
    reason: Optional[str] = Field(None, max_length=80)       # driver_absent, bus_broken: written with the absence


class ChangesIn(BaseModel):
    changes: list[ChangeIn] = Field(default_factory=list, max_length=500)     # empty = cover for whoever is written as off
    look: bool = False                                       # only show what it would do


NEEDS = {"driver_absent": ("driver",), "bus_broken": ("bus",), "driver_late": ("driver", "minutes"), "trip_given": ("trip",), "trip_open": ("trip",), "trip_free": ("trip",)}


def _asks(body: ChangesIn) -> list:
    out = []
    for c in body.changes:
        a = c.model_dump(exclude_none=True)
        tc.need(all(k in a for k in NEEDS[c.kind]), 422, f"{c.kind} needs {' and '.join(NEEDS[c.kind])}.")
        if c.kind == "trip_given":                           # no driver = a vehicle from outside
            a["driver"] = c.driver
        out.append(a)
    return out


@router.post("/plans/{pid}/changes")
def plan_revise(pid: str, body: ChangesIn, request: Request, user: dict = Depends(tc.editor)):
    """A correction of a proposal that is not in the day yet. Answers with the whole proposal as it is now."""
    tc.need(bool(body.changes), 422, "Say what changes.")
    return packed(request, td.revise(user["org_id"], _uuid(pid), user, _asks(body), body.look))


@router.post("/plans/{pid}/back")
def plan_back(pid: str, request: Request, user: dict = Depends(tc.editor)):
    """Takes the last correction back."""
    return packed(request, td.back(user["org_id"], _uuid(pid)))


@router.get("/plans/{pid}/candidates/{trip_id}")
def plan_who(pid: str, trip_id: str, request: Request, user: dict = Depends(tc.caller), limit: int = 3):
    return packed(request, td.candidates_in(user["org_id"], _uuid(pid), _uuid(trip_id), max(1, min(limit, 20))))


@router.post("/{day}/changes")
def plan_changes(day: str, body: ChangesIn, request: Request, user: dict = Depends(tc.editor)):
    """What to do about it: a proposal with its own id. Applied like any other plan."""
    return packed(request, td.change(user["org_id"], _day(day), user, _asks(body), body.look))


@router.get("/{day}/candidates/{trip_id}")
def plan_candidates(day: str, trip_id: str, request: Request, user: dict = Depends(tc.caller), limit: int = 3):
    return packed(request, td.candidates(user["org_id"], _day(day), _uuid(trip_id), max(1, min(limit, 20))))
