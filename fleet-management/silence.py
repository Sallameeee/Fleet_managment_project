"""Why a trip went silent — ONE answer, used everywhere.

Every place that explains a silence (the connection-lost and no-location
events on the Alerts page, the trip page's timeline and Phone tab, the trip's
end when the system closed it, reports) asks this module. Nothing else decides
a silence cause, so two pages can never tell two stories about one gap.

The evidence ladder (strongest first). A weaker clue never overrides a
stronger one, and nothing is guessed: with no evidence the cause stays unknown.

  1. network_only   location points were RECORDED all through the silence
                    (none missing for more than a minute): the phone was
                    tracking, only the upload was held back.
  2. Android's own record of why the app stopped (sent by the app when it
     starts again): phone restarted, closed from recent apps, closed by the
     battery manager, closed for memory, crash, app update, other.
  3. app_closed     the app writes a check-in (heartbeat) to the phone every
                    minute, online or not, and uploads the queued ones later.
                    When check-ins resumed after the silence and none was
                    written inside it, the app was not running. Needs proof that
                    this phone queues check-ins offline (a check-in on the trip
                    that arrived late or was marked offline) — otherwise the
                    weaker no_contact is said instead.
  4. What the phone itself reported while the app was running (its state in
     the check-in): location switched off, permission removed, airplane mode,
     battery saver, location allowed only while open, no GPS signal. ONLY this
     report may say "location was switched off". The app's own GPS error log
     ("location service disabled") without such a report is said neutrally:
     location_stopped, "the phone stopped providing location for N minutes"
     (study 3-d: a provider pause looks the same as a driver's action).
  5. app_running_no_location  check-ins kept coming but no location did.
  6. no_network     the phone reported no internet (and the points have gaps).
  7. no_contact     nothing at all came from the phone (no points, no
                    check-ins) and there is no proof the app queues check-ins.

Pure functions (`classify`) plus one loader (`for_trip`) that reads a trip's
heartbeats, fixes and app GPS errors once. Flag: SILENCE_CAUSE (default on).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import phone_cause as pc

HB_GAP_S = 180.0           # no check-in for this long inside a silence = the app was not running
QUEUED_LAG_S = 90.0        # a check-in that arrived this late was written offline and queued
KEPT_RECORDING_GAP_S = 60.0


def enabled() -> bool:
    return os.getenv("SILENCE_CAUSE", "1").strip().lower() not in ("0", "false", "off", "no")


def upload_cause_enabled() -> bool:
    """UPLOAD_CAUSE (default on): a network_only silence says WHY the upload was
    held back, from the app's own upload report in its check-ins (`phone.up`,
    app 1.7.1+): Android blocked the app's internet while the phone was online,
    uploads failed while online (error X), or the phone had no network."""
    return os.getenv("UPLOAD_CAUSE", "1").strip().lower() not in ("0", "false", "off", "no")


BLOCK_ERRS = ("dns", "unreachable", "denied", "timeout")
ERR_WORDS = {
    "dns": ("the server name could not be looked up", "تعذّر الوصول إلى اسم الخادم"),
    "timeout": ("requests timed out", "انتهت مهلة الطلبات"),
    "unreachable": ("no route to the internet", "لا يوجد مسار إلى الإنترنت"),
    "denied": ("the phone refused the connection", "رفض الهاتف الاتصال"),
    "refused": ("the connection was refused", "رُفض الاتصال"),
    "reset": ("the connection kept dropping", "كان الاتصال ينقطع"),
    "tls": ("a secure connection could not be made", "تعذّر إنشاء اتصال آمن"),
}
VIA_WORDS = {"wifi": ("Wi-Fi", "واي فاي"), "cellular": ("mobile data", "بيانات الجوال")}


def upload_evidence(beats: Iterable[dict], a: datetime, b: datetime) -> dict:
    """What the app's check-ins written inside [a, b] say about its uploads.
    kind: blocked (Android cut THIS app's internet while the phone was online) /
    failing (online, uploads failed) / no_network (the phone itself had none) /
    {} when the check-ins carry no upload report (older app, or none queued)."""
    ups = []
    for x in beats:
        t = _dt(x.get("sent_at"))
        phone = x.get("phone") if isinstance(x.get("phone"), dict) else None
        up = phone.get("up") if phone else None
        if t and a <= t <= b and isinstance(up, dict):
            ups.append(up)
    if not ups:
        return {}
    ev: dict = {"reports": len(ups)}
    online = [u for u in ups if u.get("net_os") in ("validated", "connected")]
    blocked = [u for u in ups if u.get("blocked") or u.get("net_blocked") is True or u.get("net_app") == "blocked"
               or (u.get("net_os") == "validated" and u.get("fail_s") and not u.get("fg")
                   and (u.get("net_app") == "none" or u.get("data_saver") == "on" or u.get("err") in BLOCK_ERRS))]
    pick = (blocked or online or ups)[-1]
    for k in ("err", "net_via", "data_saver", "net_app", "net_os"):
        if pick.get(k) is not None:
            ev[k] = pick[k]
    if blocked:
        ev["kind"] = "blocked"
    elif online and any(u.get("fail_s") for u in online):
        ev["kind"] = "failing"
    elif all(u.get("net_os") == "none" for u in ups if u.get("net_os")) and any(u.get("net_os") for u in ups):
        ev["kind"] = "no_network"
    return ev if ev.get("kind") else {}


# code -> (rank, short label en, short label ar). Lower rank = stronger evidence.
CODES: dict[str, tuple[int, str, str]] = {
    "network_only": (0, "Network only", "الشبكة فقط"),
    "phone_restarted": (10, "Phone restarted", "أُعيد تشغيل الهاتف"),
    "user_closed": (11, "App closed by the driver", "أغلق السائق التطبيق"),
    "battery_manager": (12, "App closed by the phone", "أغلق الهاتف التطبيق"),
    "low_memory": (13, "App closed by the phone", "أغلق الهاتف التطبيق"),
    "crash": (14, "App stopped", "توقف التطبيق"),
    "app_updated": (15, "App updating", "تحديث التطبيق"),
    "app_stopped": (16, "App stopped", "توقف التطبيق"),
    "app_closed": (20, "App closed", "التطبيق مغلق"),
    "location_off": (30, "Location switched off", "الموقع متوقف"),
    "permission_removed": (31, "Permission removed", "سُحب الإذن"),
    "airplane": (32, "Airplane mode", "وضع الطيران"),
    "battery_saver": (33, "Battery saver", "توفير الطاقة"),
    "background_denied": (34, "Location only while open", "الموقع أثناء الفتح فقط"),
    "gps_no_signal": (35, "No GPS signal", "لا إشارة GPS"),
    # The app's own GPS error log said "location service disabled" but the phone
    # never REPORTED its location switched off: a provider pause (MIUI and others
    # do this while driving) cannot be told apart from a driver's action — so it
    # is said neutrally and never blamed on anyone.
    "location_stopped": (38, "Phone stopped giving location", "توقف الهاتف عن إعطاء الموقع"),
    "app_running_no_location": (40, "App running, no location", "التطبيق يعمل بلا موقع"),
    "no_network": (50, "No internet", "لا إنترنت"),
    "no_contact": (60, "No contact", "لا تواصل"),
}
EXIT_CODES = ("phone_restarted", "user_closed", "battery_manager", "low_memory", "crash", "app_updated", "app_stopped")
CLOSED_CODES = EXIT_CODES + ("app_closed",)
REPORT_CODES = ("location_off", "permission_removed", "airplane", "battery_saver", "background_denied", "gps_no_signal")


def rank(code: Optional[str]) -> int:
    return CODES.get(code or "", (999, "", ""))[0]


def label(code: Optional[str], evidence: Optional[dict] = None) -> Optional[tuple[str, str]]:
    c = CODES.get(code or "")
    if c and code == "network_only" and ((evidence or {}).get("upload") or {}).get("kind") == "blocked":
        return ("Internet blocked by the phone", "الهاتف حجب إنترنت التطبيق")
    return (c[1], c[2]) if c else None


def _dt(v) -> Optional[datetime]:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def words(code: Optional[str], evidence: Optional[dict] = None, *, ongoing: bool = False) -> Optional[tuple[str, str]]:
    """The clause that follows a silence's headline (" — <clause>"), EN + AR."""
    if not code:
        return None
    ev = evidence or {}
    if code == "network_only":
        up = ev.get("upload") or {}
        via = VIA_WORDS.get(up.get("net_via") or "", ("mobile data / Wi-Fi", "بيانات الجوال / واي فاي"))
        if up.get("kind") == "blocked":
            why = (" (Data Saver is on for the app)", " (توفير البيانات مفعّل للتطبيق)") if up.get("data_saver") == "on" else \
                (" (background data restriction or the phone's power rules)", " (تقييد بيانات الخلفية أو قواعد الطاقة في الهاتف)")
            return (f"the phone kept recording and was connected ({via[0]}), but Android blocked the app's internet in the background{why[0]}",
                    f"الهاتف ظل يسجّل الموقع وكان متصلًا ({via[1]})، لكن نظام الهاتف حجب إنترنت التطبيق في الخلفية{why[1]}")
        if up.get("kind") == "failing":
            e = ERR_WORDS.get(up.get("err") or "")
            return (f"the phone kept recording and was connected ({via[0]}), but uploads failed" + (f": {e[0]}" if e else ""),
                    f"الهاتف ظل يسجّل الموقع وكان متصلًا ({via[1]})، لكن الإرسال فشل" + (f": {e[1]}" if e else ""))
        if up.get("kind") == "no_network":
            return ("the phone kept recording; it had no network connection", "الهاتف ظل يسجّل الموقع، لكن لم يكن لديه اتصال بالشبكة")
        return ("the phone kept recording; only the network was down", "الهاتف ظل يسجّل الموقع، والشبكة فقط كانت منقطعة")
    if code == "app_closed":
        import event_text as tx
        a, b = _dt(ev.get("last_beat")), _dt(ev.get("next_beat"))
        if a and b:
            return (f"cause: the app was closed — it stopped its once-a-minute check-in after {tx.t_en(a)} and started again {tx.t_en(b)}",
                    f"السبب: كان التطبيق مغلقًا — توقف عن تسجيل نبضته التي يكتبها كل دقيقة بعد {tx.t_ar(a)} وعاد {tx.t_ar(b)}")
        return ("cause: the app was closed (it stopped its once-a-minute check-in)",
                "السبب: كان التطبيق مغلقًا (توقف عن تسجيل نبضته التي يكتبها كل دقيقة)")
    if code == "location_stopped":
        import event_text as tx
        secs = float(ev.get("span_s") or 0)
        if secs >= 60 and not ongoing:
            return (f"the phone stopped providing location for {tx.span_en(secs)}",
                    f"توقف الهاتف عن إعطاء الموقع لمدة {tx.span_ar(secs)}")
        return ("the phone stopped providing location", "توقف الهاتف عن إعطاء الموقع")
    if code == "app_running_no_location":
        if ongoing:
            return ("the app is running but sends no location", "التطبيق يعمل لكنه لا يرسل الموقع")
        return ("the app was running but sent no location", "التطبيق كان يعمل لكنه لم يرسل الموقع")
    if code == "no_contact":
        return ("the phone sent nothing at all (no location, no check-in)", "لم يرسل الهاتف أي شيء (لا موقع ولا نبضة)")
    said = pc.text(code)
    if said:
        return (f"cause: {said[0]}", f"السبب: {said[1]}")
    return None


def queues_offline(beats: Iterable[dict]) -> bool:
    """Proof that this phone writes check-ins while offline and uploads them later."""
    for b in beats:
        if (b.get("net_state") or "") == "offline":
            return True
        s, c = _dt(b.get("sent_at")), _dt(b.get("created_at"))
        if s and c and (c - s).total_seconds() > QUEUED_LAG_S:
            return True
    return False


def _longest(points: list, a: datetime, b: datetime) -> tuple[float, Optional[datetime], Optional[datetime]]:
    ts = sorted([a] + [p for p in points if a < p < b] + [b])
    best, x, y = 0.0, None, None
    for p, q in zip(ts, ts[1:]):
        d = (q - p).total_seconds()
        if d > best:
            best, x, y = d, p, q
    return best, x, y


def classify(start, end, *, fixes: Iterable = (), beats: Iterable[dict] = (), gps_errors: Iterable[dict] = (),
             ongoing: bool = False, now: Optional[datetime] = None, queues: Optional[bool] = None) -> dict:
    """One verdict for the silence [start, end] (end None / ongoing = still going).

    fixes       recorded times (datetime or ISO) of the trip's clean fixes
    beats       the trip's heartbeats {sent_at, created_at, net_state, phone}
    gps_errors  the app's own GPS error log [{at, message}]
    queues      proof that the phone queues check-ins (default: from `beats`)

    Returns {"code", "basis", "evidence", "en", "ar", "label_en", "label_ar"};
    code None = no evidence explains it (yet)."""
    now = now or datetime.now(timezone.utc)
    a = _dt(start)
    b = _dt(end) if (end is not None and not ongoing) else now
    out: dict = {"code": None, "basis": None, "evidence": {}}
    if a is None or b is None or b <= a:
        return _finish(out, ongoing)
    beats = [x for x in beats if _dt(x.get("sent_at"))]
    beat_ts = sorted(_dt(x["sent_at"]) for x in beats)
    fix_ts = sorted(t for t in (_dt(f) for f in fixes) if t is not None)
    if queues is None:
        queues = queues_offline(beats)
    span = (b - a).total_seconds()
    if span < KEPT_RECORDING_GAP_S:  # a blink (e.g. the trip ended a second later): nothing to explain
        return _finish(out, ongoing)

    # 1. points recorded all through: only the network was down
    if not ongoing:
        inside = [t for t in fix_ts if a - timedelta(seconds=1) <= t <= b]
        gap, _, _ = _longest(inside, a, b)
        if inside and gap <= KEPT_RECORDING_GAP_S:
            ev = {"points": len(inside), "longest_gap_s": round(gap, 1)}
            if upload_cause_enabled():
                up = upload_evidence(beats, a, b)
                if up:
                    ev["upload"] = up
            out.update(code="network_only", basis="fixes", evidence=ev)
            return _finish(out, ongoing)

    # check-ins inside the window
    in_beats = [t for t in beat_ts if a < t < b]
    hb_gap, gx, gy = _longest(beat_ts, a, b)
    after = [t for t in beat_ts if t >= b]
    before = [t for t in beat_ts if t <= a]
    # check-ins came back after the longest stretch without one (a real check-in
    # closes it, or one was stored after the window)
    resumed = not ongoing and (bool(after) or (gy is not None and gy != b))
    app_alive = (hb_gap < HB_GAP_S) and (bool(in_beats) or span < HB_GAP_S)

    # 2. Android's own exit record (carried by a later check-in)
    lo, hi = a - timedelta(seconds=90), b + timedelta(seconds=60)
    best_exit, exit_ev = None, {}
    best_rep, rep_ev = None, {}
    for x in beats:
        phone = x.get("phone") if isinstance(x.get("phone"), dict) else None
        if not phone:
            continue
        ex = phone.get("exit")
        ex_at = _dt(ex.get("at")) if isinstance(ex, dict) else None
        c = pc.from_exit(ex) if ex_at and lo <= ex_at <= hi else None
        if c and pc.rank(c) < pc.rank(best_exit):
            best_exit, exit_ev = c, {"at": ex_at.isoformat(), "android": ex.get("cause"), "desc": ex.get("desc")}
        sent = _dt(x.get("sent_at"))
        if sent is None or not (lo <= sent <= hi):
            continue
        c = pc.from_phone(phone, x.get("net_state"))
        if c and pc.rank(c) < pc.rank(best_rep):
            best_rep, rep_ev = c, {"at": sent.isoformat(), "issues": phone.get("issues") or [], "gps": phone.get("gps")}
    if best_exit:
        out.update(code=best_exit, basis="android_exit", evidence=exit_ev)
        return _finish(out, ongoing)

    # 3. the app stopped writing its check-ins: it was not running
    if resumed and hb_gap >= HB_GAP_S and (hb_gap >= 0.5 * span or not best_rep):
        ev = {"last_beat": (gx if gx and gx != a else (before[-1] if before else a)).isoformat(),
              "next_beat": (gy if gy and gy != b else (after[0] if after else b)).isoformat(),
              "no_beat_s": round(hb_gap), "queues_offline": bool(queues)}
        out.update(code="app_closed" if queues else "no_contact", basis="heartbeats", evidence=ev)
        return _finish(out, ongoing)

    # 4. what the phone reported while the app was running
    if best_rep and best_rep in REPORT_CODES:
        out.update(code=best_rep, basis="phone_report", evidence=rep_ev)
        return _finish(out, ongoing)
    if app_alive:
        for g in gps_errors:
            at = _dt(g.get("at"))
            m = str(g.get("message") or "").lower()
            if at and lo <= at <= hi and "location service" in m and ("disabled" in m or "off" in m):
                out.update(code="location_stopped", basis="app_gps_log",
                           evidence={"at": at.isoformat(), "message": g.get("message"), "span_s": round(span)})
                return _finish(out, ongoing)

    # 5. check-ins kept coming, location did not
    if app_alive and in_beats:
        out.update(code="app_running_no_location", basis="heartbeats",
                   evidence={"beats": len(in_beats), "longest_no_beat_s": round(hb_gap)})
        return _finish(out, ongoing)

    # 6. the phone said it had no internet
    if best_rep == "no_network":
        out.update(code="no_network", basis="phone_report", evidence=rep_ev)
        return _finish(out, ongoing)

    # 7. nothing at all came back from the phone (and no proof it queues)
    if resumed and hb_gap >= HB_GAP_S:
        out.update(code="no_contact", basis="heartbeats", evidence={"no_beat_s": round(hb_gap)})
    return _finish(out, ongoing)


def _finish(out: dict, ongoing: bool) -> dict:
    w = words(out.get("code"), out.get("evidence"), ongoing=ongoing)
    lb = label(out.get("code"), out.get("evidence"))
    out["en"], out["ar"] = (w or (None, None))
    out["label_en"], out["label_ar"] = (lb or (None, None))
    out["rank"] = rank(out.get("code"))
    return out


# ── loading (one read per trip) ─────────────────────────────────────────────
def load(trip_id: str, *, fixes: bool = True) -> dict:
    """A trip's heartbeats, fix times and app GPS errors — what `classify` needs."""
    from database import supabase
    out = {"beats": [], "fixes": [], "gps_errors": []}

    def page(cols: str) -> list:
        rows: list = []
        off = 0
        while off < 20000:  # paged past PostgREST's 1000-row cap
            chunk = (supabase.table("trip_heartbeats").select(cols).eq("trip_id", trip_id)
                     .order("sent_at", desc=False).range(off, off + 999).execute().data) or []
            rows += chunk
            if len(chunk) < 1000:
                break
            off += 1000
        return rows
    try:
        try:
            out["beats"] = page("sent_at, created_at, net_state, phone")
        except Exception:  # before migration 061 (no phone column)
            out["beats"] = page("sent_at, created_at, net_state")
    except Exception:
        out["beats"] = []
    if fixes:
        try:
            import trip_summary
            out["fixes"] = [p["recorded_dt"] if p.get("recorded_dt") else _dt(p.get("recorded_at"))
                            for p in trip_summary.load_fixes(trip_id, "id, lat, lng, recorded_at, is_outlier")]
        except Exception:
            out["fixes"] = []
    try:
        evs = (supabase.table("trip_events").select("occurred_at, message, payload").eq("trip_id", trip_id)
               .eq("type", "gps.error").limit(400).execute().data) or []
        out["gps_errors"] = [{"at": e.get("occurred_at"), "message": (e.get("payload") or {}).get("_app_message") or e.get("message")}
                             for e in evs]
    except Exception:
        out["gps_errors"] = []
    out["queues"] = queues_offline(out["beats"])
    return out


def for_window(data: dict, start, end, *, ongoing: bool = False, now: Optional[datetime] = None) -> dict:
    return classify(start, end, fixes=data.get("fixes") or (), beats=data.get("beats") or (),
                    gps_errors=data.get("gps_errors") or (), ongoing=ongoing, now=now, queues=data.get("queues"))
