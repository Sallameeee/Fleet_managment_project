"""TRANSPORT MODULE — drivers and buses: add, edit, leave, hand over, and the
drivers' sign-in (phone number + a 6-digit code the office issues).

Sign-in, and why it is safe with such a short code
  * the code is stored only as a salted, slow hash (PBKDF2, 210 000 rounds);
  * 8 wrong tries for one phone lock it for 15 minutes, doubling up to a day;
    40 wrong tries from one address lock that address (tr_login_guard, keys hashed);
  * one answer for every failure, and the same work is done when the phone does
    not exist, so nobody can learn which numbers are drivers;
  * a new code signs the driver out everywhere.
The session itself is a normal Supabase one (it renews itself, so the driver
stays signed in): its password is derived on the server and never leaves it.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Optional

import httpx
from fastapi import HTTPException

import transport_core as tc
import transport_lines as tl
import database
from database import supabase
from utils import synthesize_login_email

log = logging.getLogger("transport_people")
ROUNDS = 210_000
TRIES_PHONE, TRIES_IP = 8, 40
WINDOW_MIN = 15
LICENCES = ("first", "second", "third", "private")
_auth_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="transport-auth")

BAD_LOGIN = {"ar": "الرقم أو الرمز غير صحيح. راجع الرمز مع المكتب.", "en": "The number or the code is not right. Check the code with the office."}


# ── codes and sessions ──────────────────────────────────────────────────────
def _hash(code: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), ROUNDS).hex()


def _password(profile_id: str, version: int) -> str:
    """The account's real password: only this server can work it out."""
    key = (os.getenv("TRANSPORT_LOGIN_SECRET") or getattr(database, "SUPABASE_SERVICE_KEY", None) or "").encode()
    return "Tr1!" + hmac.new(key, f"transport-driver:{profile_id}:{version}".encode(), hashlib.sha256).hexdigest()


def _guard_key(kind: str, v: str) -> str:
    return kind + ":" + hashlib.sha256(f"tr-login:{v}".encode()).hexdigest()[:40]


def _guards(keys: list) -> dict:
    return {r["key"]: r for r in tc.rows(supabase.table("tr_login_guard").select("*").in_("key", keys))}


def _fail(key: str, row: Optional[dict], limit: int) -> None:
    now = tc.now_utc()
    n = int((row or {}).get("fails") or 0)
    start = datetime.fromisoformat(row["window_at"].replace("Z", "+00:00")) if row else now
    if row and now - start > timedelta(hours=24):
        n, start = 0, now
    n += 1
    lock = None
    if n >= limit and n % max(1, limit // 2) == 0:
        lock = (now + timedelta(minutes=min(1440, WINDOW_MIN * 2 ** max(0, (n - limit) // max(1, limit // 2))))).isoformat()
    supabase.table("tr_login_guard").upsert({"key": key, "fails": n, "window_at": start.isoformat(),
                                             "locked_until": lock or (row or {}).get("locked_until"), "updated_at": now.isoformat()}).execute()


def driver_login(phone: str, code: str, address: str) -> dict:
    p, c = tc.norm_phone(phone) or "", "".join(ch for ch in tc.en_digits(code) if ch.isdigit())
    kp, ki = _guard_key("p", p), _guard_key("ip", address or "?")
    g = _guards([kp, ki])
    now = tc.now_utc().isoformat()
    for r in g.values():
        if r.get("locked_until") and r["locked_until"] > now:
            mins = max(1, int((datetime.fromisoformat(r["locked_until"].replace("Z", "+00:00")) - tc.now_utc()).total_seconds() // 60) + 1)
            raise HTTPException(429, {"ar": f"محاولات كثيرة. حاول بعد {tc.ar_digits(mins)} دقيقة أو اطلب رمزًا جديدًا من المكتب.",
                                      "en": f"Too many tries. Try again in {mins} min, or ask the office for a new code."})
    cands = tc.rows(supabase.table("tr_drivers").select("profile_id, org_id, status, code_hash, code_salt, code_version").eq("phone_norm", p)
                    .not_.is_("code_hash", "null").limit(5)) if len(p) >= 8 else []
    hit = None
    for d in cands:
        if hmac.compare_digest(_hash(c, d["code_salt"]), d["code_hash"]) and hit is None:
            hit = d
    if not cands:
        _hash(c or "0", "00" * 16)                       # the same work, so timing tells nothing
    if not hit:
        _fail(kp, g.get(kp), TRIES_PHONE)
        _fail(ki, g.get(ki), TRIES_IP)
        raise HTTPException(401, BAD_LOGIN)
    prof = tc.rows(supabase.table("profiles").select("id, name, role, org_id, email, is_active").eq("id", hit["profile_id"]).limit(1))
    org = tc.rows(supabase.table("organizations").select("status, module").eq("id", hit["org_id"]).limit(1))
    if not prof or prof[0].get("role") != "driver" or prof[0].get("is_active") is False or hit["status"] != "active" or not org \
            or org[0]["status"] != "active" or org[0]["module"] != tc.MODULE:
        raise HTTPException(403, {"ar": "حسابك متوقف. تواصل مع المكتب.", "en": "Your account is paused. Please contact the office."})
    data = _session(prof[0], int(hit.get("code_version") or 0))
    supabase.table("tr_login_guard").delete().eq("key", kp).execute()
    supabase.table("tr_drivers").update({"last_login_at": now}).eq("profile_id", hit["profile_id"]).execute()
    return {"prof": prof[0], "data": data}


def _grant(email: str, password: str) -> httpx.Response:
    return httpx.post(f"{database.SUPABASE_URL}/auth/v1/token", params={"grant_type": "password"}, timeout=15,
                      headers={"apikey": os.getenv("SUPABASE_ANON_KEY") or "", "Content-Type": "application/json"},
                      json={"email": email, "password": password})


def _session(prof: dict, version: int) -> dict:
    pw = _password(prof["id"], version)
    try:
        r = _grant(prof["email"], pw)
        if r.status_code in (400, 401, 403):             # first sign-in after a key change: set it again
            supabase.auth.admin.update_user_by_id(prof["id"], {"password": pw})
            r = _grant(prof["email"], pw)
    except httpx.HTTPError:
        raise HTTPException(503, {"ar": "الخدمة غير متاحة الآن. حاول بعد قليل.", "en": "The service is not available now. Try again soon."})
    if r.status_code != 200:
        log.warning("driver session refused: %s", r.status_code)
        raise HTTPException(503, {"ar": "الخدمة غير متاحة الآن. حاول بعد قليل.", "en": "The service is not available now. Try again soon."})
    return r.json()


def issue_code(refs: tc.Refs, driver_id: str) -> str:
    """A new sign-in code (shown once, stored only hashed); older sessions end."""
    d = refs.drivers.get(driver_id)
    tc.need(d is not None, 404, "Driver not found.")
    if not d.get("phone_norm"):
        raise tc.bad(f"أضف رقم موبايل للسائق {d['name']} أولًا.", f"Add a mobile number for {d['name']} first.")
    code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    got = tc.rows(supabase.table("tr_drivers").select("code_version, last_login_at").eq("profile_id", driver_id).limit(1))
    ver = int((got[0] if got else {}).get("code_version") or 0) + 1
    pw = _password(driver_id, ver)
    supabase.auth.admin.update_user_by_id(driver_id, {"password": pw})
    supabase.table("tr_drivers").update({"code_hash": _hash(code, salt), "code_salt": salt, "code_set_at": tc.now_utc().isoformat(),
                                         "code_version": ver}).eq("profile_id", driver_id).eq("org_id", refs.org_id).execute()
    if got and got[0].get("last_login_at"):
        try:
            import account_reset
            email = tc.rows(supabase.table("profiles").select("email").eq("id", driver_id).limit(1))
            account_reset.revoke_all_sessions(email[0]["email"], pw)
        except Exception as exc:
            log.warning("old sessions not ended: %s", str(exc)[:120])
    supabase.table("tr_login_guard").delete().eq("key", _guard_key("p", d["phone_norm"])).execute()
    return code


def issue_codes(refs: tc.Refs, ids: list) -> list:
    def one(i):
        try:
            return {"driver_id": i, "code": issue_code(refs, i)}
        except HTTPException as exc:
            return {"driver_id": i, "error": exc.detail}
        except Exception as exc:
            log.warning("code for %s failed: %s", i, str(exc)[:120])
            return {"driver_id": i, "error": {"ar": "تعذر إصدار الرمز. حاول مرة أخرى.", "en": "The code could not be made. Try again."}}
    out = list(_auth_pool.map(one, ids))
    tc.forget(refs.org_id)
    return out


def code_message(refs: tc.Refs, d: dict, code: str) -> str:
    return (f"السلام عليكم {d['name'].split(' ')[0]}،\nهذه بيانات دخولك إلى تطبيق RouteMind:\nرقم الموبايل: {d.get('phone_norm') or d.get('phone')}\n"
            f"رمز الدخول: {code}\n\nافتح التطبيق واختر «سائق في شركة نقل».")


# ── drivers ─────────────────────────────────────────────────────────────────
INFO = ("employment", "contractor", "licence_type", "licence_expiry", "usual_vehicle_id", "home_name", "home_lat", "home_lng", "notes",
        "work_start_min", "work_start_max", "work_end_min", "work_end_max", "work_text", "name_aliases", "private_car",
        "home_approx", "areas", "hours_guess")


def _info(body: dict, refs: tc.Refs) -> dict:
    f = {k: body[k] for k in INFO if k in body}
    if f.get("licence_type") and f["licence_type"] not in LICENCES:
        raise tc.bad("نوع الرخصة غير معروف.", "Unknown licence type.")
    if "employment" in f and f["employment"] not in ("employee", "subcontractor"):
        f["employment"] = "employee"
    if f.get("licence_expiry"):
        f["licence_expiry"] = str(f["licence_expiry"])[:10]
        date.fromisoformat(f["licence_expiry"])
    for k in ("home_lat", "home_lng"):
        if k in f:
            f[k] = float(f[k]) if f[k] not in (None, "") else None
            f.setdefault("home_approx", False)           # whoever writes a point has placed it, unless they say it is only the area
    if "home_approx" in f:
        f["home_approx"] = bool(f["home_approx"])
    hours = [k for k in ("work_start_min", "work_start_max", "work_end_min", "work_end_max") if k in f]
    for k in hours:
        f[k] = int(f[k]) if f[k] not in (None, "") else None
        if f[k] is not None and not 0 <= f[k] <= 2880:
            raise tc.bad("ساعات العمل غير صحيحة.", "The working hours are not valid.")
    if hours:                                            # one hour given = both ends of "8 or 9" are that hour
        for a, b in (("work_start_min", "work_start_max"), ("work_end_min", "work_end_max")):
            lo, hi = f.get(a), f.get(b)
            lo, hi = lo if lo is not None else hi, hi if hi is not None else lo
            if a in f or b in f:
                f[a], f[b] = (min(lo, hi), max(lo, hi)) if lo is not None else (None, None)
        if f.get("work_start_min") is not None and f.get("work_end_max") is not None and f["work_end_max"] <= f["work_start_min"]:
            raise tc.bad("نهاية العمل يجب أن تكون بعد بدايته.", "The end must come after the start.")
        f["hours_guess"] = False                         # a person has written them
    if "hours_guess" in f:
        f["hours_guess"] = bool(f["hours_guess"])
    if "areas" in f:                                     # {zone: "own" (his area) | "never" (does not go there)}
        f["areas"] = {z: v for z, v in (f["areas"] or {}).items() if z in refs.zones and v in ("own", "never")}
    if "work_text" in f:
        f["work_text"] = tc.clean(f["work_text"])[:120] or None
    if "name_aliases" in f:
        f["name_aliases"] = [t for t in dict.fromkeys(tc.clean(x)[:80] for x in f["name_aliases"] or []) if tc.norm(t)][:20]
    if "private_car" in f:
        f["private_car"] = bool(f["private_car"])
    if f.get("usual_vehicle_id") and f["usual_vehicle_id"] not in refs.vehicles:
        f["usual_vehicle_id"] = None
    return f


def phone_owner(refs: tc.Refs, p: Optional[str], but: Optional[str] = None) -> Optional[dict]:
    return next((d for d in refs.drivers.values() if p and d.get("phone_norm") == p and d["id"] != but and d["status"] != "removed"), None)


def check_phone(refs: tc.Refs, phone, but: Optional[str] = None) -> Optional[str]:
    p = tc.norm_phone(phone)
    if not p:
        return None
    if not tc.phone_ok(p):
        raise tc.bad(f"رقم الموبايل {phone} غير صحيح.", f"The mobile number {phone} is not valid.")
    o = phone_owner(refs, p, but)
    if o:
        raise tc.bad(f"رقم الموبايل {p} مسجل للسائق {o['name']}.", f"{p} already belongs to {o['name']}.", 409)
    return p


def add_driver(refs: tc.Refs, body: dict) -> dict:
    name = tc.clean(body.get("name"))
    if len(name) < 2:
        raise tc.bad("اكتب اسم السائق.", "Type the driver's name.")
    p = check_phone(refs, body.get("phone"))
    info = _info(body, refs)
    username = f"d{p}" if p else f"d{secrets.token_hex(5)}"
    pid = None
    email = synthesize_login_email(f"{username}-{secrets.token_hex(2)}", refs.org_id)
    try:
        pid = supabase.auth.admin.create_user({"email": email, "password": "Tr0!" + secrets.token_hex(24), "email_confirm": True}).user.id
        taken = tc.rows(supabase.table("profiles").select("id").eq("org_id", refs.org_id).eq("username", username).limit(1))
        supabase.table("profiles").insert({"id": pid, "org_id": refs.org_id, "name": name, "email": email, "phone": p, "role": "driver",
                                           "username": username if not taken else f"{username}-{secrets.token_hex(2)}", "permissions": {},
                                           "is_active": True, "license_expiry_date": info.get("licence_expiry")}).execute()
        supabase.table("tr_drivers").insert({"profile_id": pid, "org_id": refs.org_id, "phone_norm": p, **info}).execute()
    except Exception as exc:
        if pid:                                          # never leave half a driver behind
            try:
                supabase.table("profiles").delete().eq("id", pid).execute()
                supabase.auth.admin.delete_user(pid)
            except Exception:
                pass
        if "tr_drivers_phone_idx" in str(exc):
            raise tc.bad(f"رقم الموبايل {p} مسجل لسائق آخر.", f"{p} already belongs to another driver.", 409)
        log.warning("add driver failed: %s", str(exc)[:200])
        raise tc.bad("تعذر حفظ السائق. حاول مرة أخرى.", "The driver could not be saved. Try again.", 502)
    return {"id": pid, "name": name, "phone_norm": p}


def add_drivers(refs: tc.Refs, items: list) -> list:
    """Many at once, each on its own: one bad row never stops the rest."""
    seen: set = set()

    def one(b):
        try:
            return {"ok": True, **add_driver(refs, b)}
        except HTTPException as exc:
            return {"ok": False, "name": b.get("name"), "error": exc.detail}
    todo, out = [], []
    for b in items:
        p = tc.norm_phone(b.get("phone"))
        if p and p in seen:
            out.append({"ok": False, "name": b.get("name"), "error": {"ar": f"رقم الموبايل {p} مكرر في القائمة.", "en": f"{p} is twice in the list."}})
            continue
        seen.add(p)
        todo.append(b)
    out += list(_auth_pool.map(one, todo))
    tc.forget(refs.org_id)
    return out


def edit_driver(refs: tc.Refs, did: str, body: dict) -> None:
    d = refs.drivers.get(did)
    tc.need(d is not None, 404, "Driver not found.")
    prof: dict = {}
    info = _info(body, refs)
    if "home_approx" not in body and "home_lat" in info and (info["home_lat"], info.get("home_lng")) == (d.get("home_lat"), d.get("home_lng")):
        info.pop("home_approx", None)                    # the same point came back with the rest of the form: nobody placed it
    if "name" in body:
        prof["name"] = tc.clean(body["name"])
        if len(prof["name"]) < 2:
            raise tc.bad("اكتب اسم السائق.", "Type the driver's name.")
    if "phone" in body:
        p = check_phone(refs, body["phone"], did)
        prof["phone"] = info["phone_norm"] = p
        if p != d.get("phone_norm"):
            info["code_hash"] = None                     # the old code belonged to the old number
    if "licence_expiry" in info:
        prof["license_expiry_date"] = info["licence_expiry"]
    if prof:
        supabase.table("profiles").update(prof).eq("id", did).eq("org_id", refs.org_id).execute()
    if info:
        supabase.table("tr_drivers").upsert({"profile_id": did, "org_id": refs.org_id, **info}).execute()
    tc.forget(refs.org_id)


def set_driver_status(refs: tc.Refs, did: str, status: str, note: Optional[str]) -> None:
    d = refs.drivers.get(did)
    tc.need(d is not None, 404, "Driver not found.")
    tc.need(status in ("active", "suspended", "removed"), 400, "Unknown status.")
    if status == "active" and d.get("phone_norm") and phone_owner(refs, d["phone_norm"], did):
        raise tc.bad("رقم موبايل هذا السائق مسجل الآن لسائق آخر. غيّر الرقم أولًا.", "This driver's number now belongs to another driver. Change it first.", 409)
    supabase.table("tr_drivers").upsert({"profile_id": did, "org_id": refs.org_id, "status": status, "status_note": note,
                                         "status_at": tc.now_utc().isoformat(), **({"code_hash": None} if status == "removed" else {})}).execute()
    supabase.table("profiles").update({"is_active": status == "active"}).eq("id", did).eq("org_id", refs.org_id).execute()
    tc.forget(refs.org_id)


# ── buses ───────────────────────────────────────────────────────────────────
V_INFO = ("model", "ownership", "contractor", "licence_expiry", "notes")


def _bus(refs: tc.Refs, body: dict, vid: Optional[str]) -> tuple:
    v: dict = {}
    if "no" in body:
        v["bus_number"] = tc.en_digits(tc.clean(body["no"]))
        if not v["bus_number"]:
            raise tc.bad("اكتب رقم الحافلة.", "Type the bus number.")
        o = next((x for x in refs.vehicles.values() if tc.norm(x["no"]) == tc.norm(v["bus_number"]) and x["id"] != vid and x["status"] != "removed"), None)
        if o:
            raise tc.bad(f"رقم الحافلة {v['bus_number']} مسجل من قبل.", f"Bus {v['bus_number']} already exists.", 409)
    info = {k: body[k] for k in V_INFO if k in body}
    if "plate" in body:
        v["plate_number"] = tc.clean(body["plate"]) or None
        info["plate_norm"] = tc.norm_plate(body["plate"])
        o = next((x for x in refs.vehicles.values() if info["plate_norm"] and x.get("plate_norm") == info["plate_norm"] and x["id"] != vid
                  and x["status"] != "removed"), None)
        if o:
            raise tc.bad(f"اللوحة {v['plate_number']} مسجلة للحافلة {o['no']}.", f"Plate {v['plate_number']} belongs to bus {o['no']}.", 409)
    if "seats" in body:
        try:
            v["capacity"] = int(tc.en_digits(body["seats"])) if body["seats"] not in (None, "") else None
        except ValueError:
            raise tc.bad("عدد المقاعد غير صحيح.", "The number of seats is not valid.")
        if v["capacity"] is not None and not 1 <= v["capacity"] <= 120:
            raise tc.bad("عدد المقاعد غير صحيح.", "The number of seats is not valid.")
    if info.get("licence_expiry"):
        info["licence_expiry"] = str(info["licence_expiry"])[:10]
        date.fromisoformat(info["licence_expiry"])
    if info.get("ownership") not in (None, "owned", "subcontractor"):
        info["ownership"] = "owned"
    return v, info


def save_bus(refs: tc.Refs, body: dict, vid: Optional[str] = None) -> str:
    tc.need(vid is None or vid in refs.vehicles, 404, "Bus not found.")
    v, info = _bus(refs, body if vid else {"no": None, **body}, vid)
    if vid:
        if v:
            supabase.table("vehicles").update(v).eq("id", vid).eq("org_id", refs.org_id).execute()
    else:
        vid = supabase.table("vehicles").insert({**v, "org_id": refs.org_id}).execute().data[0]["id"]
    supabase.table("tr_vehicles").upsert({"vehicle_id": vid, "org_id": refs.org_id, **info}).execute()
    tc.forget(refs.org_id)
    return vid


def set_bus_status(refs: tc.Refs, vid: str, status: str, note: Optional[str]) -> None:
    tc.need(vid in refs.vehicles, 404, "Bus not found.")
    tc.need(status in ("active", "maintenance", "out", "removed"), 400, "Unknown status.")
    supabase.table("tr_vehicles").upsert({"vehicle_id": vid, "org_id": refs.org_id, "status": status, "status_note": note,
                                          "status_at": tc.now_utc().isoformat()}).execute()
    supabase.table("vehicles").update({"is_active": status == "active"}).eq("id", vid).eq("org_id", refs.org_id).execute()
    tc.forget(refs.org_id)


# ── who holds what, and handing it over ─────────────────────────────────────
def holds(refs: tc.Refs, kind: str, sid: str) -> dict:
    """The lines and coming trips a driver or a bus still has."""
    key = "default_driver_id" if kind == "driver" else "default_vehicle_id"
    trips = tl.upcoming(refs.org_id, **({"driver_id": sid} if kind == "driver" else {"vehicle_id": sid}))
    trips = [t for t in trips if not t.get("trip_id")]
    lines = {t["line_id"] for t in trips if t.get("line_id")}
    lines |= {x["id"] for x in refs.lines.values() if x.get(key) == sid and not x.get("archived_at")}
    lines |= {r["line_id"] for r in refs.runs.values() if r.get(key) == sid and r["active"]}
    return {"lines": sorted(lines, key=lambda i: refs.lines[i]["code"] if i in refs.lines else ""), "trips": trips}


def hand_over(refs: tc.Refs, kind: str, sid: str, who: dict, *, to: dict, d_from: date, d_to: Optional[date], usual: bool) -> dict:
    """Give the coming trips of a driver (or bus) to others in one step. `to`:
    {line_id: new_id or null}; '*' = every other line. d_to None = from now on."""
    import transport_plan as tp
    field = "driver_id" if kind == "driver" else "vehicle_id"
    pool = refs.drivers if kind == "driver" else refs.vehicles
    for v in to.values():
        tc.need(v is None or v in pool, 400, "Unknown driver or bus.")
    h = holds(refs, kind, sid)
    by_day: dict = {}
    for t in h["trips"]:
        if t["plan_date"] < d_from.isoformat() or (d_to and t["plan_date"] > d_to.isoformat()):
            continue
        if t.get("line_id") not in to and "*" not in to:
            continue
        new = to.get(t.get("line_id"), to.get("*"))
        by_day.setdefault(t["plan_date"], []).append({"id": t["id"], "set": {field: new}, "was": {field: sid}})
    n = 0
    batches = []
    for day, ch in sorted(by_day.items()):
        res = tp.apply(refs.org_id, date.fromisoformat(day), ch, who, scope="day" if d_to else "on", source="handover")
        n += len(ch)
        batches.append({"date": day, "batch": res["batch"]})
    if usual:
        key = "default_driver_id" if kind == "driver" else "default_vehicle_id"
        now = tc.now_utc().isoformat()
        for i in h["lines"]:
            line = refs.lines.get(i)
            if line and line.get(key) == sid and (i in to or "*" in to):
                supabase.table("tr_lines").update({key: to.get(i, to.get("*")), "defaults_at": now}).eq("id", i).eq("org_id", refs.org_id).execute()
        for r in refs.runs.values():
            if r.get(key) == sid and (r["line_id"] in to or "*" in to):
                supabase.table("tr_runs").update({key: to.get(r["line_id"], to.get("*"))}).eq("id", r["id"]).eq("org_id", refs.org_id).execute()
        tc.forget(refs.org_id)
    return {"trips": n, "batches": batches}
