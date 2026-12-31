"""TRANSPORT MODULE — telling drivers about their plan.

Three ways, each one honest about what happened:
  app       the plan in the driver app + one notice per change (tr_notices)
  push      the phone notification (Firebase, the shared sender), when configured
  WhatsApp  the official Meta Cloud API, automatically on publish (setting, on by
            default; or only drivers who have not confirmed). INACTIVE until Meta
            credentials exist: rows are stored as 'inactive', never as 'sent'.
            Until then the office can open the same text on its own WhatsApp
            (wa.me link); that is logged as 'opened', because we cannot know it
            was sent.

Environment (none set = inactive): WHATSAPP_TOKEN, WHATSAPP_PHONE_ID,
WHATSAPP_APP_SECRET + WHATSAPP_VERIFY_TOKEN (delivery receipts).
Templates to approve in Meta Business (Utility, Arabic): see TEMPLATES.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import urllib.parse
from datetime import date, datetime
from typing import Optional

import httpx

import transport_core as tc
from database import supabase

log = logging.getLogger("transport_msgs")
GRAPH = "https://graph.facebook.com/v21.0"

DAYS_AR = ["الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت"]
MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
# what the vehicles are called in the messages (the pages: FLEET in fleet-dashboard/components/transport/words.tsx)
BUS, CAR, HIRED = "باص", "ملاكي", "خارجي"
DIR_AR = {"in": "ذهاب", "out": "عودة"}
DIR_EN = {"in": "to work", "out": "back home"}

# name -> the exact approved text; {{n}} are filled in order
TEMPLATES = {
    "driver_day_plan": "السلام عليكم {{1}}،\nجدولك يوم {{2}}:\n{{3}}\n\nيُرجى فتح تطبيق RouteMind والضغط على «تم الاستلام».",
    "driver_change": "السلام عليكم {{1}}،\nتغيّر جدولك يوم {{2}}، والجدول الحالي هو:\n{{3}}\n\nيُرجى فتح تطبيق RouteMind والضغط على «تم الاستلام».",
    "driver_cancel": "السلام عليكم {{1}}،\nأُلغي تكليفك يوم {{2}}:\n{{3}}\n\nلا يلزمك التحرك لهذه الرحلة.",
    "driver_reminder": "السلام عليكم {{1}}،\nلم يصلنا تأكيدك لجدول يوم {{2}}:\n{{3}}\n\nيُرجى فتح تطبيق RouteMind والضغط على «تم الاستلام».",
}
KIND_TEMPLATE = {"publish": "driver_day_plan", "change": "driver_change", "cancel": "driver_cancel", "reminder": "driver_reminder",
                 "cover": "driver_change"}


def day_ar(d: date) -> str:
    return f"{DAYS_AR[tc.dow(d)]} {tc.ar_digits(d.day)} {MONTHS_AR[d.month - 1]}"


def day_en(d: date) -> str:
    return d.strftime("%A %d %B").replace(" 0", " ")


# ── the words ───────────────────────────────────────────────────────────────
def trip_line(row: dict, refs: tc.Refs, lang: str = "ar") -> str:
    """'٦:٣٠ ص، خط القرية الذكية (ذهاب)، باص 12، من ميدان الحصري'"""
    line = refs.lines.get(row.get("line_id")) or {}
    v = refs.vehicles.get(row.get("vehicle_id")) or {}
    first = (refs.place(row.get("route_id")) or {}).get("first") or {}
    name = refs.row_name(row)
    site = (refs.sites.get(row.get("site_id")) or {}).get("name") if not line else None
    if site and site != name:                            # a work site's trip: the zone, then where it goes
        name += f"، {site}" if lang == "ar" else f", {site}"
    if lang == "ar":
        out = f"{tc.hm12(row['depart_min'])}، {name} ({DIR_AR[row['direction']]})"
        out += f"، {BUS} {v['no']}" if v else ""
        out += f"، من {first['name']}" if first.get("name") else ""
        return out
    out = f"{tc.hm12(row['depart_min'], 'en')}, {name} ({DIR_EN[row['direction']]})"
    out += f", bus {v['no']}" if v else ""
    out += f", from {first['name']}" if first.get("name") else ""
    return out


def fill(template: str, params: list) -> str:
    t = TEMPLATES[template]
    for i, p in enumerate(params, 1):
        t = t.replace("{{%d}}" % i, p)
    return t


def whatsapp_params(driver: dict, day: date, rows: list, refs: tc.Refs) -> list:
    # Meta does not allow line breaks inside a variable: trips are separated by " | "
    trips = " | ".join(trip_line(r, refs) for r in sorted(rows, key=lambda r: r["depart_min"]))
    return [first_name(driver.get("name")), day_ar(day), trips[:900] or "لا توجد رحلات"]


def first_name(name: Optional[str]) -> str:
    parts = tc.clean(name).split(" ")
    if len(parts) > 1 and parts[0] in ("عبد", "أبو", "ابو"):
        return " ".join(parts[:2])
    return parts[0] if parts and parts[0] else "أخي السائق"


# ── WhatsApp ────────────────────────────────────────────────────────────────
def wa_configured() -> bool:
    return bool(os.getenv("WHATSAPP_TOKEN") and os.getenv("WHATSAPP_PHONE_ID"))


def wa_state(refs: tc.Refs) -> dict:
    """What the settings page says about the channel (never 'connected' unless it is)."""
    if refs.org.get("is_demo"):
        return {"active": False, "reason": "demo"}
    if not wa_configured():
        return {"active": False, "reason": "no_credentials"}
    return {"active": True, "reason": None}


def _wa_send(phone: str, template: str, params: list) -> tuple:
    body = {"messaging_product": "whatsapp", "to": phone, "type": "template",
            "template": {"name": template, "language": {"code": "ar"},
                         "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}]}}
    try:
        r = httpx.post(f"{GRAPH}/{os.getenv('WHATSAPP_PHONE_ID')}/messages", json=body, timeout=15,
                       headers={"Authorization": f"Bearer {os.getenv('WHATSAPP_TOKEN')}"})
        data = r.json() if r.content else {}
        if r.status_code == 200 and data.get("messages"):
            return "sent", data["messages"][0].get("id"), None
        return "failed", None, str((data.get("error") or {}).get("message") or r.status_code)[:200]
    except Exception as exc:
        return "failed", None, str(exc)[:200]


def whatsapp(refs: tc.Refs, day: date, kind: str, per_driver: dict, by: Optional[str]) -> dict:
    """Send (or honestly not send) one message per driver. per_driver: {driver_id: rows}."""
    st = wa_state(refs)
    tpl = KIND_TEMPLATE[kind]
    out = {"active": st["active"], "sent": 0, "failed": 0, "not_sent": 0}
    logs = []
    for did, rs in per_driver.items():
        d = refs.drivers.get(did) or {}
        params = whatsapp_params(d, day, rs, refs)
        phone = tc.wa_phone(d.get("phone"))
        status, pid, why = "inactive", None, st["reason"]
        if st["active"]:
            status, pid, why = _wa_send(phone, tpl, params) if phone else ("failed", None, "no_phone")
        out["sent" if status == "sent" else "failed" if status == "failed" else "not_sent"] += 1
        logs.append({"org_id": refs.org_id, "driver_id": did, "plan_date": day.isoformat(), "plan_ids": [r["id"] for r in rs],
                     "channel": "whatsapp", "kind": kind, "body": fill(tpl, params), "status": status, "reason": why, "provider_id": pid,
                     "created_by": by})
    for part in tc.chunks(logs, 200):
        supabase.table("tr_messages").insert(part).execute()
    return out


def wa_link(refs: tc.Refs, day: date, kind: str, did: str, rows: list) -> dict:
    """The same text, ready on the office's own WhatsApp."""
    d = refs.drivers.get(did) or {}
    text = fill(KIND_TEMPLATE[kind], [first_name(d.get("name")), day_ar(day),
                                      "\n".join("• " + trip_line(r, refs) for r in sorted(rows, key=lambda r: r["depart_min"])) or "لا توجد رحلات"])
    phone = tc.wa_phone(d.get("phone"))
    return {"phone": phone, "text": text, "url": wa_url(refs, phone, text)}


def wa_url(refs: tc.Refs, phone: Optional[str], text: str) -> Optional[str]:
    """Demo companies have made-up numbers: WhatsApp opens with the text, and no number that could be a real person's."""
    if refs.org.get("is_demo"):
        return f"https://wa.me/?text={urllib.parse.quote(text)}"
    return f"https://wa.me/{phone}?text={urllib.parse.quote(text)}" if phone else None


def verify_signature(raw: bytes, header: Optional[str]) -> bool:
    secret = os.getenv("WHATSAPP_APP_SECRET")
    if not secret or not header or not header.startswith("sha256="):
        return False
    return hmac.compare_digest(hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(), header[7:])


def on_receipts(payload: dict) -> int:
    """Meta's delivery receipts: sent → delivered → read (never backwards), or failed."""
    order = {"sent": 1, "delivered": 2, "read": 3}
    n = 0
    for e in payload.get("entry") or []:
        for c in e.get("changes") or []:
            for s in ((c.get("value") or {}).get("statuses") or []):
                pid, st = s.get("id"), s.get("status")
                got = tc.rows(supabase.table("tr_messages").select("id, status").eq("provider_id", pid).limit(1)) if pid else []
                if not got or (st in order and order.get(got[0]["status"], 0) >= order[st]):
                    continue
                if st in order or st == "failed":
                    why = ((s.get("errors") or [{}])[0].get("title")) if st == "failed" else None
                    supabase.table("tr_messages").update({"status": st, "reason": why, "updated_at": tc.now_utc().isoformat()}).eq("id", got[0]["id"]).execute()
                    n += 1
    return n


# ── the app ─────────────────────────────────────────────────────────────────
def notices(refs: tc.Refs, day: date, items: list) -> None:
    """items: [{driver_id, plan_id, kind, payload}] — what the driver app must show."""
    if not items:
        return
    data = [{"org_id": refs.org_id, "driver_id": i["driver_id"], "plan_id": i.get("plan_id"), "plan_date": day.isoformat(),
             "kind": i["kind"], "payload": i.get("payload") or {}} for i in items if i.get("driver_id")]
    for part in tc.chunks(data, 200):
        supabase.table("tr_notices").insert(part).execute()


def push(refs: tc.Refs, day: date, driver_ids: list, kind: str, *, body_ar: Optional[str] = None, body_en: Optional[str] = None) -> dict:
    """A phone notification to drivers who use the app. Never raises."""
    ids = [d for d in dict.fromkeys(driver_ids) if d]
    if not ids:
        return {"devices": 0}
    t = {"publish": ("جدولك جاهز", f"جدول يوم {day_ar(day)} متاح الآن. اضغط لتأكيد الاستلام.",
                     "Your plan is ready", f"The plan for {day_en(day)} is ready. Tap to confirm."),
         "change": ("تغيّر جدولك", f"تغيّر جدولك يوم {day_ar(day)}. اضغط لرؤية التغيير.",
                    "Your plan changed", f"Your plan for {day_en(day)} changed. Tap to see it."),
         "cancel": ("أُلغيت رحلة من جدولك", f"أُلغي تكليف من جدولك يوم {day_ar(day)}.",
                    "A trip was cancelled", f"A trip was removed from your plan for {day_en(day)}."),
         "reminder": ("نحتاج تأكيدك", f"لم تؤكد جدول يوم {day_ar(day)} بعد. اضغط لتأكيد الاستلام.",
                      "Please confirm", f"You have not confirmed the plan for {day_en(day)}. Tap to confirm."),
         "stops": ("أُضيفت محطات إلى رحلتك", "أُضيفت محطات إلى خط سيرك. افتح التطبيق لرؤية خط السير الجديد.",
                   "Stops were added", "Stops were added to your trip. Open the app to see the new route.")}[kind]
    try:
        import alert_delivery
        return alert_delivery.send_mobile(refs.org_id, ids, title_ar=t[0], body_ar=body_ar or t[1], title_en=t[2], body_en=body_en or t[3],
                                          kind="transport", data={"screen": "plan", "date": day.isoformat()})
    except Exception as exc:
        log.info("transport push skipped: %s", str(exc)[:120])
        return {"devices": 0, "error": True}


def log_opened(org_id: str, day: date, did: str, ids: list, kind: str, body: str, by: Optional[str]) -> None:
    supabase.table("tr_messages").insert({"org_id": org_id, "driver_id": did, "plan_date": day.isoformat(), "plan_ids": ids,
                                          "channel": "whatsapp_link", "kind": kind, "body": body, "status": "opened", "created_by": by}).execute()


def stamp(v) -> Optional[str]:
    return v.isoformat() if isinstance(v, datetime) else v
