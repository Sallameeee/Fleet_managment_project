"""TRANSPORT MODULE — shared ground: who may call it, settings, text clean-up,
and the organisation's reference data (lines, drivers, buses …) in memory.

Everything under /transport belongs to organisations whose module is
'transport' (employee-transport companies). `caller` / `editor` / `admin` /
`driver` below are the only doors: a University or School user gets 403 here,
and every query is filtered by the caller's own org_id.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from fastapi import Depends, HTTPException, status

import module_orgs
from auth import get_current_user
from capacity_logic import LOCAL_TZ
from database import retry_transient, supabase

log = logging.getLogger("transport")

MODULE = "transport"
STAFF = ("owner", "manager", "dispatcher", "viewer")
EDITORS = ("owner", "manager", "dispatcher")
ADMINS = ("owner", "manager")

DEFAULTS: dict = {
    "turnaround_min": 10,        # minutes a driver needs between two trips, on top of the drive
    "rest_hours": 8,             # rest between the last trip of a day and the first of the next
    "day_hours": 16,             # longest working day, first departure to last arrival (0 = not checked)
    "late_min": 10,              # later than this at the last stop = the trip was late
    "unconfirmed_min": 60,       # a driver who has not confirmed this long before departure needs a call
    "prepare_hour": 12,          # tomorrow's plan is prepared from this hour
    "confirm_required": True,
    "whatsapp": {"on_publish": True, "only_unconfirmed": False, "remind_min": 90},
    "device_silent_min": 3,      # a device silent this long hands over to the driver's phone
    "office_phone": None,        # the number the driver app calls
    "currency": "EGP",
    # a work site's daily sheet -> trips
    "sheet": {"seats": 9,              # people in one vehicle
              "bus_from": 3,           # fewer than this ride in a private car
              "before_min": 30,        # the last rider is dropped this long before the shift
              "leave_within_min": 30,  # after a shift ends the vehicle may leave up to this much later
              "cutoff_min": 180,       # a departure before this hour belongs to the day before
              "stop_min": 4},          # added to a drive for each pickup point
    # how the engine shares the trips out (transport_dispatch.py)
    "dispatch": {"soft_hours": 14,     # a driver's day, from his first trip to the end of his last: rather not longer than this ...
                 "hard_hours": 16,     # ... and never longer than this
                 "handover_min": 15,   # between two drivers of one bus
                 "margin_min": 0,      # kept free between two trips, on top of the drive and turnaround_min
                 "car_riders": 2,      # one of our drivers with a private car takes up to this many people, and rather no more than fill a car
                 "early_pct": 15,      # what a departure after the cutoff of last night's sheet weighs against a trip of the day itself: companies
                                       # keep their drivers for the morning, and give them those only where they fit (100 = the same as any trip)
                 "hard_gap_min": 60,   # two trips the same way, this close and in the crowded hours: the second gets the company's mark for a hard one (0 = never)
                 "drive_pct": 100,     # 110 = every drive is taken to be a tenth slower
                 "sites": []},         # the work sites whose trips are handed out ([] = all of them)
}
BOUNDS = {"turnaround_min": (0, 90), "rest_hours": (0, 14), "day_hours": (0, 24), "late_min": (1, 60), "unconfirmed_min": (10, 600),
          "prepare_hour": (0, 23), "device_silent_min": (1, 30)}
SHEET_BOUNDS = {"seats": (1, 60), "bus_from": (1, 60), "before_min": (0, 120), "leave_within_min": (0, 120), "cutoff_min": (0, 359), "stop_min": (0, 30)}
DISPATCH_BOUNDS = {"soft_hours": (4, 20), "hard_hours": (4, 20), "handover_min": (0, 90), "margin_min": (0, 60), "car_riders": (1, 14), "early_pct": (1, 100), "hard_gap_min": (0, 120), "drive_pct": (80, 200)}
WHOLE = {"sheet": SHEET_BOUNDS, "dispatch": DISPATCH_BOUNDS}


def _setting(group: str, key: str, v):
    """One value of a group of settings, as it may be saved."""
    if key == "sites":
        return [str(x) for x in v][:50] if isinstance(v, (list, tuple)) else []
    return _whole(v, *WHOLE[group][key], DEFAULTS[group][key]) if group in WHOLE else v


def _whole(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return default

_pool = ThreadPoolExecutor(max_workers=10, thread_name_prefix="transport-read")


def enabled() -> bool:
    return os.getenv("TRANSPORT_MODULE", "1").strip().lower() not in ("0", "false", "off", "no")


# ── who may call ────────────────────────────────────────────────────────────
def _member(user: dict) -> dict:
    if not enabled() or not module_orgs.is_transport(user.get("org_id")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This area is for transport companies.")
    return user


def caller(user: dict = Depends(get_current_user)) -> dict:
    """Office staff of a transport company (view)."""
    _member(user)
    if user.get("role") not in STAFF:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This area is for the office.")
    return user


def editor(user: dict = Depends(caller)) -> dict:
    if user.get("role") not in EDITORS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can view, but not change.")
    return user


def admin(user: dict = Depends(caller)) -> dict:
    if user.get("role") not in ADMINS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner or a manager can do this.")
    return user


def driver(user: dict = Depends(get_current_user)) -> dict:
    _member(user)
    if user.get("role") != "driver":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This area is for drivers.")
    return user


# ── time ────────────────────────────────────────────────────────────────────
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def today() -> date:
    return datetime.now(LOCAL_TZ).date()


def dow(d: date) -> int:
    """0 = Sunday .. 6 = Saturday (the way tr_lines.days is stored)."""
    return (d.weekday() + 1) % 7


def at(day: date, minutes: float) -> datetime:
    """The moment `minutes` after midnight of a plan day (may be the next day), in UTC."""
    base = datetime(day.year, day.month, day.day, tzinfo=LOCAL_TZ)
    local = base + timedelta(minutes=float(minutes))
    return local.replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc)


def minute_of(day: date, moment: Optional[datetime] = None) -> float:
    """Minutes from midnight of `day` (local) to `moment` (default now)."""
    m = (moment or now_utc()).astimezone(LOCAL_TZ)
    base = datetime(day.year, day.month, day.day)
    return (m.replace(tzinfo=None) - base).total_seconds() / 60.0


def hm(minutes) -> str:
    if minutes is None:
        return ""
    m = int(round(float(minutes))) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def hm12(minutes, lang: str = "ar") -> str:
    m = int(round(float(minutes))) % 1440
    h, mm = m // 60, m % 60
    h12 = h % 12 or 12
    if lang == "ar":
        return ar_digits(f"{h12}:{mm:02d}") + (" ص" if h < 12 else " م")
    return f"{h12}:{mm:02d} {'AM' if h < 12 else 'PM'}"


def parse_time(v) -> Optional[int]:
    """'7:30', '٧:٣٠ ص', '7.30', '19:05', '7:30 pm', an Excel time → minutes after midnight."""
    if v is None or v == "":
        return None
    if hasattr(v, "hour") and hasattr(v, "minute"):
        return v.hour * 60 + v.minute
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 0 <= v < 1:                                   # an Excel day fraction
            return int(round(v * 1440)) % 1440
        if float(v).is_integer() and 0 <= v <= 24:
            return int(v) % 24 * 60
        h, m = int(v), int(round((float(v) - int(v)) * 100))
        return h * 60 + m if h < 24 and m < 60 else None
    t = en_digits(str(v)).strip().lower()
    m = re.search(r"(\d{1,2})\s*[:.٫,؛]?\s*(\d{2})?", t)
    if not m:
        return None
    h, mm = int(m.group(1)), int(m.group(2) or 0)
    if mm > 59 or h > 24:
        return None
    pm = bool(re.search(r"\bpm\b|م\b|مساء|عصر|ظهر", t))
    am = bool(re.search(r"\bam\b|ص\b|صباح|فجر", t))
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    return (h % 24) * 60 + mm


# ── text ────────────────────────────────────────────────────────────────────
_AR = "٠١٢٣٤٥٦٧٨٩"
_FA = "۰۱۲۳۴۵۶۷۸۹"
_TO_EN = {ord(c): str(i) for s in (_AR, _FA) for i, c in enumerate(s)}
_TO_AR = {ord(str(i)): c for i, c in enumerate(_AR)}


def en_digits(s) -> str:
    return str(s or "").translate(_TO_EN)


def ar_digits(s) -> str:
    return str(s if s is not None else "").translate(_TO_AR)


def clean(s) -> str:
    """Trim, one space between words, no invisible characters."""
    t = "".join(c for c in str(s if s is not None else "") if unicodedata.category(c) not in ("Cf", "Cc") or c in "\n\t")
    return re.sub(r"[ \t\u00a0]+", " ", t).strip()


_FOLD = {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه", "گ": "ك", "ک": "ك", "ی": "ي"}


def norm(s) -> str:
    """The form names are compared in: digits, alef / ya / ta-marbuta shapes,
    tashkeel, tatweel and case do not matter."""
    t = en_digits(clean(s)).lower()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c)) if t.isascii() is False else t
    t = "".join(_FOLD.get(c, c) for c in t if c != "ـ" and not ("\u064b" <= c <= "\u065f") and c != "\u0670" and c != "ء")
    t = re.sub(r"[\W_]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_phone(v) -> Optional[str]:
    """An Egyptian mobile in one shape (01xxxxxxxxx); other numbers keep their digits."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    d = re.sub(r"\D", "", en_digits(v))
    if not d:
        return None
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("20") and len(d) == 12:
        d = d[2:]
    if len(d) == 10 and d.startswith("1"):       # Excel dropped the leading zero
        d = "0" + d
    return d


def phone_ok(d: Optional[str]) -> bool:
    return bool(d) and (bool(re.fullmatch(r"01[0125]\d{8}", d)) or bool(re.fullmatch(r"\d{8,15}", d) and not d.startswith("01")))


def wa_phone(d: Optional[str]) -> Optional[str]:
    """The international form WhatsApp wants (no plus)."""
    d = norm_phone(d)
    if not d:
        return None
    return "20" + d[1:] if re.fullmatch(r"01\d{9}", d) else d


def norm_plate(v) -> Optional[str]:
    t = norm(v).replace(" ", "")
    return t or None


# ── database helpers ────────────────────────────────────────────────────────
def rows(q) -> list:
    return retry_transient(lambda: q.execute().data) or []


def all_rows(build: Callable, size: int = 1000) -> list:
    """Every row of a query, past PostgREST's 1000-row page. `build()` returns a fresh ordered query."""
    out: list = []
    while True:
        part = retry_transient(lambda: build().range(len(out), len(out) + size - 1).execute().data) or []
        out += part
        if len(part) < size:
            return out


def rpc(name: str, params: dict):
    return retry_transient(lambda: supabase.rpc(name, params).execute().data)


def parallel(**jobs) -> dict:
    futs = {k: _pool.submit(f) for k, f in jobs.items()}
    return {k: f.result() for k, f in futs.items()}


def chunks(xs: list, n: int = 150):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


# ── settings ────────────────────────────────────────────────────────────────
_settings: dict = {}


def settings(org_id: str) -> dict:
    hit = _settings.get(org_id)
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    r = rows(supabase.table("tr_settings").select("settings").eq("org_id", org_id).limit(1))
    s = merge_settings((r[0].get("settings") if r else None) or {})
    _settings[org_id] = (time.monotonic(), s)
    return s


def merge_settings(saved: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for k, v in (saved or {}).items():
        if k not in DEFAULTS or v is None:
            continue
        if isinstance(DEFAULTS[k], dict):
            if isinstance(v, dict):
                out[k].update({a: _setting(k, a, b) for a, b in v.items() if a in DEFAULTS[k] and b is not None})
        elif k in BOUNDS:
            try:
                lo, hi = BOUNDS[k]
                out[k] = max(lo, min(hi, float(v)))
                out[k] = int(out[k]) if float(out[k]).is_integer() else out[k]
            except (TypeError, ValueError):
                pass
        else:
            out[k] = v
    return out


def save_settings(org_id: str, patch: dict, by: Optional[str]) -> dict:
    r = rows(supabase.table("tr_settings").select("settings").eq("org_id", org_id).limit(1))
    cur = (r[0].get("settings") if r else None) or {}
    for k, v in patch.items():
        cur[k] = {**(cur.get(k) or {}), **v} if isinstance(v, dict) and isinstance(DEFAULTS.get(k), dict) else v
    eff = merge_settings(cur)
    supabase.table("tr_settings").upsert({"org_id": org_id, "settings": {**cur, **{k: eff[k] for k in DEFAULTS if k in cur}},
                                          "updated_at": now_utc().isoformat(), "updated_by": by}).execute()
    _settings.pop(org_id, None)
    return eff


# ── reference data ──────────────────────────────────────────────────────────
class Refs:
    """One organisation's lines, runs, clients, drivers, buses and rules, read
    together and kept for a minute (a change made here drops it at once)."""

    def __init__(self, org_id: str):
        t = supabase.table
        d0 = (today() - timedelta(days=1)).isoformat()
        got = parallel(
            org=lambda: rows(t("organizations").select("id, name, slug, is_demo, module").eq("id", org_id)),
            clients=lambda: all_rows(lambda: t("tr_clients").select("*").eq("org_id", org_id).order("name")),
            shifts=lambda: rows(t("tr_shifts").select("*").eq("org_id", org_id).order("start_min")),
            lines=lambda: all_rows(lambda: t("tr_lines").select("*").eq("org_id", org_id).order("code").order("id")),
            runs=lambda: all_rows(lambda: t("tr_runs").select("*").eq("org_id", org_id).order("depart_min").order("id")),
            profiles=lambda: all_rows(lambda: t("profiles").select("id, name, phone, is_active, role").eq("org_id", org_id)
                                      .eq("role", "driver").order("name").order("id")),
            dinfo=lambda: all_rows(lambda: t("tr_drivers").select("*").eq("org_id", org_id).order("profile_id")),
            vehicles=lambda: all_rows(lambda: t("vehicles").select("id, bus_number, plate_number, capacity, is_active").eq("org_id", org_id)
                                      .order("bus_number").order("id")),
            vinfo=lambda: all_rows(lambda: t("tr_vehicles").select("*").eq("org_id", org_id).order("vehicle_id")),
            absences=lambda: all_rows(lambda: t("tr_absences").select("*").eq("org_id", org_id).is_("cancelled_at", "null")
                                      .or_(f"to_date.is.null,to_date.gte.{d0}").order("from_date").order("id")),
            sites=lambda: rows(t("tr_sites").select("*").eq("org_id", org_id).order("created_at").order("id")),
            zones=lambda: all_rows(lambda: t("tr_zones").select("*").eq("org_id", org_id).order("name").order("id")),
            holidays=lambda: rows(t("tr_holidays").select("*").eq("org_id", org_id).order("day")),
            prefs=lambda: all_rows(lambda: t("tr_prefs").select("*").eq("org_id", org_id).order("created_at").order("id")),
            overrides=lambda: all_rows(lambda: t("tr_overrides").select("*").eq("org_id", org_id).is_("cancelled_at", "null")
                                       .gte("to_date", d0).order("created_at").order("id")),
            stand_ins=lambda: all_rows(lambda: t("tr_stand_ins").select("plan_date, driver_id, name, created_at").eq("org_id", org_id).order("plan_date").order("driver_id")),
        )
        self.org_id = org_id
        self.org = (got["org"] or [{}])[0]
        self.clients = {c["id"]: c for c in got["clients"]}
        self.shifts = got["shifts"]
        self.lines = {x["id"]: x for x in got["lines"]}
        self.runs = {r["id"]: r for r in got["runs"]}
        di = {d["profile_id"]: d for d in got["dinfo"]}
        self.drivers = {}
        for p in got["profiles"]:
            i = di.get(p["id"]) or {}
            self.drivers[p["id"]] = {**{k: v for k, v in i.items() if k not in ("code_hash", "code_salt")},
                                     "id": p["id"], "name": p["name"], "phone": p.get("phone"), "has_code": bool(i.get("code_hash")),
                                     "status": i.get("status") or ("active" if p.get("is_active") else "suspended")}
        # the bus that goes with a driver: the one on their page, or the bus of the line they usually drive
        by_line = {x["default_driver_id"]: x["default_vehicle_id"] for x in got["lines"] if x.get("active") and x.get("default_driver_id") and x.get("default_vehicle_id")}
        for did, d in self.drivers.items():
            d["own_bus"] = d.get("usual_vehicle_id") or by_line.get(did)
        vi = {v["vehicle_id"]: v for v in got["vinfo"]}
        self.vehicles = {}
        for v in got["vehicles"]:
            i = vi.get(v["id"]) or {}
            self.vehicles[v["id"]] = {**i, "id": v["id"], "no": v["bus_number"], "plate": v.get("plate_number"), "seats": v.get("capacity"),
                                      "status": i.get("status") or ("active" if v.get("is_active") else "out")}
        self.absences = got["absences"]
        self.stand_ins = {(s["driver_id"], s["plan_date"]): s for s in got["stand_ins"]}
        self.holidays = got["holidays"]
        self.sites = {s["id"]: s for s in got["sites"]}
        self.zones = {z["id"]: z for z in got["zones"]}
        self.prefs = got["prefs"]
        self.overrides = got["overrides"]
        self.runs_of: dict = {}
        for r in self.runs.values():
            self.runs_of.setdefault(r["line_id"], []).append(r)
        self.version = f"{time.time():.3f}"
        self._places: Optional[dict] = None
        self._lock = threading.Lock()

    # -- availability on a day --
    def absence(self, kind: str, sid: Optional[str], day: date, minute: Optional[float] = None) -> Optional[dict]:
        """The absence that covers the whole of that day; with a minute, also one that has begun by then. Somebody in his place makes up for
        it, unless it was written after that: then this person is off too."""
        d, found = day.isoformat(), None
        for a in self._off(kind, sid, d):
            if a["kind"] == kind and a["subject_id"] == sid and a["from_date"] <= d and (a["to_date"] is None or a["to_date"] >= d):
                since = a.get("from_min") if a["from_date"] == d else None
                if since is None:
                    return a
                if minute is not None and minute > since:
                    found = a
        return found

    def _off(self, kind: str, sid: Optional[str], d: str) -> list:
        s = self.stand_ins.get((sid, d)) if kind == "driver" else None
        return [a for a in self.absences if a["created_at"] > s["created_at"]] if s else self.absences

    def stand_in(self, did: Optional[str], day: date) -> Optional[str]:
        """Who works in this driver's place that day."""
        s = self.stand_ins.get((did, day.isoformat()))
        return s["name"] if s else None

    def name_on(self, did: Optional[str], day: date) -> str:
        """The name of whoever drives this driver's trips that day."""
        return self.stand_in(did, day) or (self.drivers.get(did) or {}).get("name") or ""

    def off_since(self, kind: str, sid: Optional[str], day: date) -> Optional[int]:
        """The minute of that day from which somebody is off, when he works before it."""
        d = day.isoformat()
        return min((a["from_min"] for a in self._off(kind, sid, d) if a["kind"] == kind and a["subject_id"] == sid and a["from_date"] == d and a.get("from_min") is not None), default=None)

    def driver_off(self, did: Optional[str], day: date, minute: Optional[float] = None) -> Optional[dict]:
        """Why a driver cannot work that day (or at that minute of it): {why, until, note} or None."""
        d = self.drivers.get(did)
        if d is None or d["status"] == "removed":
            return {"why": "left"}
        if d["status"] == "suspended":
            return {"why": "suspended", "note": d.get("status_note")}
        a = self.absence("driver", did, day, minute)
        if a:
            return {"why": "leave", "until": a.get("to_date"), "reason": a.get("reason"), "note": a.get("note"), **({"from_min": a["from_min"]} if a.get("from_min") is not None else {})}
        return None

    def vehicle_off(self, vid: Optional[str], day: date, minute: Optional[float] = None) -> Optional[dict]:
        v = self.vehicles.get(vid)
        if v is None or v["status"] == "removed":
            return {"why": "removed"}
        if v["status"] in ("maintenance", "out"):
            return {"why": v["status"], "note": v.get("status_note")}
        a = self.absence("vehicle", vid, day, minute)
        if a:
            return {"why": "maintenance", "until": a.get("to_date"), "note": a.get("note") or a.get("reason")}
        return None

    def holiday(self, client_id: Optional[str], day: date) -> Optional[dict]:
        d = day.isoformat()
        for h in self.holidays:
            if h["day"] == d and (h["client_id"] is None or h["client_id"] == client_id):
                return h
        return None

    def pref(self, driver_id: Optional[str], line_id: Optional[str], client_id: Optional[str]) -> Optional[dict]:
        """The dispatcher's strongest word about this driver here: never > avoid > prefer (the line's word before the client's)."""
        best = None
        rank = {"never": 3, "avoid": 2, "prefer": 1}
        for p in self.prefs:
            if p.get("driver_id") != driver_id or p["kind"] not in rank or driver_id is None:
                continue
            on_line, on_client = p.get("line_id") and p["line_id"] == line_id, p.get("client_id") and p["client_id"] == client_id and not p.get("line_id")
            if not (on_line or on_client):
                continue
            key = (rank[p["kind"]], 1 if on_line else 0)
            if best is None or key > best[0]:
                best = (key, p)
        return best[1] if best else None

    # -- where runs begin and end --
    def places(self) -> dict:
        """route_id -> {first, last: {lat, lng, name}, n} for every run's route."""
        with self._lock:
            if self._places is None:
                ids = list({r["route_id"] for r in self.runs.values() if r.get("route_id")})
                self._places = load_places(ids)
            return self._places

    def place(self, route_id: Optional[str]) -> dict:
        p = self.places()
        if route_id and route_id not in p:
            p.update(load_places([route_id]))
        return p.get(route_id) or {}

    # -- a trip of a work site has no line: its zones and its site say what it is --
    def ends(self, row: dict) -> dict:
        """Where a trip begins and ends: its road's first and last stop, or its zone's centre and its site."""
        if row.get("route_id"):
            return self.place(row["route_id"])
        site = self.sites.get(row.get("site_id"))
        if not site:
            return {}
        s = _spot(site)
        z = [x for x in (_spot(self.zones.get(i)) for i in row.get("zone_ids") or []) if x]
        far = max(z, key=lambda p: (p["lat"] - s["lat"]) ** 2 + (p["lng"] - s["lng"]) ** 2) if z and s else (z[0] if z else None)
        far = {**far, "area": True} if far else None             # the middle of an area, not a stop on a street
        return {"first": far, "last": s} if row.get("direction") == "in" else {"first": s, "last": far}

    def row_name(self, row: dict) -> str:
        """What to call a trip everywhere: its own name, its line's, its zones', its site's."""
        return row.get("name") or (self.lines.get(row.get("line_id")) or {}).get("name") or self.zones_name(row.get("zone_ids")) \
            or (self.sites.get(row.get("site_id")) or {}).get("name") or ""

    def row_for(self, row: dict) -> Optional[str]:
        """Who the trip is for: the client, or the work site."""
        return (self.clients.get(row.get("client_id")) or {}).get("name") or (self.sites.get(row.get("site_id")) or {}).get("name")

    def zones_name(self, ids: Optional[list]) -> str:
        return "، ".join(self.zones[i]["name"] for i in ids or [] if i in self.zones)


def _spot(x: Optional[dict]) -> Optional[dict]:
    return {"lat": x["lat"], "lng": x["lng"], "name": x["name"]} if x and x.get("lat") is not None and x.get("lng") is not None else None


def load_places(route_ids: list) -> dict:
    out: dict = {r: {} for r in route_ids}
    stops: list = []
    for part in chunks(route_ids, 60):
        stops += all_rows(lambda: supabase.table("route_stops").select("id, route_id, stop_order, name, lat, lng, arrival_time")
                          .in_("route_id", part).order("route_id").order("stop_order"))
    by: dict = {}
    for s in stops:
        by.setdefault(s["route_id"], []).append(s)
    for rid, ss in by.items():
        ss.sort(key=lambda s: s["stop_order"])
        out[rid] = {"first": ss[0], "last": ss[-1], "n": len(ss), "stops": ss}
    return out


_refs: dict = {}
_refs_lock = threading.Lock()
REFS_TTL_S = 60.0


def refs(org_id: str, fresh: bool = False) -> Refs:
    hit = _refs.get(org_id)
    if hit and not fresh and time.monotonic() - hit[0] < REFS_TTL_S:
        return hit[1]
    r = Refs(org_id)
    if hit and hit[1]._places and set(hit[1].runs) == set(r.runs) and all(hit[1].runs[i]["route_id"] == x["route_id"] for i, x in r.runs.items()) \
            and time.monotonic() - hit[0] < 600:
        r._places = hit[1]._places            # same routes: no need to read every stop again
    with _refs_lock:
        _refs[org_id] = (time.monotonic(), r)
    return r


def forget(org_id: str) -> None:
    with _refs_lock:
        _refs.pop(org_id, None)


def forget_places(org_id: str) -> None:
    hit = _refs.get(org_id)
    if hit:
        hit[1]._places = None


def actor(user: dict) -> dict:
    """Who made a change, for the change log."""
    imp = user.get("impersonation")
    return {"id": user["id"], "name": (user.get("name") or user.get("username") or "") + (" (RouteMind)" if imp else "")}


def need(cond, code: int, msg: str) -> None:
    if not cond:
        raise HTTPException(code, msg)


def bad(ar: str, en: str, code: int = 400) -> HTTPException:
    """An error the person can read in their language."""
    return HTTPException(code, detail={"ar": ar, "en": en})
