"""ALERT DELIVERY — urgent alerts reach the right person wherever they are
(study roadmap item 4). Plugs into the event engine; no parallel system.

Flow
  event_engine._notify stamps `notified_at` on a red event (its existing calm
  policy: one ring per trip + type per 10 min, "Notify admin" switched off =
  listed silently) and wakes this worker. The worker (a background thread,
  every LOOP_S, never on the ping path):
    1. plans each newly notified red event ONCE (claimed with
       delivery_planned_at): for every person the org's policy names, the
       person's own choices decide push now / email (now or as a safety net) /
       hold for the summary (quiet hours, daily cap) / skip — each decision is
       a row in `notification_deliveries`, so "who was told, how, when" is
       always answerable;
    2. sends what is due, retries failures (push 30 s / 2 min / 10 min, email
       1 / 5 / 15 min), disables gone browsers and phones;
    3. escalates a red alert nobody opened in time (once);
    4. sends each person's summary of yellow (and held) alerts at their slots.
  Receipts come back from the browser (delivered, opened, "I'm on it") signed
  per delivery; opening or acknowledging an alert anywhere stops the email
  safety net and the escalation.

Module separation: everything is read and written per organisation; the
recipients, defaults and wording come from the org's module (notify_policy).

Flag: ALERT_DELIVERY (on unless 0). Needs migration 065.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import notify_channels as nch
import notify_policy as np_
from database import supabase

log = logging.getLogger("alert_delivery")

TABLE = "notification_deliveries"
LOOP_S = 5
SLOW_EVERY_S = 30           # escalations + summaries
PUSH_RETRY_S = (30, 120, 600)
EMAIL_RETRY_S = (60, 300, 900)
MAX_ATTEMPTS = 4
PLAN_WINDOW_H = 6           # a red event notified longer ago than this is never planned late
STUCK_S = 300               # a row left "sending" by a crashed process goes back to the queue
PUSH_CH = ("web_push", "mobile_push")
TTL = {"alert": 3600, "escalation": 1800, "reminder": 1800, "onboard": 300, "digest": 4 * 3600, "test": 600}


def enabled() -> bool:
    return os.getenv("ALERT_DELIVERY", "1").strip().lower() not in ("0", "false", "off", "no")


_avail: dict = {}


def available() -> bool:
    """Migration 065 applied? (cached once it is)."""
    if _avail.get("ok"):
        return True
    try:
        supabase.table(TABLE).select("id").limit(1).execute()
        supabase.table("alert_events").select("delivery_planned_at").limit(1).execute()
        _avail["ok"] = True
    except Exception:
        return False
    return True


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.astimezone(timezone.utc).isoformat() if d else None


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


_wake = threading.Event()


def wake() -> None:
    """Called by the event engine right after it notified a red event."""
    _wake.set()


# ── reading the org, people, preferences, devices ──────────────────────────
_cache: dict = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def forget(org_id: Optional[str] = None) -> None:
    for k in list(_cache):
        if org_id is None or org_id in k:
            _cache.pop(k, None)


def org_info(org_id: str) -> dict:
    def f():
        rows = supabase.table("organizations").select("id, name, module, enabled_features").eq("id", org_id).limit(1).execute().data
        return rows[0] if rows else {"id": org_id, "module": "university"}
    return _cached(f"org:{org_id}", 300, f)


def saved_policy(org_id: str) -> dict:
    def f():
        rows = supabase.table("notify_org_policy").select("policy").eq("org_id", org_id).limit(1).execute().data
        return (rows[0].get("policy") if rows else None) or {}
    return _cached(f"policy:{org_id}", 60, f)


def policy_for(org_id: str) -> dict:
    return np_.org_policy(saved_policy(org_id), org_info(org_id).get("module"))


def _can_read(p: dict) -> bool:
    perms = p.get("permissions") or {}
    return p.get("role") == "owner" or perms.get("manage_trips") is True or perms.get("view_tracking") is True


def staff(org_id: str) -> list:
    """Dashboard people of the org who may open alerts."""
    def f():
        rows = (supabase.table("profiles").select("id, name, email, role, permissions, is_active")
                .eq("org_id", org_id).in_("role", list(np_.STAFF_ROLES)).execute().data or [])
        return [r for r in rows if r.get("is_active") is not False and _can_read(r)]
    return _cached(f"staff:{org_id}", 60, f)


def prefs_rows(user_ids: list) -> dict:
    if not user_ids:
        return {}
    rows = supabase.table("notify_prefs").select("user_id, prefs, last_digest_at").in_("user_id", user_ids).execute().data or []
    return {r["user_id"]: r for r in rows}


def subs_of(user_ids: list) -> dict:
    out: dict = {}
    if not user_ids:
        return out
    for r in (supabase.table("push_subscriptions").select("id, user_id, endpoint, p256dh, auth, lang, label, origin")
              .in_("user_id", user_ids).is_("disabled_at", "null").execute().data or []):
        out.setdefault(r["user_id"], []).append(r)
    return out


def devices_of(user_ids: list) -> dict:
    out: dict = {}
    if not user_ids:
        return out
    for r in (supabase.table("mobile_devices").select("id, user_id, token, platform, lang, role")
              .in_("user_id", user_ids).is_("disabled_at", "null").execute().data or []):
        out.setdefault(r["user_id"], []).append(r)
    return out


def trip_code(trip_id: Optional[str]) -> Optional[str]:
    if not trip_id:
        return None

    def f():
        rows = supabase.table("trips").select("trip_no").eq("id", trip_id).limit(1).execute().data
        no = rows[0].get("trip_no") if rows else None
        return f"TR-{no}" if no else None
    return _cached(f"trip:{trip_id}", 3600, f)


def _dashboard_url() -> str:
    return os.getenv("DASHBOARD_URL", "").strip().rstrip("/")


def alert_path(event_id: str) -> str:
    return f"/manager/alerts?alert={event_id}"


def sent_today(org_id: str, now: datetime) -> dict:
    """{(user_id, type): urgent alerts pinged today} — the daily cap counts alerts, not devices."""
    day0 = np_.local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (supabase.table(TABLE).select("user_id, event_id, event_type, status").eq("org_id", org_id).eq("kind", "alert")
            .in_("channel", list(PUSH_CH)).gte("created_at", _iso(day0)).limit(5000).execute().data or [])
    seen: dict = {}
    for r in rows:
        if r.get("status") in ("failed", "skipped"):
            continue
        seen.setdefault((r.get("user_id"), r.get("event_type")), set()).add(r.get("event_id"))
    return {k: len(v) for k, v in seen.items()}


# ── recording ───────────────────────────────────────────────────────────────
def _insert(rows: list) -> list:
    if not rows:
        return []
    now = _iso(_now())
    for r in rows:
        r.setdefault("created_at", now)
        r["updated_at"] = now
    try:
        return supabase.table(TABLE).insert(rows).execute().data or []
    except Exception:
        out = []
        for r in rows:  # one already existed (same dedup key): keep the others
            try:
                out += supabase.table(TABLE).insert(r).execute().data or []
            except Exception as exc:
                if "duplicate" not in str(exc).lower() and "23505" not in str(exc):
                    log.warning("delivery insert failed: %s", str(exc)[:160])
        return out


def _upd(row_id: str, fields: dict, *, only_status: Optional[str] = None) -> list:
    q = supabase.table(TABLE).update({**fields, "updated_at": _iso(_now())}).eq("id", row_id)
    if only_status:
        q = q.eq("status", only_status)
    try:
        return q.execute().data or []
    except Exception as exc:
        log.warning("delivery update %s failed: %s", row_id, str(exc)[:160])
        return []


def _person_row(p: dict, base: dict) -> dict:
    return {**base, "user_id": p["id"], "recipient_name": p.get("name") or p.get("email"), "recipient_role": p.get("role")}


def _push_rows(p: dict, base: dict, subs: list, devs: list, text_for) -> list:
    out = []
    for s in subs:
        title, body = text_for(s.get("lang") or "ar")
        out.append({**_person_row(p, base), "channel": "web_push", "target_id": s["id"], "target_label": s.get("label"),
                    "lang": s.get("lang") or "ar", "title": title, "body": body,
                    "dedup_key": f"{base['dedup_key']}:wp:{s['id']}" if base.get("dedup_key") else None})
    for d in devs:
        title, body = text_for(d.get("lang") or "ar")
        out.append({**_person_row(p, base), "channel": "mobile_push", "target_id": d["id"], "target_label": d.get("platform"),
                    "lang": d.get("lang") or "ar", "title": title, "body": body,
                    "dedup_key": f"{base['dedup_key']}:mp:{d['id']}" if base.get("dedup_key") else None})
    return out


def _email_html(ev: dict, module: str, code: Optional[str], kind: str, minutes: Optional[int]) -> tuple:
    """(subject, html, text) — Arabic first, then English, with a button to the alert."""
    import html as h
    t_ar, b_ar = np_.urgent_text(ev, trip_code=code, lang="ar", module=module, kind=kind, minutes=minutes)
    t_en, b_en = np_.urgent_text(ev, trip_code=code, lang="en", module=module, kind=kind, minutes=minutes)
    full_ar = np_.school_words(ev.get("message_ar"), "ar", module) or b_ar
    full_en = np_.school_words(ev.get("message_en"), "en", module) or b_en
    url = _dashboard_url()
    link = f"{url}{alert_path(ev['id'])}" if url else None
    btn = (f'<p style="margin:18px 0"><a href="{h.escape(link)}" style="background:#3AA76D;color:#fff;padding:10px 18px;'
           f'border-radius:8px;text-decoration:none">افتح التنبيه · Open the alert</a></p>') if link else ""
    html = ('<div style="font-family:Tahoma,Arial,sans-serif;font-size:15px;line-height:1.7;color:#1f2a24">'
            f'<div dir="rtl"><h2 style="margin:0 0 6px;color:#b42318">{h.escape(t_ar)}</h2><p style="margin:4px 0">{h.escape(full_ar)}</p></div>'
            f'<div dir="ltr" style="margin-top:14px;color:#475467"><strong>{h.escape(t_en)}</strong><p style="margin:4px 0">{h.escape(full_en)}</p></div>'
            f'{btn}<p style="color:#7a857f;font-size:12px;margin-top:20px" dir="rtl">رسالة آلية من نظام إدارة الأسطول. '
            'يمكنك تغيير ما يصلك من صفحة «الإشعارات» في لوحة التحكم.</p></div>')
    text = "\n".join([t_ar, full_ar, "", t_en, full_en] + ([link] if link else []))
    return f"{t_ar} | {t_en}", html, text


# ── 1) plan a red alert ─────────────────────────────────────────────────────
def plan_red(ev: dict, now: datetime) -> list:
    """Decide and record, for every person, what this red alert does."""
    org_id = ev["org_id"]
    info = org_info(org_id)
    module = np_._module(info.get("module"))
    pol = np_.org_policy(saved_policy(org_id), module)
    base = {"org_id": org_id, "event_id": ev["id"], "event_type": ev.get("type"), "trip_id": ev.get("trip_id"), "kind": "alert"}
    if not ev.get("notify_sound"):
        # the engine listed it silently: a repeat inside the 10-minute cooldown,
        # or the admin switched "Notify admin" off for this type
        reason = "repeat"
        try:
            from log_settings_logic import effective_log_settings
            if effective_log_settings(org_id).get(ev.get("type"), {}).get("notify") is False:
                reason = "muted_by_org"
        except Exception:
            pass
        return _insert([{**base, "channel": "none", "status": "skipped", "reason": reason, "dedup_key": f"a:{ev['id']}:quiet"}])
    code = trip_code(ev.get("trip_id"))
    people = [p for p in staff(org_id) if p.get("role") in pol["urgent_roles"]]
    rows = _deliver_to(people, ev, now, pol, module, code, kind="alert", base=base)
    rows += _onboard(ev, now, pol, module, code, base)
    out = _insert(rows)
    send_due(now)
    return out


def _deliver_to(people: list, ev: dict, now: datetime, pol: dict, module: str, code: Optional[str], *,
                kind: str, base: dict, minutes: Optional[int] = None) -> list:
    ids = [p["id"] for p in people]
    prefs = prefs_rows(ids)
    subs, devs = subs_of(ids), devices_of(ids)
    counts = sent_today(ev["org_id"], now) if kind == "alert" else {}
    email_ok = nch.channel("email").configured()
    rows: list = []
    for p in people:
        pr = np_.person_prefs((prefs.get(p["id"]) or {}).get("prefs"), pol, p.get("role"))
        decision, reason = np_.decide_urgent(ev.get("type") or "", pr, pol, now, counts.get((p["id"], ev.get("type")), 0),
                                             escalation=kind != "alert")
        key = f"{kind[0]}:{ev['id']}:{p['id']}"
        b = {**base, "kind": kind, "dedup_key": key}
        if decision == "skip":
            rows.append({**_person_row(p, b), "channel": "none", "status": "skipped", "reason": reason, "dedup_key": f"{key}:skip"})
            continue
        if decision == "hold":
            rows.append({**_person_row(p, b), "channel": "digest", "status": "held", "reason": reason, "dedup_key": f"{key}:held"})
            continue
        my_subs = subs.get(p["id"], []) if pr["channels"]["push"] else []
        my_devs = devs.get(p["id"], []) if pr["channels"]["push"] else []
        tk = "alert" if kind == "alert" else kind
        made = _push_rows(p, {**b, "status": "queued", "next_try_at": _iso(now)}, my_subs, my_devs,
                          lambda lang: np_.urgent_text(ev, trip_code=code, lang=lang, module=module, kind=tk, minutes=minutes))
        has_push = bool(made)
        if pr["channels"]["email"] and p.get("email"):
            if email_ok:
                wait = np_.email_delay_min(pol, has_push)
                subj, html, text = _email_html(ev, module, code, tk, minutes)
                made.append({**_person_row(p, b), "channel": "email", "status": "queued", "target_label": p["email"],
                             "next_try_at": _iso(now + timedelta(minutes=wait)), "reason": "wait_for_open" if wait else None,
                             "lang": "ar", "title": subj, "body": text, "payload": {"html": html}, "dedup_key": f"{key}:em"})
            elif not has_push:
                made.append({**_person_row(p, b), "channel": "email", "status": "skipped", "reason": "email_off",
                             "target_label": p["email"], "dedup_key": f"{key}:em"})
        if not made or all(r["status"] == "skipped" for r in made):
            made.append({**_person_row(p, b), "channel": "none", "status": "skipped", "reason": "no_channel", "dedup_key": f"{key}:none"})
        rows += made
    return rows


def _onboard(ev: dict, now: datetime, pol: dict, module: str, code: Optional[str], base: dict) -> list:
    """School: the supervisor riding the bus hears the few red alerts he can act on
    at once — only while it is still happening, only on his phone app."""
    ob = pol.get("onboard") or {}
    if module != "school" or not ob.get("enabled") or ev.get("type") not in (ob.get("types") or []):
        return []
    if ev.get("status") != "ongoing" or not ev.get("driver_id"):
        return []
    devs = devices_of([ev["driver_id"]]).get(ev["driver_id"], [])
    if not devs:
        return []
    p = {"id": ev["driver_id"], "name": None, "role": "driver"}
    try:
        r = supabase.table("profiles").select("name, org_id").eq("id", ev["driver_id"]).limit(1).execute().data or []
        if not r or r[0].get("org_id") != ev["org_id"]:
            return []
        p["name"] = r[0].get("name")
    except Exception:
        return []
    b = {**base, "kind": "onboard", "status": "queued", "next_try_at": _iso(now), "dedup_key": f"o:{ev['id']}"}
    return _push_rows(p, b, [], devs, lambda lang: np_.onboard_text(ev.get("type") or "", lang, code))


# ── 2) send what is due ─────────────────────────────────────────────────────
def _event(event_id: str, cols: str = "id, org_id, type, severity, status, resolution, acked_at, trip_id, message_en, message_ar") -> Optional[dict]:
    try:
        rows = supabase.table("alert_events").select(cols).eq("id", event_id).limit(1).execute().data
        return rows[0] if rows else None
    except Exception:
        return None


def _target(row: dict) -> Optional[dict]:
    ch = row["channel"]
    if ch == "web_push":
        r = supabase.table("push_subscriptions").select("id, endpoint, p256dh, auth, origin, disabled_at").eq("id", row["target_id"]).limit(1).execute().data
        return r[0] if r and not r[0].get("disabled_at") else None
    if ch == "mobile_push":
        r = supabase.table("mobile_devices").select("id, token, disabled_at").eq("id", row["target_id"]).limit(1).execute().data
        return r[0] if r and not r[0].get("disabled_at") else None
    if ch == "email":
        return {"email": row.get("target_label")}
    return None


def _message(row: dict) -> nch.Message:
    kind = row.get("kind") or "alert"
    ev_id = row.get("event_id")
    url = alert_path(ev_id) if ev_id else "/manager/notifications"
    if kind == "digest":
        url = "/manager/alerts"
    if row["channel"] == "email":
        return nch.Message(title=row.get("title") or "", body=row.get("body") or "", kind=kind, subject=row.get("title"),
                           html=(row.get("payload") or {}).get("html"), text=row.get("body"))
    data = {"d": row["id"], "k": nch.receipt_token(row["id"]), "event_id": ev_id or "", "ts": _iso(_now())}
    if row["channel"] == "mobile_push":
        data = {"delivery_id": row["id"], "receipt": data["k"], "event_id": ev_id or "", "trip_id": row.get("trip_id") or "",
                **((row.get("payload") or {}).get("data") or {})}
    return nch.Message(title=row.get("title") or "", body=row.get("body") or "", url=url,
                       tag=f"ev-{ev_id}" if ev_id else f"{kind}-{row['id']}", kind=kind, lang=row.get("lang") or "ar",
                       ttl=TTL.get(kind, 3600), urgency="normal" if kind in ("digest",) else "high", data=data)


def _disable_target(row: dict, reason: str) -> None:
    tbl = {"web_push": "push_subscriptions", "mobile_push": "mobile_devices"}.get(row["channel"])
    if tbl and row.get("target_id"):
        try:
            supabase.table(tbl).update({"disabled_at": _iso(_now()), "disabled_reason": reason[:300]}).eq("id", row["target_id"]).execute()
        except Exception:
            pass


def _mark_target(row: dict, ok: bool, err: Optional[str]) -> None:
    tbl = {"web_push": "push_subscriptions", "mobile_push": "mobile_devices"}.get(row["channel"])
    if not tbl or not row.get("target_id"):
        return
    try:
        if ok:
            supabase.table(tbl).update({"last_ok_at": _iso(_now()), "failures": 0, "last_error": None}).eq("id", row["target_id"]).execute()
        else:
            supabase.table(tbl).update({"last_error": (err or "")[:300]}).eq("id", row["target_id"]).execute()
    except Exception:
        pass


def send_row(row: dict, now: Optional[datetime] = None) -> dict:
    """Send one claimed row (status 'sending') and record the outcome."""
    now = now or _now()
    attempts = int(row.get("attempts") or 0) + 1
    # the alert may have moved on since this row was planned
    if row.get("event_id") and row.get("kind") in ("alert", "escalation", "reminder", "onboard"):
        ev = _event(row["event_id"])
        if ev and ev.get("resolution") in ("handled", "false_alarm", "test"):
            return _finish(row, {"status": "skipped", "reason": "handled", "attempts": attempts})
        if ev and row["channel"] == "email" and row.get("reason") == "wait_for_open" and ev.get("acked_at"):
            return _finish(row, {"status": "skipped", "reason": "seen_elsewhere", "attempts": attempts})
        if ev and row.get("kind") == "onboard" and ev.get("status") != "ongoing":
            return _finish(row, {"status": "skipped", "reason": "handled", "attempts": attempts})
    ch = nch.channel(row["channel"])
    if not ch.configured():
        return _finish(row, {"status": "skipped", "reason": "email_off" if row["channel"] == "email" else "not_configured",
                             "attempts": attempts})
    target = _target(row)
    if target is None:
        return _finish(row, {"status": "failed", "reason": "expired", "error": "the device is no longer registered", "attempts": attempts})
    try:
        res = ch.send(target, _message(row))
    except Exception as exc:
        res = nch.Result(False, error=f"send crashed: {str(exc)[:200]}")
    _mark_target(row, res.ok, res.error)
    if res.ok:
        return _finish(row, {"status": "sent", "sent_at": _iso(now), "provider_id": res.provider_id, "error": None,
                             "attempts": attempts, "next_try_at": None})
    if res.permanent:
        _disable_target(row, res.error or "gone")
        return _finish(row, {"status": "failed", "reason": "expired", "error": res.error, "attempts": attempts})
    waits = EMAIL_RETRY_S if row["channel"] == "email" else PUSH_RETRY_S
    if attempts >= MAX_ATTEMPTS:
        return _finish(row, {"status": "failed", "error": res.error, "attempts": attempts})
    return _finish(row, {"status": "queued", "error": res.error, "attempts": attempts,
                         "next_try_at": _iso(now + timedelta(seconds=waits[min(attempts - 1, len(waits) - 1)]))})


def _finish(row: dict, fields: dict) -> dict:
    _upd(row["id"], fields)
    row.update(fields)
    return row


def send_due(now: Optional[datetime] = None, limit: int = 100) -> int:
    now = now or _now()
    try:
        rows = (supabase.table(TABLE).select("*").eq("status", "queued").lte("next_try_at", _iso(now))
                .order("next_try_at").limit(limit).execute().data or [])
    except Exception as exc:
        log.warning("due deliveries unreadable: %s", str(exc)[:160])
        return 0
    n = 0
    for r in rows:
        if not _upd(r["id"], {"status": "sending"}, only_status="queued"):
            continue  # another instance took it
        r["status"] = "sending"
        send_row(r, now)
        n += 1
    return n


def _unstick(now: datetime) -> None:
    try:
        supabase.table(TABLE).update({"status": "queued", "updated_at": _iso(now)}).eq("status", "sending") \
            .lt("updated_at", _iso(now - timedelta(seconds=STUCK_S))).execute()
    except Exception:
        pass


def plan_new(now: Optional[datetime] = None) -> int:
    now = now or _now()
    try:
        evs = (supabase.table("alert_events")
               .select("id, org_id, trip_id, driver_id, type, severity, status, message_en, message_ar, notified_at, notify_sound, source")
               .eq("severity", "red").is_("delivery_planned_at", "null").gte("notified_at", _iso(now - timedelta(hours=PLAN_WINDOW_H)))
               .limit(50).execute().data or [])
    except Exception as exc:
        log.warning("red events unreadable: %s", str(exc)[:160])
        return 0
    n = 0
    for ev in evs:
        if ev.get("source") not in (None, "live"):
            continue
        claimed = (supabase.table("alert_events").update({"delivery_planned_at": _iso(now)}).eq("id", ev["id"])
                   .is_("delivery_planned_at", "null").execute().data)
        if not claimed:
            continue
        try:
            plan_red(ev, now)
            n += 1
        except Exception as exc:
            log.warning("plan %s failed: %s", ev["id"], str(exc)[:200])
    return n


# ── 3) escalation ───────────────────────────────────────────────────────────
def escalate_due(now: Optional[datetime] = None) -> int:
    now = now or _now()
    try:
        evs = (supabase.table("alert_events")
               .select("id, org_id, trip_id, driver_id, type, severity, status, message_en, message_ar, notified_at, notify_sound, resolution")
               .eq("severity", "red").is_("escalated_at", "null").is_("acked_at", "null").is_("resolution", "null")
               .eq("notify_sound", True).not_.is_("delivery_planned_at", "null")
               # only while it is still happening; once over, an unopened one goes
               # into the next summary instead of another ping
               .eq("status", "ongoing")
               .gte("notified_at", _iso(now - timedelta(hours=PLAN_WINDOW_H)))
               .lte("notified_at", _iso(now - timedelta(minutes=np_.BOUNDS["after_min"][0]))).limit(50).execute().data or [])
    except Exception as exc:
        log.warning("escalation scan failed: %s", str(exc)[:160])
        return 0
    n = 0
    for ev in evs:
        pol = policy_for(ev["org_id"])
        esc = pol["escalation"]
        if not esc.get("enabled"):
            continue
        waited = (now - (_dt(ev.get("notified_at")) or now)).total_seconds() / 60
        if waited < esc["after_min"]:
            continue
        if not (supabase.table("alert_events").update({"escalated_at": _iso(now)}).eq("id", ev["id"])
                .is_("escalated_at", "null").execute().data):
            continue
        try:
            plan_escalation(ev, now, pol, int(esc["after_min"]))
            n += 1
        except Exception as exc:
            log.warning("escalate %s failed: %s", ev["id"], str(exc)[:200])
    return n


def plan_escalation(ev: dict, now: datetime, pol: dict, minutes: int) -> list:
    """Nobody opened it: the escalation roles not told yet — or, when they
    were all told already, one reminder to them (not to everyone again)."""
    org_id = ev["org_id"]
    module = pol["module"]
    told = {r["user_id"] for r in (supabase.table(TABLE).select("user_id, status").eq("event_id", ev["id"]).eq("kind", "alert")
                                   .execute().data or []) if r.get("user_id") and r.get("status") in ("sent", "delivered", "queued", "sending")}
    everyone = staff(org_id)
    nxt = [p for p in everyone if p.get("role") in pol["escalation"]["to_roles"] and p["id"] not in told]
    kind = "escalation"
    if not nxt:
        nxt = [p for p in everyone if p["id"] in told and p.get("role") in pol["escalation"]["to_roles"]] \
            or [p for p in everyone if p["id"] in told]
        kind = "reminder"
    if not nxt:
        return []
    base = {"org_id": org_id, "event_id": ev["id"], "event_type": ev.get("type"), "trip_id": ev.get("trip_id")}
    rows = _deliver_to(nxt, ev, now, pol, module, trip_code(ev.get("trip_id")), kind=kind, base=base, minutes=minutes)
    out = _insert(rows)
    send_due(now)
    return out


# ── 4) summaries ────────────────────────────────────────────────────────────
def _digest_items(org_id: str, since: datetime, held_events: list) -> list:
    rows = (supabase.table("alert_events").select("id, type, severity, levels, created_at, trip_id, source, resolution, is_read")
            .eq("org_id", org_id).eq("severity", "yellow").is_("resolution", "null").gte("updated_at", _iso(since))
            .limit(500).execute().data or [])
    items = []
    for r in rows:
        if r.get("source") not in (None, "live") or r.get("is_read"):
            continue
        at = _dt(((r.get("levels") or {}).get("yellow") or {}).get("at")) or _dt(r.get("created_at"))
        if at and at >= since:
            items.append({"id": r["id"], "type": r["type"], "severity": "yellow", "at": at, "trip_id": r.get("trip_id")})
    for e in held_events:
        items.append({"id": e["id"], "type": e.get("type"), "severity": "red", "at": _dt(e.get("notified_at")) or since,
                      "trip_id": e.get("trip_id"), "held": True})
    items.sort(key=lambda i: (i["severity"] != "red", -(i["at"].timestamp() if i.get("at") else 0)))
    return items


def _unopened(org_id: str, since: datetime, until: datetime, skip: set) -> list:
    """Urgent alerts that rang, ended and were never opened by anyone: one
    line in the summary instead of another ping."""
    try:
        rows = (supabase.table("alert_events").select("id, type, trip_id, notified_at, status, source")
                .eq("org_id", org_id).eq("severity", "red").eq("notify_sound", True).is_("acked_at", "null")
                .is_("resolution", "null").neq("status", "ongoing").gte("notified_at", _iso(since))
                .lt("notified_at", _iso(until)).limit(200).execute().data or [])
    except Exception:
        return []
    return [{"id": r["id"], "type": r["type"], "severity": "red", "at": _dt(r.get("notified_at")) or since,
             "trip_id": r.get("trip_id"), "unopened": True}
            for r in rows if r["id"] not in skip and r.get("source") in (None, "live")]


def digests_due(now: Optional[datetime] = None) -> int:
    now = now or _now()
    sent = 0
    try:
        orgs = supabase.table("organizations").select("id, module, enabled_features").execute().data or []
    except Exception:
        return 0
    for o in orgs:
        feats = o.get("enabled_features")
        if feats is not None and "alerts" not in feats:
            continue
        try:
            sent += _org_digests(o["id"], now)
        except Exception as exc:
            log.warning("summaries for %s failed: %s", o["id"], str(exc)[:200])
    return sent


def _org_digests(org_id: str, now: datetime) -> int:
    pol = policy_for(org_id)
    people = staff(org_id)
    if not people:
        return 0
    ids = [p["id"] for p in people]
    prefs = prefs_rows(ids)
    n = 0
    subs = devs = None
    held_all: dict = {}
    for h_ in (supabase.table(TABLE).select("id, event_id, user_id").eq("org_id", org_id).eq("status", "held")
               .limit(2000).execute().data or []):
        held_all.setdefault(h_.get("user_id"), []).append(h_)
    for p in people:
        row = prefs.get(p["id"]) or {}
        pr = np_.person_prefs(row.get("prefs"), pol, p.get("role"))
        last = _dt(row.get("last_digest_at"))
        held = held_all.get(p["id"], [])
        slot = np_.digest_slot(pr if pr["digest_every"] != "off" or not held else {**pr, "digest_every": "2h"}, now, last)
        if slot is None:
            continue
        since = np_.digest_since(pr, slot, last)
        held_evs = []
        if held:
            held_evs = (supabase.table("alert_events").select("id, type, notified_at, trip_id, resolution")
                        .in_("id", list({h["event_id"] for h in held if h.get("event_id")})).execute().data or [])
            held_evs = [e for e in held_evs if e.get("resolution") is None]
        items = _digest_items(org_id, since, held_evs) if pr["digest_every"] != "off" else \
            _digest_items(org_id, now, held_evs)
        if pr["digest_every"] != "off":
            items = _unopened(org_id, since, slot, {i["id"] for i in items}) + items
        items = [i for i in items if i.get("type") not in pr["types_off"]]
        _save_last_digest(p["id"], org_id, slot)
        if held:
            for hrow in held:
                _upd(hrow["id"], {"status": "in_digest"})
        if not items:
            continue
        if subs is None:
            subs, devs = subs_of(ids), devices_of(ids)
        for i in items:
            i["code"] = trip_code(i.get("trip_id"))
        base = {"org_id": org_id, "kind": "digest", "status": "queued", "next_try_at": _iso(now),
                "dedup_key": f"d:{p['id']}:{_iso(slot)}", "payload": {"events": [i["id"] for i in items[:50]]}}
        made = _push_rows(p, base, subs.get(p["id"], []) if pr["channels"]["push"] else [],
                          devs.get(p["id"], []) if pr["channels"]["push"] else [], lambda lang: np_.digest_text(items, lang))
        if not made and pr["channels"]["email"] and p.get("email") and nch.channel("email").configured():
            t_ar, b_ar = np_.digest_text(items, "ar")
            t_en, b_en = np_.digest_text(items, "en")
            url = _dashboard_url()
            import html as h
            body_html = (f'<div style="font-family:Tahoma,Arial,sans-serif;font-size:15px;line-height:1.7">'
                         f'<div dir="rtl"><h3>{h.escape(t_ar)}</h3><p>{h.escape(b_ar).replace(chr(10), "<br>")}</p></div>'
                         f'<div dir="ltr" style="color:#475467"><strong>{h.escape(t_en)}</strong><p>{h.escape(b_en).replace(chr(10), "<br>")}</p></div>'
                         + (f'<p><a href="{h.escape(url)}/manager/alerts">افتح التنبيهات · Open the alerts</a></p>' if url else "") + "</div>")
            made = [{**_person_row(p, base), "channel": "email", "target_label": p["email"], "lang": "ar",
                     "title": f"{t_ar} | {t_en}", "body": f"{t_ar}\n{b_ar}\n\n{t_en}\n{b_en}", "payload": {**base["payload"], "html": body_html},
                     "dedup_key": f"{base['dedup_key']}:em"}]
        if not made:
            made = [{**_person_row(p, base), "channel": "none", "status": "skipped", "reason": "no_channel", "dedup_key": f"{base['dedup_key']}:none"}]
        _insert(made)
        n += 1
    if n:
        send_due(now)
    return n


def _save_last_digest(user_id: str, org_id: str, slot: datetime) -> None:
    try:
        supabase.table("notify_prefs").upsert({"user_id": user_id, "org_id": org_id, "last_digest_at": _iso(slot),
                                               "updated_at": _iso(_now())}, on_conflict="user_id").execute()
    except Exception as exc:
        log.warning("last summary of %s not saved: %s", user_id, str(exc)[:160])


# ── acknowledgement + receipts ──────────────────────────────────────────────
def ack(org_id: str, event_id: str, *, user: Optional[dict], via: str) -> bool:
    """The first time someone opens / acknowledges / handles an alert: stops the
    email safety net and the escalation. Returns True when this call was first."""
    if not available():
        return False
    fields = {"acked_at": _iso(_now()), "acked_by": (user or {}).get("id"),
              "acked_by_name": (user or {}).get("name") or (user or {}).get("username"), "acked_via": via}
    try:
        # only alerts that were notified need acknowledging (old, yellow and
        # green alerts stay as they are)
        got = (supabase.table("alert_events").update(fields).eq("id", event_id).eq("org_id", org_id)
               .is_("acked_at", "null").not_.is_("notified_at", "null").execute().data)
    except Exception:
        return False
    if got and via != "resolved":  # handling it is already in its history
        try:
            supabase.table("alert_event_actions").insert({
                "org_id": org_id, "event_id": event_id, "kind": "acknowledged", "actor_id": fields["acked_by"],
                "actor_name": fields["acked_by_name"], "meta": {"via": via, "type": got[0].get("type"), "severity": got[0].get("severity")}}).execute()
        except Exception:
            pass
    return bool(got)


def receipt(delivery_id: str, token: str, what: str) -> dict:
    """From the browser's service worker (no sign-in there): delivered |
    shown_in_app | opened | ack. The token proves which delivery it is."""
    if not nch.receipt_ok(delivery_id, token):
        return {"ok": False}
    rows = supabase.table(TABLE).select("*").eq("id", delivery_id).limit(1).execute().data or []
    if not rows:
        return {"ok": False}
    d = rows[0]
    now = _iso(_now())
    upd: dict = {}
    if what in ("delivered", "shown_in_app", "opened", "ack") and not d.get("delivered_at"):
        upd["delivered_at"] = now
        if d.get("status") in ("sent", "sending", "queued"):
            upd["status"] = "delivered"
        if what == "shown_in_app":
            upd["reason"] = "shown_in_app"
    if what in ("opened", "ack") and not d.get("opened_at"):
        upd["opened_at"] = now
    if what == "ack":
        upd.update(acted_at=now, action="ack")
    if upd:
        _upd(d["id"], upd)
    if what in ("opened", "ack") and d.get("event_id"):
        user = None
        if d.get("user_id"):
            u = supabase.table("profiles").select("id, name, username").eq("id", d["user_id"]).limit(1).execute().data or []
            user = u[0] if u else None
        ack(d["org_id"], d["event_id"], user=user, via="notification" if what == "opened" else "notification_ack")
    return {"ok": True}


def seen_in_dashboard(org_id: str, event_id: str, user: dict) -> bool:
    """The alert panel was opened in the dashboard: that person's deliveries
    count as opened, and the alert as acknowledged."""
    try:
        for r in (supabase.table(TABLE).select("id, opened_at, delivered_at").eq("event_id", event_id).eq("user_id", user["id"])
                  .in_("channel", list(PUSH_CH) + ["email"]).execute().data or []):
            if not r.get("opened_at"):
                _upd(r["id"], {"opened_at": _iso(_now())})
    except Exception:
        pass
    return ack(org_id, event_id, user=user, via="dashboard")


# ── test ────────────────────────────────────────────────────────────────────
def send_test(user: dict, *, channels: Optional[list] = None) -> list:
    """"Send me a test": every device of the caller (and their email), now,
    outside quiet hours and caps. Returns the delivery rows with outcomes."""
    now = _now()
    uid, org_id = user["id"], user["org_id"]
    p = {"id": uid, "name": user.get("name"), "role": user.get("role")}
    stamp = now.strftime("%Y%m%d%H%M%S%f")
    base = {"org_id": org_id, "kind": "test", "status": "sending", "dedup_key": f"t:{uid}:{stamp}"}
    rows = _push_rows(p, base, subs_of([uid]).get(uid, []), devices_of([uid]).get(uid, []), lambda lang: np_.test_text(lang))
    if (channels is None or "email" in channels) and user.get("email"):
        t_ar, b_ar = np_.test_text("ar")
        t_en, b_en = np_.test_text("en")
        if nch.channel("email").configured():
            rows.append({**_person_row(p, base), "channel": "email", "target_label": user["email"], "lang": "ar",
                         "title": f"{t_ar} | {t_en}", "body": f"{b_ar}\n\n{b_en}",
                         "payload": {"html": f'<div dir="rtl" style="font-family:Tahoma,Arial">{b_ar}</div><div>{b_en}</div>'},
                         "dedup_key": f"{base['dedup_key']}:em"})
        else:
            rows.append({**_person_row(p, base), "channel": "email", "status": "skipped", "reason": "email_off",
                         "target_label": user["email"], "dedup_key": f"{base['dedup_key']}:em"})
    if channels:
        rows = [r for r in rows if r["channel"] in channels]
    out = _insert(rows)
    for r in out:
        if r.get("status") == "sending":
            send_row(r, now)
    return out


# ── reading deliveries (alert panel, settings page) ─────────────────────────
PUBLIC_COLS = ("id, event_id, kind, user_id, recipient_name, recipient_role, channel, target_label, status, reason, attempts, "
               "sent_at, delivered_at, opened_at, acted_at, action, error, created_at, next_try_at, lang, title, body")


def for_event(org_id: str, event_id: str) -> dict:
    rows = (supabase.table(TABLE).select(PUBLIC_COLS).eq("org_id", org_id).eq("event_id", event_id)
            .order("created_at").limit(500).execute().data or [])
    ev = _event(event_id, "id, acked_at, acked_by_name, acked_via, escalated_at, delivery_planned_at, notified_at, notify_sound") or {}
    return {"rows": [_public(r) for r in rows], "acked_at": ev.get("acked_at"), "acked_by_name": ev.get("acked_by_name"),
            "acked_via": ev.get("acked_via"), "escalated_at": ev.get("escalated_at"), "planned_at": ev.get("delivery_planned_at"),
            "channels": nch.status()}


def _public(r: dict) -> dict:
    w = np_.REASON_WORDS.get(r.get("reason") or "")
    return {**r, "reason_en": w[0] if w else None, "reason_ar": w[1] if w else None}


# ── mobile push service (for the apps: drivers / supervisors, students, parents) ──
def send_mobile(org_id: str, profile_ids: list, *, title_ar: str, body_ar: str, title_en: str, body_en: str,
                kind: str = "rider", data: Optional[dict] = None, dedup_key: Optional[str] = None,
                trip_id: Optional[str] = None, event_id: Optional[str] = None, urgent: bool = True, now: Optional[datetime] = None) -> dict:
    """Send one notification to people's phones (every registered device of
    each profile), in each device's language, recorded like every other
    delivery. For the next task: "bus is late", "bus is approaching".
    Returns {"devices": n, "people": n, "sent": n, "failed": n, "configured": bool}."""
    now = now or _now()
    ids = sorted({p for p in profile_ids if p})
    devs = devices_of(ids)
    rows = []
    for uid in ids:
        for d in devs.get(uid, []):
            lang = d.get("lang") or "ar"
            rows.append({"org_id": org_id, "event_id": event_id, "trip_id": trip_id, "kind": kind, "user_id": uid,
                         "recipient_role": d.get("role"), "channel": "mobile_push", "target_id": d["id"], "target_label": d.get("platform"),
                         "status": "sending", "lang": lang, "title": title_ar if lang == "ar" else title_en,
                         "body": body_ar if lang == "ar" else body_en, "payload": {"data": data or {}},
                         "dedup_key": f"{dedup_key}:{d['id']}" if dedup_key else None})
    out = {"devices": len(rows), "people": len({r["user_id"] for r in rows}), "sent": 0, "failed": 0,
           "configured": nch.channel("mobile_push").configured()}
    for r in _insert(rows):
        if r.get("status") != "sending":
            continue
        res = send_row(r, now)
        out["sent" if res.get("status") == "sent" else "failed"] += 1
    return out


def rider_profiles(org_id: str, route_id: str, date_iso: Optional[str] = None) -> list:
    """Who rides a route, as app profiles — School: the PARENTS of the
    students riding today (one-day changes applied); University: the STUDENTS
    themselves. Never crosses modules."""
    from capacity_logic import LOCAL_TZ, org_module
    if org_module(org_id) == "school":
        import notifications_logic as nl
        day = date_iso or datetime.now(LOCAL_TZ).date().isoformat()
        studs = nl._effective_students_on_route(org_id, route_id, day)
        try:  # and everyone a parent shared the child with (riders app part 2)
            import rider_family
            extra = {g for gs in rider_family.guardians_of([s["id"] for s in studs]).values() for g in gs}
        except Exception:
            extra = set()
        return sorted({s["parent_id"] for s in studs if s.get("parent_id")} | extra)
    rows = supabase.table("passengers").select("id").eq("org_id", org_id).eq("route_id", route_id).execute().data or []
    return sorted({r["id"] for r in rows})


# ── the loop ────────────────────────────────────────────────────────────────
_last_slow = 0.0
_started = False


def run_once(now: Optional[datetime] = None) -> dict:
    global _last_slow
    out = {"planned": 0, "sent": 0, "escalated": 0, "summaries": 0}
    if not enabled() or not available():
        return out
    now = now or _now()
    out["planned"] = plan_new(now)
    out["sent"] = send_due(now)
    if time.time() - _last_slow >= SLOW_EVERY_S:
        _last_slow = time.time()
        _unstick(now)
        out["escalated"] = escalate_due(now)
        out["summaries"] = digests_due(now)
    return out


def start() -> None:
    global _started
    if _started or not enabled() or os.getenv("LIFECYCLE_SWEEP", "1") == "0":
        return
    _started = True

    def _loop():
        time.sleep(20)
        while True:
            try:
                r = run_once()
                if any(r.values()):
                    log.info("alert delivery: %s", r)
            except Exception as exc:
                log.warning("alert delivery loop: %s", str(exc)[:200])
            _wake.wait(LOOP_S)
            _wake.clear()

    threading.Thread(target=_loop, name="alert-delivery", daemon=True).start()
