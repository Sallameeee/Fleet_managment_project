"""Alert delivery for dashboard people (study roadmap item 4; alert_delivery.py).

  GET   /notify/me                   my notification state: channels ready, my
                                     choices (and the org defaults), my devices,
                                     my recent notifications, the choices offered
  PUT   /notify/me/prefs             change my choices (types, channels,
                                     summary frequency, quiet hours)
  POST  /notify/push/subscribe       this browser turned notifications on
  POST  /notify/push/unsubscribe     ... and off
  POST  /notify/push/renew           the browser replaced its subscription (no
                                     sign-in: proven by the old endpoint)
  POST  /notify/receipt              from the service worker: delivered /
                                     shown_in_app / opened / ack (signed per delivery)
  POST  /notify/test                 send me a test on every device + email
  GET   /notify/deliveries           outcomes of given deliveries (the test card)
  POST  /notify/seen/{event_id}      the alert panel was opened (acknowledges it)
  GET   /notify/org                  the org's defaults + who has what (owners)
  PUT   /notify/org                  change the org's defaults (manage_settings)
  GET   /notify/log                  recent deliveries of the org (manage_settings)

Org-scoped; the same code for School and University — the defaults,
recipients and wording come from the org's module (notify_policy).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

import alert_delivery as ad
import notify_channels as nch
import notify_policy as np_
from alert_text import type_label
from auth import get_current_user, require_permission
from database import supabase

router = APIRouter(prefix="/notify", tags=["notify"])
# No sign-in (the browser's service worker calls these): each is proven by
# itself — a per-delivery signed token, or the old subscription endpoint.
public = APIRouter(prefix="/notify", tags=["notify"])


def _staff_user(current_user: dict = Depends(get_current_user)) -> dict:
    if current_user.get("role") not in np_.STAFF_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dashboard accounts only.")
    return current_user


def _ready() -> None:
    if not ad.available():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Notifications are not set up yet (migration 065).")


def _options(module: str) -> dict:
    words = {
        "1h": ("Every hour", "كل ساعة"), "2h": ("Every 2 hours", "كل ساعتين"), "4h": ("Every 4 hours", "كل ٤ ساعات"),
        "daily": ("Once a day (6 PM)", "مرة يوميًا (٦ م)"), "off": ("No summary", "بلا ملخص"),
    }
    return {
        "types": [{"type": t, "label": type_label(t), "label_ar": type_label(t, "ar"), "safety": t in np_.SAFETY}
                  for t in np_.URGENT_TYPES],
        "digest_every": [{"value": k, "label": v[0], "label_ar": v[1]} for k, v in words.items()],
        "breakthrough": ["safety", "all", "none"],
        "roles": list(np_.STAFF_ROLES),
        "module": module,
        "onboard_types": list(np_.SAFETY) if module == "school" else [],
    }


def _config() -> dict:
    st = nch.status()
    key = None
    if st.get("web_push"):
        try:
            key = nch.vapid_public_key()
        except Exception:
            key = None
    import report_mailer
    return {"web_push": bool(key), "vapid_public_key": key, "email": st.get("email", False),
            "email_provider": report_mailer.provider() if st.get("email") else None,
            "mobile_push": st.get("mobile_push", False), "sms": st.get("sms", False), "whatsapp": st.get("whatsapp", False),
            "delivery": ad.enabled()}


def _sub_public(r: dict) -> dict:
    return {k: r.get(k) for k in ("id", "label", "lang", "created_at", "last_seen_at", "last_ok_at", "last_error", "disabled_at", "disabled_reason")}


@router.get("/me")
def my_notify(current_user: dict = Depends(_staff_user)):
    _ready()
    org_id = current_user["org_id"]
    module = np_._module(ad.org_info(org_id).get("module"))
    pol = ad.policy_for(org_id)
    row = ad.prefs_rows([current_user["id"]]).get(current_user["id"]) or {}
    subs = (supabase.table("push_subscriptions").select("*").eq("user_id", current_user["id"])
            .order("created_at", desc=True).limit(20).execute().data or [])
    devs = (supabase.table("mobile_devices").select("id, platform, app_version, lang, created_at, last_seen_at, last_ok_at, disabled_at")
            .eq("user_id", current_user["id"]).order("created_at", desc=True).limit(20).execute().data or [])
    recent = (supabase.table(ad.TABLE).select(ad.PUBLIC_COLS).eq("user_id", current_user["id"])
              .order("created_at", desc=True).limit(15).execute().data or [])
    return {
        "config": _config(),
        "prefs": np_.person_prefs(row.get("prefs"), pol, current_user.get("role")),
        "defaults": np_.person_prefs(None, pol, current_user.get("role")),
        "last_digest_at": row.get("last_digest_at"),
        "email": current_user.get("email"),
        "role": current_user.get("role"),
        "policy": pol,
        "options": _options(module),
        "devices": [_sub_public(s) for s in subs],
        "phones": devs,
        "recent": [ad._public(r) for r in recent],
    }


class PrefsIn(BaseModel):
    urgent: Optional[bool] = None
    channels: Optional[dict] = None
    types_off: Optional[List[str]] = None
    digest_every: Optional[str] = None
    quiet: Optional[dict] = None
    reset: bool = False


@router.put("/me/prefs")
def save_my_prefs(body: PrefsIn, current_user: dict = Depends(_staff_user)):
    _ready()
    uid, org_id = current_user["id"], current_user["org_id"]
    if body.reset:
        new = {}
    else:
        cur = (ad.prefs_rows([uid]).get(uid) or {}).get("prefs") or {}
        patch = np_.clean_person_patch(body.model_dump(exclude_none=True, exclude={"reset"}))
        if "digest_every" in patch and patch["digest_every"] not in np_.DIGEST_EVERY:
            raise HTTPException(status_code=400, detail="Unknown summary frequency.")
        new = {**cur, **patch}
    supabase.table("notify_prefs").upsert({"user_id": uid, "org_id": org_id, "prefs": new,
                                          "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="user_id").execute()
    return {"prefs": np_.person_prefs(new, ad.policy_for(org_id), current_user.get("role"))}


class SubIn(BaseModel):
    endpoint: str = Field(..., min_length=10, max_length=2000)
    keys: dict
    lang: Optional[str] = "ar"
    label: Optional[str] = Field(None, max_length=120)


def _clean_sub(body: SubIn) -> dict:
    p256dh, auth = (body.keys or {}).get("p256dh"), (body.keys or {}).get("auth")
    if not body.endpoint.startswith("https://") or not p256dh or not auth:
        raise HTTPException(status_code=400, detail="This is not a valid push subscription.")
    try:
        if len(nch._unb64u(p256dh)) != 65 or len(nch._unb64u(auth)) < 12:
            raise ValueError
    except Exception:
        raise HTTPException(status_code=400, detail="This is not a valid push subscription.")
    return {"endpoint": body.endpoint, "p256dh": p256dh, "auth": auth, "lang": "en" if body.lang == "en" else "ar"}


@router.post("/push/subscribe")
def push_subscribe(body: SubIn, request: Request, current_user: dict = Depends(_staff_user)):
    """Turn notifications on for this browser (or refresh it: the same endpoint
    is updated, never duplicated). The device's language is kept."""
    _ready()
    row = {**_clean_sub(body), "org_id": current_user["org_id"], "user_id": current_user["id"],
           "label": (body.label or "").strip() or None, "user_agent": (request.headers.get("user-agent") or "")[:300],
           "origin": (request.headers.get("origin") or "")[:200] or None, "last_seen_at": datetime.now(timezone.utc).isoformat(),
           "disabled_at": None, "disabled_reason": None, "failures": 0}
    res = supabase.table("push_subscriptions").upsert(row, on_conflict="endpoint").execute().data or []
    return {"device": _sub_public(res[0]) if res else None}


class UnsubIn(BaseModel):
    endpoint: str


@router.post("/push/unsubscribe")
def push_unsubscribe(body: UnsubIn, current_user: dict = Depends(_staff_user)):
    _ready()
    supabase.table("push_subscriptions").update({"disabled_at": datetime.now(timezone.utc).isoformat(),
                                                 "disabled_reason": "turned off by the person"}) \
        .eq("endpoint", body.endpoint).eq("user_id", current_user["id"]).execute()
    return {"ok": True}


class RenewIn(BaseModel):
    old_endpoint: str
    subscription: SubIn


@public.post("/push/renew")
def push_renew(body: RenewIn):
    """The browser rotated its subscription while no page was open. The old
    endpoint (an unguessable capability URL) proves who it is."""
    _ready()
    new = _clean_sub(body.subscription)
    rows = supabase.table("push_subscriptions").select("id").eq("endpoint", body.old_endpoint).limit(1).execute().data or []
    if not rows:
        return {"ok": False}
    supabase.table("push_subscriptions").update({**new, "disabled_at": None, "failures": 0,
                                                 "last_seen_at": datetime.now(timezone.utc).isoformat()}).eq("id", rows[0]["id"]).execute()
    return {"ok": True}


class ReceiptIn(BaseModel):
    d: str
    k: str
    what: str = Field(..., pattern="^(delivered|shown_in_app|opened|ack)$")


@public.post("/receipt")
def push_receipt(body: ReceiptIn):
    _ready()
    return ad.receipt(body.d, body.k, body.what)


class TestIn(BaseModel):
    channels: Optional[List[str]] = None


@router.post("/test")
def send_test(body: TestIn = TestIn(), current_user: dict = Depends(_staff_user)):
    """Send me a test now: every browser / phone I turned on, and my email."""
    _ready()
    rows = ad.send_test(current_user, channels=body.channels)
    return {"rows": [ad._public(r) for r in rows], "config": _config()}


@router.get("/deliveries")
def deliveries(ids: str = Query(..., max_length=4000), current_user: dict = Depends(_staff_user)):
    want = [x for x in ids.split(",") if x][:50]
    rows = (supabase.table(ad.TABLE).select(ad.PUBLIC_COLS).eq("org_id", current_user["org_id"]).in_("id", want)
            .execute().data or []) if want else []
    return {"rows": [ad._public(r) for r in rows]}


@router.post("/seen/{event_id}")
def seen(event_id: str, current_user: dict = Depends(_staff_user)):
    """The alert panel was opened: this person saw it (stops the email safety
    net and the escalation for everyone)."""
    if not ad.available():
        return {"first": False}
    return {"first": ad.seen_in_dashboard(current_user["org_id"], event_id, current_user)}


SETTINGS = require_permission("manage_settings")


@router.get("/org")
def org_notify(current_user: dict = Depends(_staff_user)):
    """The org's defaults, and for each person: role, urgent on/off, devices, email."""
    _ready()
    org_id = current_user["org_id"]
    module = np_._module(ad.org_info(org_id).get("module"))
    pol = ad.policy_for(org_id)
    people = ad.staff(org_id)
    ids = [p["id"] for p in people]
    prefs = ad.prefs_rows(ids)
    subs, devs = ad.subs_of(ids), ad.devices_of(ids)
    can_edit = current_user.get("role") == "owner" or (current_user.get("permissions") or {}).get("manage_settings") is True
    out = []
    for p in people:
        pr = np_.person_prefs((prefs.get(p["id"]) or {}).get("prefs"), pol, p.get("role"))
        out.append({"id": p["id"], "name": p.get("name"), "role": p.get("role"), "has_email": bool(p.get("email")),
                    "urgent": pr["urgent"], "digest_every": pr["digest_every"], "push": pr["channels"]["push"],
                    "email_on": pr["channels"]["email"], "devices": len(subs.get(p["id"], [])) + len(devs.get(p["id"], [])),
                    "custom": pr["custom"]})
    return {"policy": pol, "saved": ad.saved_policy(org_id), "defaults": np_.org_policy(None, module), "people": out,
            "options": _options(module), "config": _config(), "can_edit": can_edit}


@router.put("/org")
def save_org_notify(body: dict, current_user: dict = Depends(SETTINGS)):
    _ready()
    org_id = current_user["org_id"]
    if body.get("reset"):
        new = {}
    else:
        new = {**ad.saved_policy(org_id), **np_.clean_org_patch(body)}
    module = ad.org_info(org_id).get("module")
    eff = np_.org_policy(new, module)
    if not eff["urgent_roles"]:
        raise HTTPException(status_code=400, detail="At least one role must receive urgent alerts.")
    supabase.table("notify_org_policy").upsert({
        "org_id": org_id, "policy": new, "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": current_user["id"], "updated_by_name": current_user.get("name")}, on_conflict="org_id").execute()
    ad.forget(org_id)
    return {"policy": eff, "saved": new}


@router.get("/log")
def org_log(current_user: dict = Depends(SETTINGS), limit: int = Query(60, ge=1, le=300)):
    _ready()
    rows = (supabase.table(ad.TABLE).select(ad.PUBLIC_COLS + ", event_type, trip_id").eq("org_id", current_user["org_id"])
            .order("created_at", desc=True).limit(limit).execute().data or [])
    codes = {}
    for r in rows:
        if r.get("trip_id") and r["trip_id"] not in codes:
            codes[r["trip_id"]] = ad.trip_code(r["trip_id"])
    return {"rows": [{**ad._public(r), "trip_code": codes.get(r.get("trip_id"))} for r in rows]}
