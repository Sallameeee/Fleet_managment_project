"""/transport — the office side of the transport module: setup and the daily plan.

Every route depends on tc.caller / tc.editor / tc.admin: only staff of a
transport organisation get in, and only their own organisation is ever read or
written (org_id comes from the token, never from the request).
"""

from __future__ import annotations

import base64
import gzip
import json
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

import transport_core as tc
import transport_import as imp
import transport_learn as learn
import transport_lines as tl
import transport_msgs as msgs
import transport_paste as paste
import transport_people_text as people_text
import transport_people as people
import transport_plan as tp
import transport_rules as rules
import transport_sheet as sheet
import transport_texts as texts
from database import supabase

router = APIRouter(prefix="/transport", tags=["transport"])
auth_router = APIRouter(prefix="/transport/auth", tags=["transport"])


def packed(request: Request, data: Any) -> Response:
    """JSON, compressed when the browser accepts it (a 200-line plan is ~200 KB plain, ~20 KB packed)."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).encode()
    if len(raw) > 2000 and "gzip" in (request.headers.get("accept-encoding") or ""):
        return Response(gzip.compress(raw, 5), media_type="application/json", headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return Response(raw, media_type="application/json")


def _day(d: str) -> date:
    if d in ("today", "tomorrow"):
        return tc.today() + timedelta(days=d == "tomorrow")
    try:
        x = date.fromisoformat(d)
    except ValueError:
        raise tc.bad("التاريخ غير صحيح.", "The date is not valid.")
    tc.need(abs((x - tc.today()).days) <= 400, 400, "The date is too far.")
    return x


def _money(u: dict) -> bool:
    return u.get("role") in tc.ADMINS


# ── sign-in for drivers ─────────────────────────────────────────────────────
class DriverLogin(BaseModel):
    phone: str = Field(..., max_length=40)
    code: str = Field(..., max_length=20)


@auth_router.post("/driver")
def driver_login(body: DriverLogin, request: Request):
    """Phone number + the 6-digit code from the office → a normal session."""
    if not tc.enabled():
        raise HTTPException(404, "Not found.")
    addr = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    got = people.driver_login(body.phone, body.code, addr)
    p, d = got["prof"], got["data"]
    import features
    module, feats = features.module_and_enabled(p["org_id"])
    return {"access_token": d.get("access_token"), "refresh_token": d.get("refresh_token"), "token_type": d.get("token_type", "bearer"),
            "expires_in": d.get("expires_in"),
            "user": {"id": p["id"], "name": p["name"], "role": "driver", "org_id": p["org_id"], "module": module, "enabled_features": feats, "permissions": {}}}


# ── everything the screens need to name things ──────────────────────────────
def refs_out(r: tc.Refs, money: bool) -> dict:
    today = tc.today()
    line = lambda x: {k: v for k, v in x.items() if k not in ("org_id", "created_by") and (money or k != "price")}
    places = r.places()

    def run(x):
        p = places.get(x.get("route_id")) or {}
        pt = lambda s: {"name": s["name"], "lat": s["lat"], "lng": s["lng"]} if s else None
        return {**{k: v for k, v in x.items() if k not in ("org_id", "created_at")}, "first": pt(p.get("first")), "last": pt(p.get("last")), "stops_n": p.get("n") or 0}
    return {
        "version": r.version, "org": {"name": r.org.get("name"), "is_demo": bool(r.org.get("is_demo"))}, "settings": tc.settings(r.org_id),
        "clients": [{k: v for k, v in c.items() if k not in ("org_id", "created_by")} for c in r.clients.values()],
        "shifts": r.shifts, "lines": [line(x) for x in r.lines.values()], "runs": [run(x) for x in r.runs.values()],
        "drivers": [{**{k: v for k, v in d.items() if k not in ("org_id", "last_lat", "last_lng", "code_version")},
                     "off": r.driver_off(d["id"], today) if d["status"] != "removed" else None} for d in r.drivers.values()],
        "vehicles": [{**{k: v for k, v in v_.items() if k not in ("org_id", "vehicle_id")}, "off": r.vehicle_off(v_["id"], today) if v_["status"] != "removed" else None}
                     for v_ in r.vehicles.values()],
        "absences": r.absences, "stand_ins": [{"driver_id": i, "day": d, "name": s["name"], "created_at": s["created_at"]} for (i, d), s in r.stand_ins.items() if d >= (today - timedelta(days=31)).isoformat()], "holidays": r.holidays, "prefs": r.prefs,
        "sites": [{k: v for k, v in s.items() if k not in ("org_id", "created_by", "created_at")} for s in r.sites.values() if not s.get("archived_at")],
        "zones": [{k: v for k, v in z.items() if k not in ("org_id", "created_by", "created_at")} for z in r.zones.values()],
    }


@router.get("/refs")
def get_refs(request: Request, user: dict = Depends(tc.caller)):
    return packed(request, refs_out(tc.refs(user["org_id"]), _money(user)))


@router.get("/me")
def me(user: dict = Depends(tc.caller)):
    return {"id": user["id"], "name": user.get("name"), "role": user["role"], "can_edit": user["role"] in tc.EDITORS, "can_admin": user["role"] in tc.ADMINS}


# ── clients, shifts, holidays, notes and preferences ─────────────────────────
class ClientIn(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    contact_name: Optional[str] = Field(None, max_length=120)
    contact_phone: Optional[str] = Field(None, max_length=40)
    allow_mixing: Optional[bool] = None
    notes: Optional[str] = Field(None, max_length=1000)
    active: Optional[bool] = None
    archived: Optional[bool] = None


def _client_fields(r: tc.Refs, body: ClientIn, cid: Optional[str]) -> dict:
    f = body.model_dump(exclude_unset=True)
    if "name" in f:
        f["name"] = tc.clean(f["name"])
        if not f["name"]:
            raise tc.bad("اكتب اسم العميل.", "Type the client's name.")
        if any(tc.norm(c["name"]) == tc.norm(f["name"]) and c["id"] != cid and not c.get("archived_at") for c in r.clients.values()):
            raise tc.bad("هذا العميل موجود من قبل.", "This client already exists.", 409)
    if "archived" in f:
        f["archived_at"] = tc.now_utc().isoformat() if f.pop("archived") else None
    return f


@router.post("/clients")
def add_client(body: ClientIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    f = _client_fields(r, body, None)
    if not f.get("name"):
        raise tc.bad("اكتب اسم العميل.", "Type the client's name.")
    row = supabase.table("tr_clients").insert({**f, "org_id": user["org_id"], "created_by": user["id"]}).execute().data[0]
    tc.forget(user["org_id"])
    return row


@router.patch("/clients/{cid}")
def edit_client(cid: str, body: ClientIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    tc.need(cid in r.clients, 404, "Client not found.")
    f = _client_fields(r, body, cid)
    if f.get("archived_at") and any(x.get("client_id") == cid and x["active"] and not x.get("archived_at") for x in r.lines.values()):
        raise tc.bad("أوقف خطوط هذا العميل أولًا.", "Stop this client's lines first.", 409)
    row = supabase.table("tr_clients").update(f).eq("id", cid).eq("org_id", user["org_id"]).execute().data
    tc.forget(user["org_id"])
    return row[0] if row else {}


class ShiftIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    start_min: Optional[int] = Field(None, ge=0, le=1439)
    end_min: Optional[int] = Field(None, ge=0, le=1799)


@router.post("/shifts")
def add_shift(body: ShiftIn, user: dict = Depends(tc.editor)):
    row = supabase.table("tr_shifts").insert({**body.model_dump(), "org_id": user["org_id"]}).execute().data[0]
    tc.forget(user["org_id"])
    return row


@router.patch("/shifts/{sid}")
def edit_shift(sid: str, body: ShiftIn, user: dict = Depends(tc.editor)):
    supabase.table("tr_shifts").update(body.model_dump()).eq("id", sid).eq("org_id", user["org_id"]).execute()
    tc.forget(user["org_id"])
    return {"ok": True}


@router.delete("/shifts/{sid}")
def drop_shift(sid: str, user: dict = Depends(tc.editor)):
    supabase.table("tr_shifts").delete().eq("id", sid).eq("org_id", user["org_id"]).execute()
    tc.forget(user["org_id"])
    return {"ok": True}


class HolidayIn(BaseModel):
    day: date
    to: Optional[date] = None
    name: str = Field(..., min_length=1, max_length=80)
    client_id: Optional[str] = None


@router.post("/holidays")
def add_holiday(body: HolidayIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    tc.need(not body.client_id or body.client_id in r.clients, 400, "Unknown client.")
    end = min(body.to or body.day, body.day + timedelta(days=60))
    rows = [{"org_id": user["org_id"], "day": (body.day + timedelta(days=i)).isoformat(), "name": tc.clean(body.name), "client_id": body.client_id, "created_by": user["id"]}
            for i in range((end - body.day).days + 1)]
    supabase.table("tr_holidays").insert(rows).execute()
    tc.forget(user["org_id"])
    return {"ok": True, "days": len(rows)}


@router.delete("/holidays/{hid}")
def drop_holiday(hid: str, user: dict = Depends(tc.editor)):
    supabase.table("tr_holidays").delete().eq("id", hid).eq("org_id", user["org_id"]).execute()
    tc.forget(user["org_id"])
    return {"ok": True}


class PrefIn(BaseModel):
    kind: Literal["prefer", "avoid", "never", "note"]
    driver_id: Optional[str] = None
    vehicle_id: Optional[str] = None
    client_id: Optional[str] = None
    line_id: Optional[str] = None
    note: Optional[str] = Field(None, max_length=500)


@router.post("/prefs")
def add_pref(body: PrefIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    f = body.model_dump()
    for k, pool in (("driver_id", r.drivers), ("vehicle_id", r.vehicles), ("client_id", r.clients), ("line_id", r.lines)):
        tc.need(not f[k] or f[k] in pool, 400, f"Unknown {k}.")
    if body.kind != "note" and not (body.driver_id and (body.client_id or body.line_id)):
        raise tc.bad("اختر السائق، ثم العميل أو الخط.", "Choose the driver, then the client or the line.")
    if body.kind == "note" and not tc.clean(body.note):
        raise tc.bad("اكتب الملاحظة.", "Write the note.")
    if body.kind != "note":                              # one word per driver and place: the new one replaces the old
        q = supabase.table("tr_prefs").delete().eq("org_id", user["org_id"]).eq("driver_id", body.driver_id).neq("kind", "note")
        q = q.eq("line_id", body.line_id) if body.line_id else q.eq("client_id", body.client_id).is_("line_id", "null")
        q.execute()
    row = supabase.table("tr_prefs").insert({**f, "note": tc.clean(body.note) or None, "org_id": user["org_id"], "created_by": user["id"],
                                             "created_by_name": user.get("name")}).execute().data[0]
    tc.forget(user["org_id"])
    return row


@router.delete("/prefs/{pid}")
def drop_pref(pid: str, user: dict = Depends(tc.editor)):
    supabase.table("tr_prefs").delete().eq("id", pid).eq("org_id", user["org_id"]).execute()
    tc.forget(user["org_id"])
    return {"ok": True}


# ── lines ───────────────────────────────────────────────────────────────────
class PreviewIn(BaseModel):
    stops: list = Field(..., max_length=60)
    depart_min: int = Field(420, ge=0, le=1799)


@router.post("/lines/preview")
def line_preview(body: PreviewIn, user: dict = Depends(tc.editor)):
    stops = tl._clean_stops(body.stops)
    if len(stops) < 2:
        return {"geometry": None, "km": None, "minutes": [0] * len(stops), "duration_min": 0, "road": False}
    return tl.preview(stops, body.depart_min)


@router.get("/lines/next-code")
def next_code(user: dict = Depends(tc.editor)):
    return {"code": tl.next_code(tc.refs(user["org_id"]))}


@router.get("/lines/{lid}")
def line_get(lid: str, request: Request, user: dict = Depends(tc.caller)):
    d = tl.line_detail(tc.refs(user["org_id"]), lid)
    if not _money(user):
        d.pop("price", None)
    return packed(request, d)


@router.post("/lines")
def line_add(body: dict, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    row = tl.save_line(r, body, tc.actor(user), see_price=_money(user))
    _replan(user["org_id"])
    return {"id": row["id"]}


@router.patch("/lines/{lid}")
def line_edit(lid: str, body: dict, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    if body.get("archived"):
        tc.need(lid in r.lines, 404, "Line not found.")
        supabase.table("tr_lines").update({"archived_at": tc.now_utc().isoformat(), "active": False}).eq("id", lid).eq("org_id", user["org_id"]).execute()
        tc.forget(user["org_id"])
    else:
        tl.save_line(r, {k: v for k, v in body.items() if k != "archived"}, tc.actor(user), lid, see_price=_money(user))
    _replan(user["org_id"])
    return {"id": lid}


class LinesBulk(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=500)
    set: dict


@router.post("/lines/bulk")
def lines_bulk(body: LinesBulk, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    f = {k: v for k, v in body.set.items() if k in ("active", "days", "client_id", "min_seats", "expected", "shift_id") or (k == "price" and _money(user))}
    tc.need(bool(f), 400, "Nothing to change.")
    tc.need(not f.get("client_id") or f["client_id"] in r.clients, 400, "Unknown client.")
    ids = [i for i in body.ids if i in r.lines]
    for part in tc.chunks(ids):
        supabase.table("tr_lines").update({**f, "updated_at": tc.now_utc().isoformat()}).in_("id", part).eq("org_id", user["org_id"]).execute()
    tc.forget(user["org_id"])
    _replan(user["org_id"])
    return {"changed": len(ids)}


def _replan(org_id: str) -> None:
    """Days already prepared and not published follow a change made in the setup pages."""
    for i in (0, 1):
        try:
            d = tc.today() + timedelta(days=i)
            if tp.get_day(org_id, d).rows:
                tp.prepare(org_id, d)
        except Exception as exc:
            tc.log.warning("replan %s: %s", org_id, str(exc)[:160])


# ── drivers ─────────────────────────────────────────────────────────────────
@router.post("/drivers")
def driver_add(body: dict, user: dict = Depends(tc.editor)):
    """One driver, or many: {items: [...]}. Name and mobile are enough."""
    r = tc.refs(user["org_id"])
    if isinstance(body.get("items"), list):
        tc.need(0 < len(body["items"]) <= 300, 400, "Between 1 and 300 drivers.")
        return {"results": people.add_drivers(r, body["items"])}
    got = people.add_driver(r, body)
    tc.forget(user["org_id"])
    out: dict = {"driver": got}
    if body.get("with_code") and got.get("phone_norm"):
        r2 = tc.refs(user["org_id"])
        code = people.issue_code(r2, got["id"])
        tc.forget(user["org_id"])
        out["code"] = _code_out(r2, got["id"], code)
    return out


@router.patch("/drivers/{did}")
def driver_edit(did: str, body: dict, user: dict = Depends(tc.editor)):
    people.edit_driver(tc.refs(user["org_id"]), did, body)
    return {"ok": True}


class StatusIn(BaseModel):
    status: str
    note: Optional[str] = Field(None, max_length=300)


@router.post("/drivers/{did}/status")
def driver_status(did: str, body: StatusIn, user: dict = Depends(tc.editor)):
    people.set_driver_status(tc.refs(user["org_id"]), did, body.status, tc.clean(body.note) or None)
    _replan(user["org_id"])
    return {"ok": True, **people.holds(tc.refs(user["org_id"]), "driver", did)}


class CodesIn(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=300)


def _code_out(r: tc.Refs, did: str, code: str) -> dict:
    d = r.drivers[did]
    text = people.code_message(r, d, code)
    wa = tc.wa_phone(d.get("phone_norm"))
    return {"driver_id": did, "name": d["name"], "phone": d.get("phone_norm"), "code": code, "text": text,
            "wa": msgs.wa_url(r, wa, text)}


@router.post("/drivers/codes")
def driver_codes(body: CodesIn, user: dict = Depends(tc.editor)):
    """New sign-in codes. Shown once here; only their hash is stored."""
    r = tc.refs(user["org_id"])
    ids = [i for i in body.ids if i in r.drivers and r.drivers[i]["status"] == "active"]
    got = people.issue_codes(r, ids)
    return {"codes": [_code_out(r, g["driver_id"], g["code"]) if g.get("code") else {**g, "name": r.drivers[g["driver_id"]]["name"]} for g in got]}


# ── buses ───────────────────────────────────────────────────────────────────
@router.post("/vehicles")
def bus_add(body: dict, user: dict = Depends(tc.editor)):
    return {"id": people.save_bus(tc.refs(user["org_id"]), body)}


@router.patch("/vehicles/{vid}")
def bus_edit(vid: str, body: dict, user: dict = Depends(tc.editor)):
    return {"id": people.save_bus(tc.refs(user["org_id"]), body, vid)}


@router.post("/vehicles/{vid}/status")
def bus_status(vid: str, body: StatusIn, user: dict = Depends(tc.editor)):
    people.set_bus_status(tc.refs(user["org_id"]), vid, body.status, tc.clean(body.note) or None)
    _replan(user["org_id"])
    return {"ok": True, **people.holds(tc.refs(user["org_id"]), "vehicle", vid)}


# ── leave, maintenance, handing over ────────────────────────────────────────
class AbsenceIn(BaseModel):
    kind: Literal["driver", "vehicle"]
    ids: list[str] = Field(..., min_length=1, max_length=200)
    from_date: date
    to_date: Optional[date] = None
    reason: Optional[str] = Field(None, max_length=80)
    note: Optional[str] = Field(None, max_length=300)


@router.post("/absences")
def absence_add(body: AbsenceIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    pool = r.drivers if body.kind == "driver" else r.vehicles
    ids = [i for i in body.ids if i in pool]
    tc.need(bool(ids), 404, "Not found.")
    if body.to_date and body.to_date < body.from_date:
        raise tc.bad("تاريخ النهاية قبل تاريخ البداية.", "The end is before the start.")
    rows = supabase.table("tr_absences").insert([{"org_id": user["org_id"], "kind": body.kind, "subject_id": i, "from_date": body.from_date.isoformat(),
                                                  "to_date": body.to_date.isoformat() if body.to_date else None, "reason": body.reason,
                                                  "note": tc.clean(body.note) or None, "created_by": user["id"]} for i in ids]).execute().data
    tc.forget(user["org_id"])
    _replan(user["org_id"])
    r = tc.refs(user["org_id"])
    return {"ids": [x["id"] for x in rows], "holds": {i: people.holds(r, body.kind, i) for i in ids[:20]}}


class StandInIn(BaseModel):
    day: date
    driver: str
    name: Optional[str] = Field(None, max_length=60)         # empty = nobody any more


@router.put("/stand-ins")
def stand_in(body: StandInIn, user: dict = Depends(tc.editor)):
    """Who works in a driver's place on one day: with his bus, his hours and his usual day, under his own name."""
    org, r = user["org_id"], tc.refs(user["org_id"], fresh=True)
    d = r.drivers.get(body.driver)
    tc.need(d is not None and d["status"] == "active", 404, "Driver not found.")
    if body.day < tc.today() - timedelta(days=1):
        raise tc.bad("انتهى هذا اليوم.", "This day is over.", 409)
    name = (tc.clean(body.name) or "")[:60].strip()
    if name:
        k, day = tc.norm(name), body.day.isoformat()
        tc.need(bool(k), 422, "Write a name.")
        if any(k == tc.norm(w) for x in r.drivers.values() if x["status"] != "removed" for w in [x["name"], *(x.get("name_aliases") or [])]):
            raise tc.bad("هذا الاسم لأحد سائقي الشركة، وله رحلاته في اليوم نفسه. اكتب اسم شخص آخر.", "This is one of the company's own drivers, who has a day of their own. Write somebody else.", 409)
        if any(i != body.driver and x == day and tc.norm(s["name"]) == k for (i, x), s in r.stand_ins.items()) \
                or any(tc.norm(v["name"]) == k for v in tc.rows(supabase.table("tr_hired").select("name").eq("org_id", org).eq("plan_date", day).not_.is_("name", "null"))):
            raise tc.bad("هذا الاسم مكتوب في مكان آخر في اليوم نفسه.", "This name already has other work on this day.", 409)
    supabase.table("tr_stand_ins").delete().eq("org_id", org).eq("plan_date", body.day.isoformat()).eq("driver_id", body.driver).execute()
    if name:
        supabase.table("tr_stand_ins").insert({"org_id": org, "plan_date": body.day.isoformat(), "driver_id": body.driver, "name": name, "created_by": user["id"], "created_by_name": user.get("name")}).execute()
    tc.forget(org)
    learn.forget(org)
    _replan(org)
    return {"ok": True, "name": name or None}


@router.delete("/absences/{aid}")
def absence_end(aid: str, user: dict = Depends(tc.editor)):
    """Back earlier than planned (or entered by mistake)."""
    a = tc.rows(supabase.table("tr_absences").select("*").eq("id", aid).eq("org_id", user["org_id"]).limit(1))
    tc.need(bool(a), 404, "Not found.")
    y = tc.today() - timedelta(days=1)
    if a[0]["from_date"] <= y.isoformat():               # keep what already happened
        supabase.table("tr_absences").update({"to_date": y.isoformat()}).eq("id", aid).execute()
    else:
        supabase.table("tr_absences").update({"cancelled_at": tc.now_utc().isoformat()}).eq("id", aid).execute()
    tc.forget(user["org_id"])
    _replan(user["org_id"])
    return {"ok": True}


@router.get("/holds/{kind}/{sid}")
def holds(kind: Literal["driver", "vehicle"], sid: str, user: dict = Depends(tc.caller)):
    return people.holds(tc.refs(user["org_id"]), kind, sid)


class HandIn(BaseModel):
    to: dict[str, Optional[str]]
    from_date: Optional[date] = None
    to_date: Optional[date] = None
    usual: bool = False


@router.post("/holds/{kind}/{sid}/hand-over")
def hand_over(kind: Literal["driver", "vehicle"], sid: str, body: HandIn, user: dict = Depends(tc.editor)):
    r = tc.refs(user["org_id"])
    tc.need(sid in (r.drivers if kind == "driver" else r.vehicles), 404, "Not found.")
    try:
        return people.hand_over(r, kind, sid, tc.actor(user), to=body.to, d_from=body.from_date or tc.today(), d_to=body.to_date, usual=body.usual)
    except tp.Conflict:
        raise tc.bad("تغيرت الخطة أثناء النقل. حدّث الصفحة وحاول مرة أخرى.", "The plan changed meanwhile. Refresh and try again.", 409)


@router.get("/people/{kind}/{sid}")
def person(kind: Literal["driver", "vehicle"], sid: str, request: Request, user: dict = Depends(tc.caller)):
    """One driver's or bus's page: coming trips, last 60 days, leave history."""
    r = tc.refs(user["org_id"])
    tc.need(sid in (r.drivers if kind == "driver" else r.vehicles), 404, "Not found.")
    col = "driver_id" if kind == "driver" else "vehicle_id"
    since = (tc.today() - timedelta(days=60)).isoformat()
    got = tc.parallel(
        trips=lambda: tc.rows(supabase.table("tr_trips").select("id, plan_date, line_id, name, site_id, zone_ids, direction, depart_min, duration_min, status, outcome, confirmed_at, sent_at, started_at, facts, driver_id, vehicle_id, trip_id, cover")
                              .eq("org_id", user["org_id"]).eq(col, sid).gte("plan_date", since).order("plan_date", desc=True).order("depart_min").limit(400)),
        leave=lambda: tc.rows(supabase.table("tr_absences").select("*").eq("org_id", user["org_id"]).eq("kind", kind).eq("subject_id", sid)
                              .is_("cancelled_at", "null").order("from_date", desc=True).limit(50)))
    return packed(request, {**got, "holds": people.holds(r, kind, sid)})


# ── Excel (an optional tool) ────────────────────────────────────────────────
@router.get("/import/{kind}/template")
def import_template(kind: str, user: dict = Depends(tc.editor)):
    tc.need(kind in imp.COLS, 404, "Not found.")
    return Response(imp.template(kind), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="routemind-{kind}.xlsx"'})


class FileIn(BaseModel):
    data: str = Field(..., max_length=9_000_000)          # base64


@router.post("/import/{kind}/preview")
def import_preview(kind: str, body: FileIn, request: Request, user: dict = Depends(tc.editor)):
    tc.need(kind in imp.COLS, 404, "Not found.")
    try:
        blob = base64.b64decode(body.data.split(",")[-1], validate=True)
    except Exception:
        raise tc.bad("تعذر قراءة الملف.", "The file could not be read.")
    got = imp.read(kind, blob)
    return packed(request, {"kind": kind, "rows": imp.judge(kind, got["rows"], tc.refs(user["org_id"]), see_price=_money(user))})


class PeopleTextIn(BaseModel):
    text: str = Field(..., max_length=60_000)


@router.post("/import/drivers/text")
def import_text(body: PeopleTextIn, request: Request, user: dict = Depends(tc.editor)):
    """Drivers written as a message: read, judged and shown like the rows of a file. Nothing is saved."""
    r = tc.refs(user["org_id"])
    got = people_text.read(body.text, r)
    if not got:
        raise tc.bad("لم أجد أي سائق في هذا النص.", "No driver was found in this text.")
    if len(got) > 300:
        raise tc.bad("النص فيه أكثر من ٣٠٠ سائق.", "More than 300 drivers in the text.")
    return packed(request, {"kind": "drivers", "rows": imp.judge("drivers", got, r, see_price=False)})


class RowsIn(BaseModel):
    rows: list[dict] = Field(..., max_length=1500)


@router.post("/import/{kind}/check")
def import_check(kind: str, body: RowsIn, request: Request, user: dict = Depends(tc.editor)):
    tc.need(kind in imp.COLS, 404, "Not found.")
    return packed(request, {"kind": kind, "rows": imp.judge(kind, body.rows, tc.refs(user["org_id"]), see_price=_money(user))})


@router.post("/import/{kind}/save")
def import_save(kind: str, body: RowsIn, user: dict = Depends(tc.editor)):
    tc.need(kind in imp.COLS, 404, "Not found.")
    res = imp.save(kind, body.rows, tc.refs(user["org_id"], fresh=True), tc.actor(user), see_price=_money(user))
    _replan(user["org_id"])
    return res


# ── the daily plan ──────────────────────────────────────────────────────────
def day_out(user: dict, d: tp.Day, rows: Optional[list] = None, **more) -> dict:
    r = tc.refs(user["org_id"])
    iss = tp.issues(r, d)
    m = d.meta
    return {"date": d.day.isoformat(), "revision": d.revision, "published_at": m.get("published_at"), "source_date": m.get("source_date"),
            "chosen": bool((m.get("meta") or {}).get("chosen")), "sim": bool(m.get("sim")), "refs": r.version, "now": tc.now_utc().isoformat(),
            "rows": [tp.row_out(x) for x in (d.rows.values() if rows is None else rows)], "issues": iss,
            "counts": rules.counts(list(d.rows.values()), iss), **more}


@router.get("/plan/{day}")
def plan_get(day: str, request: Request, user: dict = Depends(tc.caller), since: Optional[int] = None):
    """The whole day, or (since=revision) only what changed after that revision."""
    dd = _day(day)
    if since is not None:
        d = tp.get_day(user["org_id"], dd)
        if d.revision == since:
            return {"date": dd.isoformat(), "revision": since, "same": True, "refs": tc.refs(user["org_id"]).version, "now": tc.now_utc().isoformat()}
        if d.revision > since:
            return packed(request, day_out(user, d, [r for r in d.rows.values() if int(r["rev"]) > since], ids=list(d.rows)))
    d = tp.prepare(user["org_id"], dd)
    return packed(request, day_out(user, d))


@router.get("/plan/{day}/insights")
def plan_insights(day: str, request: Request, user: dict = Depends(tc.caller)):
    prev = tp.edges(user["org_id"], _day(day))
    return packed(request, {**tp.insights(user["org_id"], _day(day)), "prev_last": prev[0], "next_first": prev[1]})


class OpsIn(BaseModel):
    changes: list[dict] = Field(..., min_length=1, max_length=1200)
    scope: Literal["on", "day", "until"] = "on"
    until: Optional[date] = None
    source: Literal["manual", "swap", "board", "clear", "paste", "auto", "copy", "template", "bulk", "extra", "fix"] = "manual"
    note: Optional[str] = Field(None, max_length=200)


def _conflict(user: dict, d: tp.Day, c: tp.Conflict) -> HTTPException:
    r = (c.items[0] or {}).get("row") or {}
    by = tc.rows(supabase.table("profiles").select("name").eq("id", r["updated_by"]).limit(1)) if r.get("updated_by") else []
    who = by[0]["name"] if by else ""
    return HTTPException(409, {"ar": f"{who or 'مستخدم آخر'} غيّر هذه الرحلة قبلك. حدّثنا الخطة لتراها كما هي الآن.",
                               "en": f"{who or 'Someone else'} changed this trip just before you. The plan was refreshed.",
                               "conflicts": [{"id": i.get("id"), "field": i.get("field")} for i in c.items], "revision": d.revision})


@router.post("/plan/{day}/ops")
def plan_ops(day: str, body: OpsIn, request: Request, user: dict = Depends(tc.editor)):
    dd = _day(day)
    if body.scope == "until" and (not body.until or body.until < dd):
        raise tc.bad("اختر تاريخ النهاية.", "Choose the end date.")
    d = tp.get_day(user["org_id"], dd)
    try:
        res = tp.apply(user["org_id"], dd, body.changes, tc.actor(user), scope=body.scope, until=body.until, source=body.source, note=body.note)
    except tp.Conflict as c:
        raise _conflict(user, d, c)
    return packed(request, day_out(user, d, res["rows"], batch=res["batch"], removed=res["removed"]))


# ── a work site's daily sheet ───────────────────────────────────────────────
class SiteIn(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    words: Optional[list[str]] = Field(None, max_length=200)
    address: Optional[str] = Field(None, max_length=200)
    lat: Optional[float] = None
    lng: Optional[float] = None
    archived: Optional[bool] = None


class ZoneIn(BaseModel):
    site_id: Optional[str] = None
    name: Optional[str] = Field(None, max_length=120)
    aliases: Optional[list[str]] = Field(None, max_length=200)
    lat: Optional[float] = None
    lng: Optional[float] = None
    approx: Optional[bool] = None
    always_with: Optional[list[str]] = Field(None, max_length=100)
    fits_with: Optional[list[str]] = Field(None, max_length=100)
    far: Optional[bool] = None                               # counts as two trips when work is shared out
    reserved: Optional[bool] = None                          # belongs to somebody outside the plan
    reserved_name: Optional[str] = Field(None, max_length=60)      # to whom
    archived: Optional[bool] = None


@router.post("/sites")
def site_add(body: SiteIn, user: dict = Depends(tc.editor)):
    return sheet.save_site(tc.refs(user["org_id"]), body.model_dump(exclude_unset=True), tc.actor(user))


@router.patch("/sites/{sid}")
def site_edit(sid: str, body: SiteIn, user: dict = Depends(tc.editor)):
    return sheet.save_site(tc.refs(user["org_id"]), body.model_dump(exclude_unset=True), tc.actor(user), sid)


@router.post("/zones")
def zone_add(body: ZoneIn, user: dict = Depends(tc.editor)):
    return sheet.save_zone(tc.refs(user["org_id"]), body.model_dump(exclude_unset=True), tc.actor(user))


@router.patch("/zones/{zid}")
def zone_edit(zid: str, body: ZoneIn, user: dict = Depends(tc.editor)):
    return sheet.save_zone(tc.refs(user["org_id"]), body.model_dump(exclude_unset=True), tc.actor(user), zid)


class SheetFile(BaseModel):
    file: str = Field(..., max_length=9_000_000)
    file_name: str = Field("", max_length=300)


@router.post("/sheets/read")
def sheet_read(body: SheetFile, user: dict = Depends(tc.editor)):
    """The file as numbers of people. It is not kept, and nobody in it is named in the answer."""
    try:
        raw = base64.b64decode(body.file, validate=False)
    except ValueError:
        raise tc.bad("تعذر قراءة الملف.", "The file could not be read.")
    return sheet.upload(tc.refs(user["org_id"]), user["id"], raw, body.file_name)


class SheetIn(BaseModel):
    token: str = Field(..., max_length=80)
    site_id: str
    date: date
    answers: dict = Field(default_factory=dict)


@router.post("/sheets/look")
def sheet_look(body: SheetIn, request: Request, user: dict = Depends(tc.editor)):
    """What saving would do, with the answers so far. Nothing is saved."""
    r = tc.refs(user["org_id"])
    dd = _day(body.date.isoformat())
    return packed(request, sheet.view(r, sheet.look(r, user["id"], body.token, body.site_id, dd, body.answers), body.site_id, dd))


@router.post("/sheets/save")
def sheet_save(body: SheetIn, user: dict = Depends(tc.editor)):
    return sheet.save(tc.refs(user["org_id"], fresh=True), user, body.token, body.site_id, _day(body.date.isoformat()), body.answers)


@router.get("/sheets/day/{day}")
def sheets_of_day(day: str, request: Request, user: dict = Depends(tc.caller)):
    if not tc.refs(user["org_id"]).sites:
        return {"sheets": []}
    return packed(request, {"sheets": sheet.of_day(user["org_id"], _day(day))})


class SheetAnswers(BaseModel):
    answers: dict


@router.post("/sheets/{iid}/answer")
def sheet_answer(iid: str, body: SheetAnswers, request: Request, user: dict = Depends(tc.editor)):
    return packed(request, sheet.answer(tc.refs(user["org_id"], fresh=True), user, iid, body.answers))


@router.post("/sheets/{iid}/undo")
def sheet_undo(iid: str, user: dict = Depends(tc.editor)):
    return sheet.undo(tc.refs(user["org_id"], fresh=True), user, iid)


class SplitIn(BaseModel):
    id: str
    n: Optional[int] = Field(None, ge=1, le=200)


class JoinIn(BaseModel):
    ids: list[str] = Field(..., min_length=2, max_length=2)


def _hand(day: str, request: Request, user: dict, do) -> Response:
    dd = _day(day)
    d = tp.get_day(user["org_id"], dd)
    try:
        res = do(dd)
    except tp.Conflict as c:
        raise _conflict(user, d, c)
    return packed(request, day_out(user, d, res["rows"], batch=res["batch"], removed=res["removed"]))


@router.post("/plan/{day}/split")
def plan_split(day: str, body: SplitIn, request: Request, user: dict = Depends(tc.editor)):
    return _hand(day, request, user, lambda dd: sheet.split(tc.refs(user["org_id"]), dd, body.id, tc.actor(user), body.n))


@router.post("/plan/{day}/join")
def plan_join(day: str, body: JoinIn, request: Request, user: dict = Depends(tc.editor)):
    return _hand(day, request, user, lambda dd: sheet.join(tc.refs(user["org_id"]), dd, body.ids, tc.actor(user)))


class CheckIn(BaseModel):
    changes: list[dict] = Field(..., max_length=1200)


@router.post("/plan/{day}/check")
def plan_check(day: str, body: CheckIn, request: Request, user: dict = Depends(tc.editor)):
    """What the plan's problems would be with these changes (nothing is saved)."""
    d = tp.get_day(user["org_id"], _day(day))
    ghost = tp.Day(user["org_id"], d.day)
    ghost.rows = {i: dict(r) for i, r in d.rows.items()}
    for c in body.changes:
        if c.get("id") in ghost.rows:
            ghost.rows[c["id"]].update({k: v for k, v in (c.get("set") or {}).items() if k in tp.USER_FIELDS})
    r = tc.refs(user["org_id"])
    iss = tp.issues(r, ghost)
    return packed(request, {"issues": iss, "counts": rules.counts(list(ghost.rows.values()), iss)})


class BatchIn(BaseModel):
    batch: str


@router.post("/plan/{day}/revert")
def plan_revert(day: str, body: BatchIn, request: Request, user: dict = Depends(tc.editor)):
    dd = _day(day)
    d = tp.get_day(user["org_id"], dd)
    imp_ = tc.rows(supabase.table("tr_imports").select("id").eq("org_id", user["org_id"]).eq("batch_id", body.batch).limit(1)) if tc.refs(user["org_id"]).sites else []
    if imp_:                                             # a sheet comes out whole, from both of its plan days
        sheet.undo(tc.refs(user["org_id"]), user, imp_[0]["id"])
        d = tp.get_day(user["org_id"], dd)
        return packed(request, day_out(user, d, batch=body.batch, ids=list(d.rows)))
    try:
        res = tp.revert(user["org_id"], dd, body.batch, tc.actor(user))
    except tp.Conflict as c:
        raise _conflict(user, d, c)
    return packed(request, day_out(user, d, res["rows"], batch=res["batch"], removed=res["removed"]))


@router.get("/plan/{day}/history")
def plan_history(day: str, request: Request, user: dict = Depends(tc.caller), row: Optional[str] = None):
    q = supabase.table("tr_changes").select("id, plan_id, batch_id, actor_id, actor_name, source, note, before, after, at, reverted_by") \
        .eq("org_id", user["org_id"]).eq("plan_date", _day(day).isoformat())
    if row:
        q = q.eq("plan_id", row)
    return packed(request, {"changes": tc.rows(q.order("id", desc=True).limit(600))})


class IdsIn(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=600)
    limit: int = Field(3, ge=1, le=12)


@router.post("/plan/{day}/suggest")
def plan_suggest(day: str, body: IdsIn, request: Request, user: dict = Depends(tc.caller)):
    """Only when asked: who could take these uncovered trips, and why."""
    return packed(request, tp.suggest(tc.refs(user["org_id"]), tp.get_day(user["org_id"], _day(day)), body.ids, body.limit))


class DistIn(BaseModel):
    ids: Optional[list[str]] = None
    what: Literal["empty", "all"] = "empty"


@router.post("/plan/{day}/distribute")
def plan_distribute(day: str, body: DistIn, request: Request, user: dict = Depends(tc.editor)):
    """The optional 'fill for me' tool: a proposal to look at, never applied here."""
    d = tp.get_day(user["org_id"], _day(day))
    r = tc.refs(user["org_id"])
    rows = list(d.rows.values())
    target = {x["id"] for x in rows if x["status"] == "planned" and (body.ids is None or x["id"] in body.ids)
              and (body.what == "all" or not x.get("driver_id") or not x.get("vehicle_id")) and not x.get("trip_id")}
    got = rules.distribute(rows, target, **tp.kw(r, d))
    changes = []
    for g in got:
        for i in g["ids"]:
            c = tp._diff(d, d.rows[i], {"driver_id": g["driver_id"], "vehicle_id": g["vehicle_id"] or d.rows[i].get("vehicle_id")}, ("driver_id", "vehicle_id"))
            if c:
                changes.append(c)
    return packed(request, {"proposals": got, "changes": changes, "left": [i for i in target if not any(i in g["ids"] for g in got)]})


class PasteIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=40_000)


@router.post("/plan/{day}/paste")
def plan_paste(day: str, body: PasteIn, request: Request, user: dict = Depends(tc.editor)):
    d = tp.get_day(user["org_id"], _day(day))
    return packed(request, {"items": paste.parse(body.text, tc.refs(user["org_id"]), list(d.rows.values()))})


class LikeIn(BaseModel):
    from_date: Optional[date] = None
    template_id: Optional[str] = None


@router.post("/plan/{day}/like")
def plan_like(day: str, body: LikeIn, request: Request, user: dict = Depends(tc.editor)):
    """The changes that would make this day like another day or a saved template."""
    d = tp.prepare(user["org_id"], _day(day))
    r = tc.refs(user["org_id"])
    if body.template_id:
        t = tc.rows(supabase.table("tr_templates").select("*").eq("id", body.template_id).eq("org_id", user["org_id"]).limit(1))
        tc.need(bool(t), 404, "Template not found.")
        return packed(request, tp.from_template(r, d, t[0]))
    tc.need(body.from_date is not None, 400, "Choose a day.")
    return packed(request, tp.from_day(r, d, body.from_date))


@router.get("/plan-days")
def plan_days(user: dict = Depends(tc.caller)):
    """The last published days (to start from, or to copy)."""
    rows = tc.rows(supabase.table("tr_days").select("plan_date, published_at, note").eq("org_id", user["org_id"]).not_.is_("published_at", "null")
                   .lte("plan_date", (tc.today() + timedelta(days=1)).isoformat()).order("plan_date", desc=True).limit(45))
    return {"days": rows}


class StartIn(BaseModel):
    from_date: Optional[date] = None


@router.post("/plan/{day}/start-from")
def plan_start(day: str, body: StartIn, request: Request, user: dict = Depends(tc.editor)):
    """Start this (unpublished) day from another published day; rows already changed by hand stay."""
    dd = _day(day)
    d = tp.get_day(user["org_id"], dd)
    if d.meta.get("published_at"):
        raise tc.bad("نُشرت هذه الخطة. استخدم «انسخ من يوم» بدلًا من ذلك.", "This plan is published. Use “Copy a day” instead.", 409)
    m = {**(d.meta.get("meta") or {}), "chosen": bool(body.from_date)}
    supabase.table("tr_days").upsert({"org_id": user["org_id"], "plan_date": dd.isoformat(), "meta": m,
                                      "source_date": body.from_date.isoformat() if body.from_date else None}).execute()
    d.read()
    return packed(request, day_out(user, tp.prepare(user["org_id"], dd, source=body.from_date)))


class PublishIn(BaseModel):
    ids: Optional[list[str]] = None


@router.post("/plan/{day}/publish")
def plan_publish(day: str, body: PublishIn, request: Request, user: dict = Depends(tc.editor)):
    dd = _day(day)
    d = tp.prepare(user["org_id"], dd)
    tc.need(bool(d.rows), 400, "There is nothing to publish.")
    res = tp.publish(user["org_id"], dd, tc.actor(user), body.ids)
    return packed(request, day_out(user, tp.get_day(user["org_id"], dd), result=res))


# ── templates ───────────────────────────────────────────────────────────────
class TemplateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    note: Optional[str] = Field(None, max_length=300)
    from_date: Optional[date] = None


@router.get("/templates")
def templates(user: dict = Depends(tc.caller)):
    got = tc.rows(supabase.table("tr_templates").select("id, name, note, created_at, updated_at, rows").eq("org_id", user["org_id"]).order("name"))
    return {"templates": [{**{k: v for k, v in t.items() if k != "rows"}, "n": len(t["rows"] or [])} for t in got]}


@router.post("/templates")
def template_add(body: TemplateIn, user: dict = Depends(tc.editor)):
    tc.need(body.from_date is not None, 400, "Choose the day to save.")
    d = tp.prepare(user["org_id"], body.from_date)
    row = supabase.table("tr_templates").insert({"org_id": user["org_id"], "name": tc.clean(body.name), "note": tc.clean(body.note) or None,
                                                 "rows": tp.template_rows(d), "created_by": user["id"]}).execute().data[0]
    return {"id": row["id"]}


@router.delete("/templates/{tid}")
def template_drop(tid: str, user: dict = Depends(tc.editor)):
    supabase.table("tr_templates").delete().eq("id", tid).eq("org_id", user["org_id"]).execute()
    return {"ok": True}


# ── confirmations: resend, call, WhatsApp ───────────────────────────────────
class RemindIn(BaseModel):
    driver_ids: list[str] = Field(..., min_length=1, max_length=300)


def _of_drivers(d: tp.Day, ids: list) -> dict:
    out: dict = {}
    for r in d.rows.values():
        if r.get("driver_id") in ids and r["status"] == "planned" and r.get("pub"):
            out.setdefault(r["driver_id"], []).append(r)
    return out


@router.post("/plan/{day}/remind")
def plan_remind(day: str, body: RemindIn, user: dict = Depends(tc.editor)):
    """Ask again: a phone notification, and WhatsApp when it is connected."""
    dd = _day(day)
    r = tc.refs(user["org_id"])
    per = _of_drivers(tp.get_day(user["org_id"], dd), body.driver_ids)
    tc.need(bool(per), 404, "Nothing was published to these drivers.")
    push = msgs.push(r, dd, list(per), "reminder")
    wa = msgs.whatsapp(r, dd, "reminder", per, user["id"]) if msgs.wa_state(r)["active"] else {"active": False, "sent": 0}
    msgs.notices(r, dd, [{"driver_id": k, "plan_id": v[0]["id"], "kind": "reminder"} for k, v in per.items()])
    return {"push": {"devices": push.get("devices", 0), "sent": push.get("sent", 0)}, "whatsapp": wa, "drivers": len(per)}


@router.get("/plan/{day}/whatsapp/{did}")
def plan_wa(day: str, did: str, user: dict = Depends(tc.caller), kind: Literal["publish", "change", "reminder", "cancel"] = "publish"):
    """The exact message for one driver, and the same text ready on the office's own WhatsApp."""
    dd = _day(day)
    r = tc.refs(user["org_id"])
    tc.need(did in r.drivers, 404, "Driver not found.")
    rows = [x for x in tp.get_day(user["org_id"], dd).rows.values() if x.get("driver_id") == did and x["status"] == "planned"]
    link = msgs.wa_link(r, dd, kind, did, rows)
    if link["url"] and texts.held_back(user["org_id"], dd, did, rows):
        link = {**link, "url": None, "held": True}           # a sheet's day is confirmed first (Confirm and send, on the plan page)
    api = msgs.fill(msgs.KIND_TEMPLATE[kind], msgs.whatsapp_params(r.drivers[did], dd, rows, r))
    sent = tc.rows(supabase.table("tr_messages").select("channel, kind, status, reason, created_at, body").eq("org_id", user["org_id"]).eq("driver_id", did)
                   .eq("plan_date", dd.isoformat()).order("created_at", desc=True).limit(12))
    return {"channel": msgs.wa_state(r), "link": link, "api_text": api, "log": sent, "trips": len(rows)}


@router.post("/plan/{day}/whatsapp/{did}/opened")
def plan_wa_opened(day: str, did: str, user: dict = Depends(tc.editor), kind: Literal["publish", "change", "reminder", "cancel"] = "publish"):
    dd = _day(day)
    r = tc.refs(user["org_id"])
    tc.need(did in r.drivers, 404, "Driver not found.")
    rows = [x for x in tp.get_day(user["org_id"], dd).rows.values() if x.get("driver_id") == did and x["status"] == "planned"]
    if texts.held_back(user["org_id"], dd, did, rows):
        raise tc.bad("أكّد توزيع اليوم أولًا، ثم أرسل رسائله.", "Confirm the day first, then send its messages.", 409)
    msgs.log_opened(user["org_id"], dd, did, [x["id"] for x in rows], kind, msgs.wa_link(r, dd, kind, did, rows)["text"], user["id"])
    return {"ok": True}


@router.get("/messages")
def message_log(request: Request, user: dict = Depends(tc.caller), day: Optional[date] = None, limit: int = 200):
    q = supabase.table("tr_messages").select("id, driver_id, plan_date, channel, kind, body, status, reason, created_at, updated_at").eq("org_id", user["org_id"])
    if day:
        q = q.eq("plan_date", day.isoformat())
    return packed(request, {"messages": tc.rows(q.order("created_at", desc=True).limit(max(1, min(500, limit))))})


class ProblemIn(BaseModel):
    note: Optional[str] = Field(None, max_length=300)


@router.post("/plan/{day}/rows/{rid}/problem-done")
def problem_done(day: str, rid: str, body: ProblemIn, request: Request, user: dict = Depends(tc.editor)):
    """The office dealt with a problem the driver reported (without changing the driver)."""
    d = tp.get_day(user["org_id"], _day(day))
    r = d.rows.get(rid)
    tc.need(r is not None and bool(r.get("problem")), 404, "No problem on this trip.")
    res = tp.set_fields(user["org_id"], d.day, [{"id": rid, "set": {"problem": {**r["problem"], "resolved_at": tc.now_utc().isoformat(), "resolved_by": user["id"],
                                                                                 "resolution": tc.clean(body.note) or None}}}],
                        who=tc.actor(user), source="manual", log_it=True, note="problem_done")
    return packed(request, day_out(user, d, res["rows"]))


@router.post("/plan/{day}/rows/{rid}/confirm-by-phone")
def confirm_by_phone(day: str, rid: str, request: Request, user: dict = Depends(tc.editor)):
    """The driver said yes on the phone: recorded as the office's word, not as the app's."""
    d = tp.get_day(user["org_id"], _day(day))
    r = d.rows.get(rid)
    tc.need(r is not None and bool(r.get("pub")) and bool(r.get("driver_id")), 404, "This trip is not published.")
    now = tc.now_utc().isoformat()
    ch = [{"id": x["id"], "set": {"confirmed_at": now, "seen_at": x.get("seen_at") or now, "facts": {**(x.get("facts") or {}), "confirmed_by": "phone"}}}
          for x in d.rows.values() if x.get("driver_id") == r["driver_id"] and x.get("pub") and x["status"] == "planned" and not x.get("confirmed_at")]
    if ch:
        res = tp.set_fields(user["org_id"], d.day, ch, who=tc.actor(user), source="manual", log_it=True, note="confirmed_by_phone")
        return packed(request, day_out(user, d, res["rows"]))
    return packed(request, day_out(user, d, []))


# ── settings and the team ───────────────────────────────────────────────────
@router.get("/settings")
def settings_get(user: dict = Depends(tc.caller)):
    r = tc.refs(user["org_id"])
    demo = [x for x in r.lines.values() if x["active"]][:1]
    sample = None
    if demo:
        run = next(iter(r.runs_of.get(demo[0]["id"], [])), None)
        if run:
            row = {**run, "line_id": demo[0]["id"], "vehicle_id": demo[0].get("default_vehicle_id") or next(iter(r.vehicles), None), "name": None}
            d = r.drivers.get(demo[0].get("default_driver_id")) or next(iter(r.drivers.values()), {"name": "أحمد"})
            sample = {k: msgs.fill(k, msgs.whatsapp_params(d, tc.today() + timedelta(days=1), [row], r)) for k in msgs.TEMPLATES}
    return {"settings": tc.settings(user["org_id"]), "defaults": tc.DEFAULTS, "bounds": tc.BOUNDS, "whatsapp": {**msgs.wa_state(r), "preview": sample, "templates": msgs.TEMPLATES}}


@router.put("/settings")
def settings_put(body: dict, user: dict = Depends(tc.admin)):
    patch = {k: v for k, v in body.items() if k in tc.DEFAULTS}
    if isinstance(patch.get("whatsapp"), dict):
        patch["whatsapp"] = {k: (bool(v) if k != "remind_min" else max(15, min(600, int(v)))) for k, v in patch["whatsapp"].items() if k in tc.DEFAULTS["whatsapp"]}
    return {"settings": tc.save_settings(user["org_id"], patch, user["id"])}


ROLE_PERMS = {"manager": ["manage_users", "manage_drivers", "manage_vehicles", "manage_routes", "manage_trips", "view_tracking", "view_reports", "manage_settings"],
              "dispatcher": ["manage_drivers", "manage_vehicles", "manage_routes", "manage_trips", "view_tracking", "view_reports"],
              "viewer": ["view_tracking", "view_reports"]}


@router.get("/team")
def team(user: dict = Depends(tc.admin)):
    return {"team": tc.rows(supabase.table("profiles").select("id, name, username, role, phone, is_active, created_at").eq("org_id", user["org_id"])
                            .in_("role", list(tc.STAFF)).order("created_at")), "slug": tc.refs(user["org_id"]).org.get("slug")}


class TeamIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    username: str = Field(..., min_length=2, max_length=60, pattern=r"^[A-Za-z0-9._\-]+$")
    role: Literal["manager", "dispatcher", "viewer"]
    phone: Optional[str] = None


@router.post("/team")
def team_add(body: TeamIn, user: dict = Depends(tc.admin)):
    """A new office user. The password is made here and shown once."""
    if body.role == "manager" and user["role"] != "owner":
        raise tc.bad("صاحب الشركة فقط يضيف مديرًا.", "Only the owner can add a manager.", 403)
    from account_reset import generate_password
    from utils import synthesize_login_email
    pw = generate_password()
    uname = body.username.strip().lower()
    email = synthesize_login_email(uname, user["org_id"])
    if tc.rows(supabase.table("profiles").select("id").eq("org_id", user["org_id"]).eq("username", uname).limit(1)):
        raise tc.bad("اسم المستخدم مستخدم من قبل.", "This username is taken.", 409)
    try:
        uid = supabase.auth.admin.create_user({"email": email, "password": pw, "email_confirm": True}).user.id
    except Exception:
        raise tc.bad("تعذر إنشاء الحساب. جرّب اسم مستخدم آخر.", "The account could not be created. Try another username.", 409)
    try:
        supabase.table("profiles").insert({"id": uid, "org_id": user["org_id"], "name": tc.clean(body.name), "email": email, "username": uname, "role": body.role,
                                           "phone": tc.norm_phone(body.phone), "permissions": {k: True for k in ROLE_PERMS[body.role]}, "is_active": True}).execute()
    except Exception:
        supabase.auth.admin.delete_user(uid)
        raise tc.bad("تعذر حفظ المستخدم.", "The user could not be saved.", 502)
    return {"id": uid, "login": f"{uname}@{tc.refs(user['org_id']).org.get('slug')}", "password": pw}


class TeamEdit(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    role: Optional[Literal["manager", "dispatcher", "viewer"]] = None
    is_active: Optional[bool] = None


@router.patch("/team/{uid}")
def team_edit(uid: str, body: TeamEdit, user: dict = Depends(tc.admin)):
    t = tc.rows(supabase.table("profiles").select("id, role").eq("id", uid).eq("org_id", user["org_id"]).limit(1))
    tc.need(bool(t) and t[0]["role"] in tc.STAFF, 404, "User not found.")
    if t[0]["role"] == "owner" or uid == user["id"]:
        raise tc.bad("لا يمكن تعديل هذا الحساب من هنا.", "This account cannot be changed here.", 403)
    if user["role"] != "owner" and (t[0]["role"] == "manager" or body.role == "manager"):
        raise tc.bad("صاحب الشركة فقط يعدّل المديرين.", "Only the owner can change managers.", 403)
    f = body.model_dump(exclude_unset=True)
    if f.get("role"):
        f["permissions"] = {k: True for k in ROLE_PERMS[f["role"]]}
    if f:
        supabase.table("profiles").update(f).eq("id", uid).eq("org_id", user["org_id"]).execute()
    return {"ok": True}


@router.post("/team/{uid}/password")
def team_password(uid: str, user: dict = Depends(tc.admin)):
    import account_reset
    t = tc.rows(supabase.table("profiles").select("*").eq("id", uid).eq("org_id", user["org_id"]).limit(1))
    tc.need(bool(t) and t[0]["role"] in tc.STAFF, 404, "User not found.")
    if t[0]["role"] == "owner" or (t[0]["role"] == "manager" and user["role"] != "owner"):
        raise tc.bad("لا يمكن تغيير كلمة مرور هذا الحساب من هنا.", "This password cannot be changed here.", 403)
    return account_reset.reset(t[0], actor_id=user["id"], actor_kind=user["role"])


def moment(v: Optional[str]) -> datetime:
    """A time a phone sent, never in the future and never older than three days."""
    now = tc.now_utc()
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else now
        t = t if t.tzinfo else t.replace(tzinfo=now.tzinfo)
    except ValueError:
        t = now
    return min(now, max(t, now - timedelta(days=3)))
