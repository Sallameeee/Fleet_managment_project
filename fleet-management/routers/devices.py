"""Phones of the RouteMind app (any role: driver / supervisor, student,
parent, staff) for mobile push (Firebase Cloud Messaging).

  POST  /devices/register     {token, platform, app_version?, lang?}  — call at
                              sign-in and whenever FCM gives a new token
  POST  /devices/unregister   {token}  — call at sign-out
  GET   /devices/mine         my registered phones
  POST  /devices/test         send a test push to my phones now
  GET   /devices/status       is mobile push configured on the server?

The sending side for the apps is alert_delivery.send_mobile (and
rider_profiles for "who rides this route": School = the parents, University =
the students). Works before Firebase is configured: devices are kept, and
sends are recorded as "not configured" until FCM_SERVICE_ACCOUNT is set.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import alert_delivery as ad
import notify_channels as nch
from auth import get_current_user
from database import supabase

router = APIRouter(prefix="/devices", tags=["devices"])


class RegisterIn(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)
    platform: str = Field("android", pattern="^(android|ios)$")
    app_version: Optional[str] = Field(None, max_length=40)
    lang: Optional[str] = "ar"


class TokenIn(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)


def _ready() -> None:
    if not ad.available():
        raise HTTPException(status_code=503, detail="Device registration is not set up yet (migration 065).")


@router.post("/register")
def register(body: RegisterIn, current_user: dict = Depends(get_current_user)):
    """Register (or move) this phone's push token to the signed-in person. A
    token belongs to ONE person: signing in as someone else on the same phone
    moves it, so nobody gets another person's notifications."""
    _ready()
    now = datetime.now(timezone.utc).isoformat()
    row = {"token": body.token, "user_id": current_user["id"], "org_id": current_user.get("org_id"),
           "role": current_user.get("role"), "platform": body.platform, "app_version": body.app_version,
           "lang": "en" if body.lang == "en" else "ar", "last_seen_at": now, "disabled_at": None,
           "disabled_reason": None, "failures": 0}
    res = supabase.table("mobile_devices").upsert(row, on_conflict="token").execute().data or []
    return {"device_id": res[0]["id"] if res else None, "push_configured": nch.channel("mobile_push").configured()}


@router.post("/unregister")
def unregister(body: TokenIn, current_user: dict = Depends(get_current_user)):
    _ready()
    supabase.table("mobile_devices").update({"disabled_at": datetime.now(timezone.utc).isoformat(),
                                             "disabled_reason": "signed out"}) \
        .eq("token", body.token).eq("user_id", current_user["id"]).execute()
    return {"ok": True}


@router.get("/mine")
def mine(current_user: dict = Depends(get_current_user)):
    _ready()
    rows = (supabase.table("mobile_devices").select("id, platform, app_version, lang, created_at, last_seen_at, last_ok_at, last_error, disabled_at")
            .eq("user_id", current_user["id"]).order("created_at", desc=True).limit(20).execute().data or [])
    return {"devices": rows, "push_configured": nch.channel("mobile_push").configured()}


@router.post("/test")
def test(current_user: dict = Depends(get_current_user)):
    _ready()
    if not current_user.get("org_id"):
        raise HTTPException(status_code=400, detail="No organisation.")
    r = ad.send_mobile(current_user["org_id"], [current_user["id"]], title_ar="تجربة: الإشعارات تعمل",
                       body_ar="ستصلك الإشعارات على هذا الهاتف.", title_en="Test: notifications work",
                       body_en="Notifications will reach you on this phone.", kind="test",
                       dedup_key=f"mt:{current_user['id']}:{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}")
    return r


@router.get("/status")
def device_status():
    return {"push_configured": nch.channel("mobile_push").configured()}
