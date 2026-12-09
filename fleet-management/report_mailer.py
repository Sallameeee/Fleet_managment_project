"""SCHEDULED REPORTS, actually sent (study item 12).

Admins save schedules on the Reports page (`report_schedules`). This module
finds the schedules that are due, builds the report for the period (the same
`routers/reports._build_report` the Reports page shows, plus the alerts summary
of `alert_insights.digest`), renders it as a PDF, emails it with the summary in
the message body and a link to the dashboard, retries a failed send, and
records every delivery in `report_deliveries` (migration 064).

When is a schedule due (Cairo time, from SEND_HOUR, 07:00)
  daily     every day; the report ends yesterday
  weekly    on Sundays (the Egyptian week starts on Sunday); a missed Sunday is
            caught up later in the same week
  monthly   on the 1st, for the previous calendar month
  The schedule's `period` says how much it covers (today = 1 day, week = the
  7 days, month = 30 days or the previous calendar month for monthly).
  Each (schedule, period) is sent once: a unique key in report_deliveries also
  stops two backend instances from sending the same report.

Retries: up to MAX_ATTEMPTS, waiting RETRY_MIN minutes between attempts; then
the delivery is "failed" and shown as such on the Reports page.

ONE configuration (environment variables; nothing else to change):
  EMAIL_API_KEY    the provider's API key (required to send)
  EMAIL_FROM       the sender, "Name <address>" or just an address the
                   provider has verified
  EMAIL_PROVIDER   brevo (default) | resend
  DASHBOARD_URL    optional: the dashboard's address, for the link in the email
  REPORT_EMAILS    0 switches sending off (on by default)
Without EMAIL_API_KEY nothing is sent; each due report is recorded once as
"skipped: email is not configured" so the Reports page can say so.

Organisation-scoped throughout: a schedule only ever reads its own
organisation's data (School and University alike, never across).
"""
from __future__ import annotations

import base64
import html
import logging
import os
import re
import threading
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Optional

from capacity_logic import LOCAL_TZ
from database import supabase

log = logging.getLogger("report_mailer")

SEND_HOUR = 7
MAX_ATTEMPTS = 4
RETRY_MIN = (5, 15, 60)
LOOP_S = 300
TIMEOUT_S = 30.0
PROVIDERS = {
    "brevo": "https://api.brevo.com/v3/smtp/email",
    "resend": "https://api.resend.com/emails",
}


def enabled() -> bool:
    return os.getenv("REPORT_EMAILS", "1").strip().lower() not in ("0", "false", "off", "no")


def configured() -> bool:
    return bool(os.getenv("EMAIL_API_KEY", "").strip()) and bool(os.getenv("EMAIL_FROM", "").strip())


def provider() -> str:
    p = os.getenv("EMAIL_PROVIDER", "brevo").strip().lower()
    return p if p in PROVIDERS else "brevo"


def status() -> dict:
    """For the Reports page: can scheduled reports go out?"""
    return {"enabled": enabled(), "configured": configured(), "provider": provider() if configured() else None}


# ── when ────────────────────────────────────────────────────────────────────
def _anchor(freq: str, now_local: datetime) -> Optional[date]:
    """The most recent due date (local) whose send time has passed."""
    d = now_local.date()
    if now_local.hour < SEND_HOUR:
        d -= timedelta(days=1)
    if freq == "daily":
        return d
    if freq == "weekly":
        return d - timedelta(days=(d.isoweekday() % 7))  # back to Sunday
    if freq == "monthly":
        return d.replace(day=1)
    return None


def period_for(schedule: dict, anchor: date) -> tuple[date, date]:
    """(from, to) local dates, inclusive; always ends the day before the anchor."""
    end = anchor - timedelta(days=1)
    per = (schedule.get("period") or "week").lower()
    if schedule.get("frequency") == "monthly" and per == "month":
        first = end.replace(day=1)
        return first, end
    days = {"today": 1, "week": 7, "month": 30}.get(per, 7)
    return end - timedelta(days=days - 1), end


def due(schedules: list, now: Optional[datetime] = None) -> list:
    """[(schedule, period_key, d_from, d_to)] that should be sent now."""
    now_local = (now or datetime.now(timezone.utc)).astimezone(LOCAL_TZ)
    out = []
    for s in schedules:
        if not s.get("is_active"):
            continue
        a = _anchor(s.get("frequency") or "", now_local)
        if a is None:
            continue
        created = _dt(s.get("created_at"))
        if created and created.astimezone(LOCAL_TZ).date() > a:
            continue  # created after this period was due: starts with the next one
        d0, d1 = period_for(s, a)
        out.append((s, f"{s.get('frequency')}:{a.isoformat()}", d0, d1))
    return out


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ── what ────────────────────────────────────────────────────────────────────
def build(schedule: dict, d0: date, d1: date) -> dict:
    """{subject, html, text, pdf, filename} for one schedule and period."""
    from routers import reports
    import alert_insights
    org_id = schedule["org_id"]
    org = (supabase.table("organizations").select("name").eq("id", org_id).limit(1).execute().data or [{}])[0]
    org_name = org.get("name") or "Organization"
    types = [t for t in (schedule.get("types") or "").split(",") if t in reports.VALID_TYPES] or ["drivers", "trips"]
    kind = schedule.get("subject_kind") or "all"
    rep = reports._build_report(org_id, org_name, types, d0, d1, "custom",
                                vehicle_id=schedule.get("subject_id") if kind == "vehicle" else None,
                                driver_id=schedule.get("subject_id") if kind == "driver" else None)
    summary = None
    try:
        span = (d1 - d0).days + 1
        if span <= 7:  # the alerts digest covers a day or a week (a month's report has its per-driver counts)
            summary = alert_insights.digest(org_id, "week" if span > 1 else "day", d1)
    except Exception as exc:
        log.info("report digest for %s skipped: %s", org_id, str(exc)[:120])
    pdf = reports._render_pdf(rep, summary)
    name = schedule.get("name") or "Fleet report"
    subject = f"{org_name} — {name} ({d0.isoformat()} → {d1.isoformat()})"
    body_html, body_text = _body(org_name, name, d0, d1, rep, summary)
    return {"subject": subject, "html": body_html, "text": body_text, "pdf": pdf,
            "filename": f"report_{d0.isoformat()}_{d1.isoformat()}.pdf"}


def _body(org: str, name: str, d0: date, d1: date, rep: dict, summary: Optional[dict]) -> tuple[str, str]:
    e = html.escape
    c = (summary or {}).get("counts") or {}
    data = rep.get("data") or {}
    url = os.getenv("DASHBOARD_URL", "").strip().rstrip("/")
    lines_ar = [
        f"التقرير المجدول: {name}",
        f"الفترة: من {d0.isoformat()} إلى {d1.isoformat()}",
    ]
    if summary:
        lines_ar += [
            f"تنبيهات عاجلة (أحمر): {c.get('red', 0)}",
            f"تنبيهات تحتاج انتباهًا (أصفر): {c.get('yellow', 0)}",
            f"ما زالت مفتوحة: {summary.get('open', 0)}، وتم التعامل مع: {summary.get('handled', 0)}",
            f"الرحلات: {summary.get('trips', 0)}، والمسافة: {summary.get('km', 0)} كم",
        ]
    if data.get("coverage_pct") is not None:
        lines_ar.append(f"تغطية البيانات: {data['coverage_pct']}٪ من وقت الرحلات فيه مواقع"
                        + (f"، و{data['low_coverage_trips']} رحلة أقل من ٥٠٪ (أرقامها ناقصة)" if data.get("low_coverage_trips") else ""))
    if data.get("test_trips_left_out"):
        lines_ar.append(f"رحلات تجريبية لم تُحتسب: {data['test_trips_left_out']}")
    lines_ar.append("التقرير الكامل مرفق بصيغة PDF.")
    link = f'<p style="margin:16px 0"><a href="{e(url)}/manager/alerts" style="color:#2f7d5b">فتح لوحة التحكم</a></p>' if url else ""
    body_html = (
        '<div dir="rtl" style="font-family:Tahoma,Arial,sans-serif;font-size:15px;line-height:1.7;color:#1f2a24">'
        f'<h2 style="margin:0 0 8px">{e(org)}</h2>'
        + "".join(f"<p style=\"margin:4px 0\">{e(x)}</p>" for x in lines_ar)
        + link
        + '<p style="color:#7a857f;font-size:12px;margin-top:20px">رسالة آلية من نظام إدارة الأسطول. '
          'لإيقافها احذف الجدولة من صفحة التقارير.</p></div>'
    )
    body_text = "\n".join([org] + lines_ar + ([f"{url}/manager/alerts"] if url else []))
    return body_html, body_text


# ── how ─────────────────────────────────────────────────────────────────────
def _split_from(v: str) -> tuple[str, Optional[str]]:
    m = re.match(r"^\s*(.*?)\s*<\s*([^>]+)\s*>\s*$", v or "")
    return (m.group(2), m.group(1) or None) if m else ((v or "").strip(), None)


def recipients(raw: str) -> list:
    return [x.strip() for x in re.split(r"[,;\s]+", raw or "") if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", x.strip())]


def send(to: list, subject: str, html_body: str, text_body: str, attachment: Optional[tuple] = None) -> tuple[bool, Optional[str], Optional[str]]:
    """(ok, provider message id, error). Never raises."""
    import httpx
    key = os.getenv("EMAIL_API_KEY", "").strip()
    sender, sender_name = _split_from(os.getenv("EMAIL_FROM", ""))
    if not key or not sender:
        return False, None, "email is not configured (EMAIL_API_KEY / EMAIL_FROM)"
    p = provider()
    try:
        if p == "resend":
            payload = {"from": os.getenv("EMAIL_FROM").strip(), "to": to, "subject": subject, "html": html_body, "text": text_body}
            if attachment:
                payload["attachments"] = [{"filename": attachment[0], "content": base64.b64encode(attachment[1]).decode()}]
            r = httpx.post(PROVIDERS[p], json=payload, headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT_S)
        else:
            payload = {"sender": {"email": sender, **({"name": sender_name} if sender_name else {})},
                       "to": [{"email": x} for x in to], "subject": subject, "htmlContent": html_body, "textContent": text_body}
            if attachment:
                payload["attachment"] = [{"name": attachment[0], "content": base64.b64encode(attachment[1]).decode()}]
            r = httpx.post(PROVIDERS[p], json=payload, headers={"api-key": key, "accept": "application/json"}, timeout=TIMEOUT_S)
        if 200 <= r.status_code < 300:
            try:
                j = r.json()
            except Exception:
                j = {}
            return True, str(j.get("messageId") or j.get("id") or ""), None
        return False, None, f"{p} answered {r.status_code}: {r.text[:300]}"
    except Exception as exc:
        return False, None, f"{p} unreachable: {str(exc)[:200]}"


# ── the loop ────────────────────────────────────────────────────────────────
def _claim(s: dict, key: str, d0: date, d1: date) -> Optional[dict]:
    """The delivery row for (schedule, period): created if new; None when it is done or not due for a retry."""
    rows = (supabase.table("report_deliveries").select("*").eq("schedule_id", s["id"]).eq("period_key", key)
            .limit(1).execute().data) or []
    now = datetime.now(timezone.utc)
    if rows:
        d = rows[0]
        if d["status"] in ("sent", "skipped") or (d["status"] == "failed" and int(d.get("attempts") or 0) >= MAX_ATTEMPTS):
            return None
        nt = _dt(d.get("next_try_at"))
        if nt and nt > now:
            return None
        return d
    a = datetime.combine(d0, dtime.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    b = datetime.combine(d1 + timedelta(days=1), dtime.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    try:
        res = supabase.table("report_deliveries").insert({
            "org_id": s["org_id"], "schedule_id": s["id"], "period_key": key, "period_start": a.isoformat(),
            "period_end": b.isoformat(), "recipients": s.get("email"), "status": "pending", "attempts": 0,
            "provider": provider() if configured() else None}).execute().data
        return res[0] if res else None
    except Exception:
        return None  # another instance claimed it first (unique schedule + period)


def deliver(s: dict, key: str, d0: date, d1: date, *, force: bool = False) -> Optional[dict]:
    """Send one schedule's report for one period (claimed first). Returns the delivery row."""
    d = _claim(s, key, d0, d1)
    if d is None:
        return None
    now = datetime.now(timezone.utc)
    to = recipients(s.get("email") or "")
    upd: dict = {"attempts": int(d.get("attempts") or 0) + 1}
    if not to:
        upd.update(status="failed", error="no valid email address in the schedule", attempts=MAX_ATTEMPTS)
    elif not configured():
        upd.update(status="skipped", error="email is not configured (EMAIL_API_KEY / EMAIL_FROM)")
    else:
        try:
            msg = build(s, d0, d1)
            ok, mid, err = send(to, msg["subject"], msg["html"], msg["text"], (msg["filename"], msg["pdf"]))
            upd.update(subject=msg["subject"], pdf_bytes=len(msg["pdf"]), provider=provider())
        except Exception as exc:
            ok, mid, err = False, None, f"report could not be built: {str(exc)[:200]}"
        if ok:
            upd.update(status="sent", sent_at=now.isoformat(), provider_id=mid, error=None, next_try_at=None)
        else:
            last = upd["attempts"] >= MAX_ATTEMPTS
            wait = RETRY_MIN[min(upd["attempts"] - 1, len(RETRY_MIN) - 1)]
            upd.update(status="failed" if last else "pending", error=err,
                       next_try_at=None if last else (now + timedelta(minutes=wait)).isoformat())
    supabase.table("report_deliveries").update(upd).eq("id", d["id"]).execute()
    try:
        supabase.table("report_schedules").update({"last_sent_at": upd.get("sent_at") or d.get("sent_at"),
                                                   "last_status": upd.get("status")}).eq("id", s["id"]).execute()
    except Exception:
        pass
    d.update(upd)
    return d


def run_once(now: Optional[datetime] = None) -> dict:
    out = {"due": 0, "sent": 0, "failed": 0, "skipped": 0, "pending": 0}
    if not enabled() or not configured():
        return out  # nothing is recorded until email is set up, so the first due period after setup is sent
    try:
        schedules = (supabase.table("report_schedules").select("*").eq("is_active", True).execute().data) or []
    except Exception as exc:
        log.warning("report schedules unreadable: %s", str(exc)[:160])
        return out
    for s, key, d0, d1 in due(schedules, now):
        out["due"] += 1
        try:
            d = deliver(s, key, d0, d1)
        except Exception as exc:
            log.warning("report %s/%s failed: %s", s.get("id"), key, str(exc)[:200])
            continue
        if d:
            out[d.get("status", "pending")] = out.get(d.get("status", "pending"), 0) + 1
    return out


def send_now(schedule: dict) -> dict:
    """The admin's "send now": the report for the period up to yesterday, outside the plan."""
    now_local = datetime.now(timezone.utc).astimezone(LOCAL_TZ)
    anchor = now_local.date()
    d0, d1 = period_for(schedule, anchor)
    key = f"manual:{now_local.strftime('%Y%m%dT%H%M%S')}"
    return deliver(schedule, key, d0, d1, force=True) or {"status": "pending"}


_started = False


def start_maintenance() -> None:
    global _started
    if _started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _started = True

    def _loop():
        time.sleep(90)
        while True:
            try:
                r = run_once()
                if r.get("due") and (r.get("sent") or r.get("failed")):
                    log.info("scheduled reports: %s", r)
            except Exception as exc:
                log.warning("scheduled reports loop: %s", str(exc)[:160])
            time.sleep(LOOP_S)

    threading.Thread(target=_loop, name="report-mailer", daemon=True).start()
