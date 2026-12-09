"""TEST TRIPS, found automatically (study item 2, section 3-e).

Emulator and test trips polluted the data: red "off route by 14,412 km" events,
trips with five distinct speeds counted as real driving, and is_test=false on
every one of them. This module looks at a FINISHED trip's own evidence and
marks it a test trip (trips.is_test) with the reasons, so every place that
already leaves test trips out (driver scoring, ETA learning, reports, alert
history) now leaves these out too.

The evidence (any one is enough):
  qa_account        the organisation is a qa_ test organisation
  mock_location     the phone said the location was mocked (3+ fixes, >= 5 %)
  emulator_device   the phone model is an emulator (sdk_gphone, Genymotion, Nox ...)
  emulator_location fixes at an Android emulator's default spot (Googleplex, LA ...)
  few_speeds        a long trip (>= 15 min, >= 100 fixes) with fewer than 10
                    distinct speeds: a simulator replaying values, not a bus
  constant_speed    the moving speeds barely vary (eta_learn's rule)

Admins decide last: a flag an admin set or removed (trips.is_test_source =
'admin') is never changed here. The automatic flag is stored with
is_test_source = 'auto' and the reasons in is_test_reasons (migration 064).

Module-neutral: School and University trips are judged by the same evidence;
nothing is read or written across organisations. Flag: TEST_TRIP_AUTO (on).
"""
from __future__ import annotations

import logging
import math
import os
from datetime import datetime, timezone
from typing import Iterable, Optional

log = logging.getLogger("trip_quality")

EMULATOR_MODEL_WORDS = ("sdk_gphone", "sdk gphone", "android sdk built for", "google_sdk", "emulator", "goldfish",
                        "ranchu", "genymotion", "vbox86", "nox", "bluestacks", "ldplayer", "memu", "andy")
MOCK_MIN_FIXES = 3
MOCK_MIN_SHARE = 0.05
FEW_SPEEDS_MIN_S = 15 * 60
FEW_SPEEDS_MIN_FIXES = 100
FEW_SPEEDS_MAX = 10
EMULATOR_SPOT_M = 5000.0
EMULATOR_SPOT_MIN_FIXES = 3

REASONS = {
    "qa_account": ("A qa_ test organisation", "مؤسسة اختبار (qa_)"),
    "mock_location": ("The phone reported a mock (fake) location", "أبلغ الهاتف أن الموقع وهمي"),
    "emulator_device": ("Recorded on an emulator, not a phone", "سُجّلت على محاكي وليس على هاتف"),
    "emulator_location": ("Positions at an emulator's default place", "المواقع في المكان الافتراضي للمحاكي"),
    "few_speeds": ("Too few different speeds for a real drive", "عدد قليل جدًا من السرعات المختلفة لرحلة حقيقية"),
    "constant_speed": ("The speed barely changes (a simulation)", "السرعة شبه ثابتة (محاكاة)"),
}


def enabled() -> bool:
    return os.getenv("TEST_TRIP_AUTO", "1").strip().lower() not in ("0", "false", "off", "no")


def _dt(v) -> Optional[datetime]:
    import gps_filter
    try:
        return gps_filter.parse_dt(v) if v else None
    except Exception:
        return None


def is_qa(*names) -> bool:
    for n in names:
        s = (n or "").strip().lower()
        if s.startswith("qa_") or s.startswith("qa-") or s.startswith("qa ") or "qa_e2e" in s:
            return True
    return False


def emulator_model(models: Iterable[str]) -> Optional[str]:
    for m in models:
        s = (m or "").strip().lower()
        if s and any(w in s for w in EMULATOR_MODEL_WORDS):
            return m
    return None


def verdict(trip: dict, rows: list, *, models: Iterable[str] = (), org: Optional[dict] = None) -> dict:
    """Pure. `rows` = the trip's stored location_pings (all of them, with
    lat, lng, speed, recorded_at, mocked). Returns {"test", "reasons", "stats"}."""
    from eta_learn import EMULATOR_SPOTS
    import gps_filter
    reasons: list = []
    stats: dict = {"fixes": len(rows)}
    org = org or {}
    if is_qa(org.get("slug"), org.get("name")):
        reasons.append("qa_account")
    mocked = sum(1 for r in rows if r.get("mocked"))
    stats["mocked"] = mocked
    if mocked >= MOCK_MIN_FIXES and mocked >= MOCK_MIN_SHARE * max(1, len(rows)):
        reasons.append("mock_location")
    em = emulator_model(models)
    if em:
        reasons.append("emulator_device")
        stats["model"] = em
    near = 0
    for r in rows:
        if r.get("lat") is None or r.get("lng") is None:
            continue
        if any(gps_filter.haversine_m(float(r["lat"]), float(r["lng"]), a, b) <= EMULATOR_SPOT_M for a, b in EMULATOR_SPOTS):
            near += 1
            if near >= EMULATOR_SPOT_MIN_FIXES:
                break
    if near >= EMULATOR_SPOT_MIN_FIXES or (rows and near == len(rows)):
        reasons.append("emulator_location")
    speeds = [float(r["speed"]) for r in rows if r.get("speed") is not None and not r.get("is_outlier")]
    distinct = len({round(v, 1) for v in speeds})
    stats["distinct_speeds"] = distinct
    s, e = _dt(trip.get("started_at")), _dt(trip.get("ended_at"))
    ts = [_dt(r.get("recorded_at")) for r in rows if r.get("recorded_at")]
    ts = [t for t in ts if t]
    span = (max(ts) - min(ts)).total_seconds() if len(ts) >= 2 else ((e - s).total_seconds() if s and e else 0.0)
    stats["span_s"] = round(span)
    if span >= FEW_SPEEDS_MIN_S and len(speeds) >= FEW_SPEEDS_MIN_FIXES and distinct < FEW_SPEEDS_MAX:
        reasons.append("few_speeds")
    moving = [v for v in speeds if v >= 2.0]
    if len(moving) >= 20 and "few_speeds" not in reasons:
        mean = sum(moving) / len(moving)
        sd = math.sqrt(sum((v - mean) ** 2 for v in moving) / len(moving))
        common = max(_counts([round(v, 2) for v in moving]).values())
        if (mean and sd / mean < 0.02) or common >= 0.5 * len(moving):
            reasons.append("constant_speed")
    return {"test": bool(reasons), "reasons": reasons, "stats": stats}


def _counts(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out or {None: 0}


def reasons_text(codes: Iterable[str], lang: str = "ar") -> list:
    i = 1 if lang == "ar" else 0
    return [REASONS.get(c, (c, c))[i] for c in codes or []]


# ── loading + applying ──────────────────────────────────────────────────────
def models_for(trip: dict, beats: Optional[list] = None, events: Optional[list] = None) -> list:
    """Phone models the trip's own records name (last phone report, check-ins, app start)."""
    out = []

    def add(d):
        if isinstance(d, dict):
            for k in ("model", "device", "product", "hardware", "brand_model"):
                if d.get(k):
                    out.append(str(d[k]))
            if d.get("manufacturer") and d.get("model"):
                out.append(f"{d['manufacturer']} {d['model']}")
    add(trip.get("last_phone"))
    for b in beats or []:
        add(b.get("phone"))
    for e in events or []:
        add(e.get("payload"))
        add((e.get("payload") or {}).get("_app") if isinstance(e.get("payload"), dict) else None)
    return out


def _load(trip_id: str) -> tuple:
    from database import supabase
    rows, off = [], 0
    while off < 60000:
        try:
            chunk = (supabase.table("location_pings").select("lat, lng, speed, recorded_at, is_outlier, mocked")
                     .eq("trip_id", trip_id).order("recorded_at", desc=False).range(off, off + 999).execute().data) or []
        except Exception:
            chunk = (supabase.table("location_pings").select("lat, lng, speed, recorded_at, is_outlier")
                     .eq("trip_id", trip_id).order("recorded_at", desc=False).range(off, off + 999).execute().data) or []
        rows += chunk
        if len(chunk) < 1000:
            break
        off += 1000
    try:
        beats = (supabase.table("trip_heartbeats").select("phone").eq("trip_id", trip_id).not_.is_("phone", "null")
                 .limit(50).execute().data) or []
    except Exception:
        beats = []
    try:
        events = (supabase.table("trip_events").select("type, payload").eq("trip_id", trip_id)
                  .in_("type", ["app.start", "ready.check", "svc.started"]).limit(20).execute().data) or []
    except Exception:
        events = []
    return rows, beats, events


def check(trip: dict, *, write: bool = True, org: Optional[dict] = None, data: Optional[tuple] = None) -> Optional[dict]:
    """Judge one finished trip; store the automatic flag unless an admin decided.
    Returns the verdict (with "changed") or None when skipped. Never raises."""
    if not enabled() or not trip or trip.get("status") == "active":
        return None
    try:
        from database import supabase
        if org is None:
            o = (supabase.table("organizations").select("slug, name").eq("id", trip["org_id"]).limit(1).execute().data) or [{}]
            org = o[0]
        rows, beats, events = data if data is not None else _load(trip["id"])
        v = verdict(trip, rows, models=models_for(trip, beats, events), org=org)
        v["changed"] = False
        if trip.get("is_test_source") == "admin" or (trip.get("is_test_set_by") and trip.get("is_test_source") != "auto"):
            v["admin_decided"] = True
            return v
        want = v["test"]
        if write and (bool(trip.get("is_test")) != want or (want and trip.get("is_test_reasons") != v["reasons"])):
            if want or trip.get("is_test_source") == "auto":
                upd = {"is_test": want, "is_test_source": "auto" if want else None,
                       "is_test_reasons": v["reasons"] if want else None,
                       "is_test_set_at": datetime.now(timezone.utc).isoformat(), "is_test_set_by": None}
                supabase.table("trips").update(upd).eq("id", trip["id"]).execute()
                v["changed"] = True
                v["events"] = mark_events(trip, want, v["reasons"])
        return v
    except Exception as exc:
        log.warning("test-trip check %s failed: %s", (trip or {}).get("id"), str(exc)[:160])
        return None


AUTO_NAME = "Automatic check"


def mark_events(trip: dict, test: bool, reasons: list) -> int:
    """A test trip's alerts are closed as "test" (Task 5's outcome): they leave
    driver scores and reports like any alert an admin marked as a test. Undone
    when the automatic flag is removed. Alerts an admin already closed are kept."""
    from database import supabase
    import event_engine
    now = datetime.now(timezone.utc).isoformat()
    n = 0
    try:
        if test:
            note = "؛ ".join(reasons_text(reasons, "ar"))
            rows = (supabase.table(event_engine.TABLE).select("id").eq("trip_id", trip["id"]).is_("resolution", "null")
                    .execute().data) or []
            for r in rows:
                supabase.table(event_engine.TABLE).update({
                    "resolution": "test", "resolved_at": now, "resolved_by": None, "resolved_by_name": AUTO_NAME,
                    "resolution_note": f"رحلة تجريبية (تلقائيًا): {note}", "is_read": True}).eq("id", r["id"]).execute()
                n += 1
        else:
            rows = (supabase.table(event_engine.TABLE).select("id").eq("trip_id", trip["id"]).eq("resolution", "test")
                    .eq("resolved_by_name", AUTO_NAME).execute().data) or []
            for r in rows:
                supabase.table(event_engine.TABLE).update({"resolution": None, "resolved_at": None, "resolved_by_name": None,
                                                           "resolution_note": None}).eq("id", r["id"]).execute()
                n += 1
    except Exception as exc:
        log.warning("test-trip events %s: %s", trip.get("id"), str(exc)[:160])
    return n


def backfill(limit: int = 500) -> dict:
    """Judge every finished trip that has no admin decision (safe to re-run)."""
    from database import supabase
    out = {"checked": 0, "flagged": 0, "changed": 0}
    rows = (supabase.table("trips").select("id, org_id, status, started_at, ended_at, is_test, is_test_set_by, is_test_source, "
                                           "is_test_reasons, last_phone").neq("status", "active").limit(limit).execute().data) or []
    for t in rows:
        v = check(t)
        if v is None:
            continue
        out["checked"] += 1
        out["flagged"] += int(v["test"])
        out["changed"] += int(v.get("changed"))
    return out


TRIP_COLS = "id, org_id, status, started_at, ended_at, is_test, is_test_set_by, is_test_source, is_test_reasons, last_phone"


def check_id(trip_id: str) -> Optional[dict]:
    """check() for a trip id (loads the row). Never raises."""
    try:
        from database import supabase
        rows = supabase.table("trips").select(TRIP_COLS).eq("id", trip_id).limit(1).execute().data
        return check(rows[0]) if rows else None
    except Exception as exc:
        log.info("test-trip check %s skipped: %s", trip_id, str(exc)[:120])
        return None
