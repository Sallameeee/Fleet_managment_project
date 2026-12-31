"""TRANSPORT MODULE — the company's vehicles from its own iTrack account. READ ONLY.

iTrack does not send positions, it has to be asked. One background thread asks every
POLL_S seconds and hands each vehicle's newest place to the live map
(transport_engine.place_gps). Nothing else is fed: not the running trip, not its
stops, not the drivers' rating.

The company may have several accounts. Each signs in, waits and fails on its own.

Safety
  * Only the three paths in PATHS can be called. iTrack also has paths that send
    commands to a vehicle (even stop its engine): none of them is ever called.
  * The accounts come from ITRACK_ACCOUNT and ITRACK_PASSWORD (and the same names
    ending in _1 … _9) on the server only. They, the tokens and the addresses that
    carry them are never logged, stored or returned. That is why this file uses
    urllib and not httpx, which logs addresses.
  * A new sign-in cancels the previous one, so exactly one process may hold them: the
    row 'itrack_owner' of notify_keys says who, and is renewed every half minute.
    A computer takes part only with ITRACK_LOCAL=1, and gives way to the hosted server.
  * A failure here is kept here: it is remembered, shown in the settings in plain
    words, and tried again later and later.

Kept in the tables that already exist: tr_feeds (the connection, provider 'itrack'),
tr_devices (device number -> vehicle, unique in a company), tr_positions (the latest
place of a vehicle, one row each).
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import transport_core as tc
import transport_engine as eng
from database import supabase

log = logging.getLogger("transport_itrack")

# the same official API at three addresses; the first one that answers is used. Plain http only when no encrypted address does.
BASES = ("https://api.itrack.top", "https://www.itrack.top", "http://api.itrack.top")
LOGIN, TRACK, LIST = "/api/authorization", "/api/track", "/api/device/list"
PATHS = frozenset((LOGIN, TRACK, LIST))
POLL_S = 15
BATCH = 100
TIMEOUT_S = 12
LIST_EVERY_S = 1800
LIST_AGAIN_S = 6 * 3600            # the list is refused: work from the numbers typed by hand and ask again much later
LEASE, LEASE_S = "itrack_owner", 60
PROVIDER = "itrack"

FRESH_S = 180                      # a place older than this is never shown as moving, and has no speed
SIGNAL_S = 600                     # the device itself was heard within this: a parked vehicle, else offline
MOVING_KMH = 4

TOKEN_CODES = (10010, 10011, 10012)
ONE_DEVICE_CODES = (10013, 20046)  # one device of the request is not ours any more or has expired


class ITrackError(Exception):
    """`code` is iTrack's own number, or None when no answer came. `at_login`: the account itself was refused, not one question."""

    at_login = False

    def __init__(self, code: Optional[int], kind: str = "answer"):
        super().__init__(f"{kind} {code}")
        self.code, self.kind = code, kind


# ── asking iTrack ───────────────────────────────────────────────────────────
class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                # never follow: the address carries the token


_open = urllib.request.build_opener(_Stay()).open


def signature(password: str, at: int) -> str:
    return hashlib.md5((hashlib.md5(password.encode()).hexdigest() + str(at)).encode()).hexdigest()


def _ask(base: str, path: str, params: dict) -> dict:
    if path not in PATHS:
        raise ValueError("This iTrack path is not allowed.")
    url = f"{base}{path}?{urllib.parse.urlencode(params, safe=',')}"
    try:
        with _open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=TIMEOUT_S) as r:
            body = json.loads(r.read(8_000_000).decode("utf-8", "replace"))
        code = int(body.get("code"))
    except urllib.error.HTTPError as exc:
        raise ITrackError(exc.code, "http") from None
    except (OSError, ValueError, TypeError, AttributeError):
        raise ITrackError(None, "network") from None
    if code != 0:
        raise ITrackError(code)
    return body


class Account:
    """One sign-in at iTrack. `n` is its place in the list: the only thing about it that is ever shown."""

    def __init__(self, n: int, name: str, password: str):
        self.n, self._name, self._password = n, name, password
        self.base: Optional[str] = None
        self.token: Optional[str] = None
        self.token_until = 0.0
        self.login_at = -1e9
        self.listed: dict = {}     # device number -> {name, plate}
        self.list_ok: Optional[bool] = None
        self.list_code: Optional[int] = None
        self.list_next = -1e9
        self.refused: dict = {}    # device number -> (when, code)
        self.fails = 0
        self.problem: Optional[str] = "starting"
        self.code: Optional[int] = None
        self.ok_at: Optional[datetime] = None
        self.next_at = -1e9

    def __repr__(self) -> str:
        return f"<iTrack account {self.n}>"


class State:
    """What this process knows. Only the owner's is filled."""

    def __init__(self) -> None:
        self.accounts: list = []
        self.lease_until = 0.0
        self.org: Optional[str] = None
        self.feed: Optional[str] = None
        self.links: dict = {}      # device number -> vehicle id
        self.rows: dict = {}       # device number -> tr_devices id
        self.links_at = -1e9
        self.links_ver = 0         # goes up when a person changes a link
        self.dev: dict = {}        # device number -> the last thing iTrack said about it
        self.fails = 0
        self.problem: Optional[str] = "starting"     # what stops every account; each has its own besides
        self.saved_at = -1e9
        self.said = ""

    @property
    def listed(self) -> dict:
        return {k: d for a in reversed(self.accounts) for k, d in a.listed.items()}


def _yes(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


HOSTED = bool(os.getenv("RAILWAY_ENVIRONMENT_NAME") or os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_GIT_COMMIT_SHA"))
LOCAL = "local-"                   # how a computer signs the owner row, so that the hosted server may take it over
S = State()
ME = ("" if HOSTED else LOCAL) + uuid.uuid4().hex[:12]
_wake = threading.Event()
_started = False


def accounts() -> list:
    out, seen = [], set()
    for end in ("", *(f"_{i}" for i in range(1, 10))):
        name, password = (os.getenv("ITRACK_ACCOUNT" + end) or "").strip(), os.getenv("ITRACK_PASSWORD" + end) or ""
        if name and password and name.lower() not in seen:
            seen.add(name.lower())
            out.append(Account(len(out) + 1, name, password))
    return out


def _own() -> bool:
    """Am I the one process that may sign in? Compare-and-swap on one row, so two servers can never both say yes."""
    now = time.time()
    if S.lease_until - now > LEASE_S / 2:
        return True
    mine = f"{ME}|{int(now + LEASE_S)}"
    got = tc.rows(supabase.table("notify_keys").select("value").eq("name", LEASE).limit(1))
    if not got:
        try:
            supabase.table("notify_keys").insert({"name": LEASE, "value": mine}).execute()
        except Exception:
            return _lost()
    else:
        old = got[0]["value"]
        who, _, until = old.partition("|")
        if who != ME and until.isdigit() and int(until) > now and not (HOSTED and who.startswith(LOCAL)):
            return _lost()
        if not supabase.table("notify_keys").update({"value": mine}).eq("name", LEASE).eq("value", old).execute().data:
            return _lost()
    S.lease_until = now + LEASE_S
    return True


def _lost() -> bool:
    S.lease_until = 0.0
    for a in S.accounts:
        a.token = None
    return False


def _let_go() -> None:
    """A local server that is closed properly frees the sign-in at once; else it frees itself within a minute."""
    try:
        if S.lease_until > time.time():
            supabase.table("notify_keys").delete().eq("name", LEASE).like("value", f"{ME}|%").execute()
    except Exception:
        pass


def _login(a: Account) -> None:
    if time.monotonic() - a.login_at < 60:
        raise ITrackError(a.code, "shared")          # signed in a moment ago and already refused: somebody else uses the account
    at = int(time.time())
    q = {"time": at, "account": a._name, "signature": signature(a._password, at)}
    body = None
    for base in BASES:
        try:
            body = _ask(base, LOGIN, q)
        except ITrackError as exc:
            if base != BASES[-1] and exc.kind != "answer":
                continue
            exc.at_login = True
            raise
        a.base = base
        break
    rec = body.get("record") or {}
    if not rec.get("access_token"):
        raise ITrackError(None, "network")
    a.token, a.login_at = str(rec["access_token"]), time.monotonic()
    a.token_until = time.monotonic() + min(5400.0, 0.75 * float(rec.get("expires_in") or 7200))


def _call(a: Account, path: str, **params) -> Any:
    for last in (False, True):
        if not _own():
            raise ITrackError(None, "not_owner")
        if not a.token or time.monotonic() >= a.token_until:
            _login(a)
        try:
            return _ask(a.base or BASES[-1], path, {"access_token": a.token, **params}).get("record")
        except ITrackError as exc:
            if exc.code not in TOKEN_CODES or exc.kind != "answer":
                raise
            a.token, a.code = None, exc.code
            S.lease_until = 0.0                       # perhaps another server took over: ask the row before signing in again
            if last:
                raise


# ── whose vehicles ──────────────────────────────────────────────────────────
def company() -> Optional[str]:
    """The one company this account belongs to: ITRACK_ORG_ID, else the only real (not demo) transport company."""
    import module_orgs
    ids = module_orgs.transport_ids()
    want = (os.getenv("ITRACK_ORG_ID") or "").strip()
    if want:
        return want if want in ids else None
    if not ids:
        return None
    real = [r["id"] for r in tc.rows(supabase.table("organizations").select("id, is_demo").in_("id", ids)) if not r.get("is_demo")]
    return real[0] if len(real) == 1 else None


def _connection(org_id: str) -> Optional[str]:
    """The company's row in tr_feeds. Its key_hash is not a hash, so no key can ever open the ingest door with it."""
    key = f"{PROVIDER}:{org_id}"
    q = supabase.table("tr_feeds").select("id, active").eq("key_hash", key).limit(1)
    got = tc.rows(q)
    if not got:
        try:
            supabase.table("tr_feeds").insert({"org_id": org_id, "provider": PROVIDER, "name": "iTrack", "key_hash": key, "key_prefix": PROVIDER}).execute()
        except Exception as exc:
            if "duplicate key" not in str(exc):
                raise
        got = tc.rows(q)
    return got[0]["id"] if got and got[0]["active"] else None


def _linked(org_id: str) -> dict:
    """{device number: vehicle id} of a company, as saved."""
    feed = tc.rows(supabase.table("tr_feeds").select("id").eq("key_hash", f"{PROVIDER}:{org_id}").limit(1))
    if not feed:
        return {}
    return {r["device_ref"]: r for r in tc.all_rows(lambda: supabase.table("tr_devices").select("id, device_ref, vehicle_id, last_seen_at").eq("org_id", org_id)
                                                    .eq("feed_id", feed[0]["id"]).order("id")) if r.get("vehicle_id")}


# ── one round ───────────────────────────────────────────────────────────────
def _time(v: Any) -> Optional[datetime]:
    try:
        n = int(v)
        return datetime.fromtimestamp(n, tz=timezone.utc) if n > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f and abs(f) < 1e9 else None
    except (TypeError, ValueError):
        return None


def _read_list(a: Account) -> None:
    try:
        got = _call(a, LIST)
    except ITrackError as exc:
        if exc.at_login or exc.kind in ("not_owner", "shared") or exc.kind == "answer" and exc.code in TOKEN_CODES:
            raise
        # the list is only a help for linking: without it the positions still come
        soon = exc.kind != "answer" or exc.code == 10009
        a.list_ok, a.list_code, a.list_next = False, exc.code, time.monotonic() + (600 if soon else LIST_AGAIN_S)
        return
    out = {}
    for r in got if isinstance(got, list) else []:
        ref = str((r or {}).get("imei") or "").strip()
        if ref:
            out[ref] = {"name": tc.clean(r.get("devicename"))[:80] or None, "plate": tc.clean(r.get("platenumber"))[:40] or None}
    a.listed, a.list_ok, a.list_code, a.list_next = out, True, None, time.monotonic() + LIST_EVERY_S


def _track(a: Account, refs: list) -> list:
    """The newest record of each device. One bad number refuses the whole request, so it is found by halves and left out."""
    try:
        got = _call(a, TRACK, imeis=",".join(refs))
        return got if isinstance(got, list) else []
    except ITrackError as exc:
        if exc.kind != "answer" or exc.code not in ONE_DEVICE_CODES:
            raise
        if len(refs) == 1:
            a.refused[refs[0]] = (time.monotonic(), exc.code)
            return []
    time.sleep(1)
    half = len(refs) // 2
    return _track(a, refs[:half]) + _track(a, refs[half:])


def _owners(ref: str) -> list:
    """The accounts that may know a device: those that list it, else all of them."""
    return [a for a in S.accounts if ref in a.listed] or S.accounts


def refused(ref: str) -> bool:
    of = [a for a in _owners(ref) if a.ok_at]
    return bool(of) and all(ref in a.refused for a in of)


def _take(rec: dict, now: datetime) -> None:
    ref = str((rec or {}).get("imei") or "").strip()
    if not ref:
        return
    at, lat, lng, kmh = _time(rec.get("gpstime")), _num(rec.get("latitude")), _num(rec.get("longitude")), _num(rec.get("speed"))
    good = at is not None and at <= now + timedelta(minutes=5) and lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180 and (abs(lat) > 0.01 or abs(lng) > 0.01)
    heard = _time(rec.get("hearttime"))
    if heard and heard > now + timedelta(minutes=5):
        heard = None
    old = S.dev.get(ref) or {}
    S.dev[ref] = {"at": at if good else None, "heard": max((x for x in (heard, at if good else None) if x), default=None), "acc": rec.get("accstatus"), "status": rec.get("datastatus")}
    vid = S.links.get(ref)
    if not vid or not good or (old.get("at") and at <= old["at"] and old.get("put") == vid):
        S.dev[ref]["put"] = old.get("put")
        return                                        # not linked, no place, or the same place as last time: nothing to write
    # iTrack's speed is already km/h; tr_positions and the engine keep m/s, and the screen turns it back once
    eng.place_gps(S.org, vid, {"at": at, "lat": lat, "lng": lng, "speed": max(0.0, kmh) / 3.6 if kmh is not None and kmh < 250 else None, "heading": _num(rec.get("course"))})
    S.dev[ref]["put"] = vid


def _load() -> Optional[str]:
    """The company, its connection and its links, read again once a minute. Returns what stands in the way, if anything."""
    if time.monotonic() - S.links_at < 60:
        return None
    ver = S.links_ver
    S.org = company()
    if not S.org:
        return "no_company"
    S.feed = _connection(S.org)
    if not S.feed:
        return "off"
    got = _linked(S.org)
    if ver == S.links_ver:                            # else somebody changed a link while we were reading: read again next time
        S.links, S.rows = {k: r["vehicle_id"] for k, r in got.items()}, {k: r["id"] for k, r in got.items()}
        S.links_at = time.monotonic()
    return None


def _save_seen(now: datetime) -> None:
    if time.monotonic() - S.saved_at < 60:
        return
    S.saved_at = time.monotonic()
    supabase.table("tr_feeds").update({"last_used_at": now.isoformat()}).eq("id", S.feed).execute()
    rows = [{"id": i, "org_id": S.org, "device_ref": ref, "last_seen_at": S.dev[ref]["heard"].isoformat()} for ref, i in S.rows.items() if (S.dev.get(ref) or {}).get("heard")]
    for part in tc.chunks(rows, 200):
        supabase.table("tr_devices").upsert(part).execute()


def _poll(a: Account) -> float:
    """Ask one account once. Returns the seconds to wait before the next time."""
    if time.monotonic() >= a.list_next:
        _read_list(a)
    again = time.monotonic() - 6 * 3600
    a.refused = {k: v for k, v in a.refused.items() if v[0] > again}
    want = [x for x in dict.fromkeys([*S.links, *a.listed]) if x not in a.refused and a in _owners(x)]
    now = tc.now_utc()
    if not want and (not a.token or time.monotonic() >= a.token_until):
        _login(a)                                     # nothing to ask about yet, but the settings must say if the account works
    for part in tc.chunks(want, BATCH):
        for rec in _track(a, part):
            _take(rec, now)
    a.ok_at, a.problem, a.code, a.fails = now, None, None, 0
    return POLL_S


def _failed(a: Account, exc: ITrackError) -> float:
    a.fails += 1
    grow = 2 ** min(a.fails - 1, 6)
    a.code = exc.code
    if exc.kind == "not_owner":
        a.problem, wait = "waiting", LEASE_S / 2
    elif exc.kind == "shared" or exc.kind == "answer" and exc.code in TOKEN_CODES:
        a.problem, wait = "shared", 120
    elif exc.kind in ("network", "http"):
        a.problem, wait = "network", min(300, POLL_S * grow)
    elif exc.code == 10009:
        a.problem, wait = "busy", min(600, 30 * grow)
    elif exc.code == 20001:
        a.problem, wait = "password", 900             # asking again with a wrong password could lock the account
    elif exc.code == 10007:                           # at sign-in: the password is right, but the provider has not opened "Open API" for this account
        a.problem, wait = "permission", 900
    else:
        a.problem, wait = "other", min(600, 60 * grow)
    return wait


def _round() -> float:
    """One turn over all the accounts. Returns the seconds to wait before the next one."""
    S.problem = _load() or (None if _own() else "waiting")
    if S.problem:
        _say(S.problem)
        return 60 if S.problem != "waiting" else LEASE_S / 2
    eng.load_org(S.org)
    for a in S.accounts:
        if time.monotonic() < a.next_at:
            continue
        try:
            wait = _poll(a)
        except ITrackError as exc:
            wait = _failed(a, exc)
        a.next_at = time.monotonic() + wait
    now, S.fails = tc.now_utc(), 0
    eng.flush_gps()
    _save_seen(now)
    fresh = sum(1 for r in S.links if (S.dev.get(r) or {}).get("at") and (now - S.dev[r]["at"]).total_seconds() < FRESH_S)
    _say("; ".join(f"account {a.n}: " + (f"{a.problem} (code {a.code}{', refused at sign-in' if not a.ok_at and not a.base and a.problem != 'waiting' else ''})" if a.problem else f"signed in at {a.base}, list {'ok' if a.list_ok else f'refused ({a.list_code})'}, "
                   f"{len(a.listed)} devices, {len(a.refused)} refused") for a in S.accounts) + f"; {len(S.links)} linked", f", {fresh} fresh")
    return max(1.0, min([POLL_S] + [a.next_at - time.monotonic() for a in S.accounts]))


def _say(what: str, more: str = "") -> None:
    """One line in the log when something changed, not one every 15 seconds."""
    if what != S.said:
        S.said = what
        log.warning("itrack: %s%s", what, more)


def _loop() -> None:
    while True:
        try:
            wait = _round()
        except Exception as exc:                      # ours, not iTrack's (the database, a bug): never the rest of the server's problem
            S.fails += 1
            S.problem, wait = "internal", min(300, 30 * S.fails)
            log.warning("itrack round: %s", type(exc).__name__)
        if _wake.wait(wait):                          # somebody changed a link: show it now, but do not hurry an account that is waiting
            _wake.clear()
            time.sleep(2)
            for a in S.accounts:
                if a.problem is None:
                    a.next_at = -1e9


def start_worker() -> None:
    """On the hosted server, or on a computer that asks for it with ITRACK_LOCAL=1 (one at a time: see _own)."""
    global _started
    if _started or not (HOSTED or _yes("ITRACK_LOCAL")) or not tc.enabled() or os.getenv("ITRACK", "1").strip().lower() in ("0", "false", "off", "no"):
        return
    S.accounts = accounts()
    if not S.accounts:
        S.problem = "missing"
        log.warning("itrack: ITRACK_ACCOUNT / ITRACK_PASSWORD are not set")
        return
    _started = True
    if not HOSTED:
        atexit.register(_let_go)
    threading.Thread(target=_loop, name="transport-itrack", daemon=True).start()


# ── what the map shows ──────────────────────────────────────────────────────
def state_of(at: Optional[datetime], kmh: Optional[float], now: datetime, dev: Optional[dict] = None) -> str:
    """moving | stopped | offline. Decided when asked, from the clock, so an old place can never stay "moving"."""
    if at is None:
        return "offline"
    if (now - at).total_seconds() <= FRESH_S:
        return "moving" if (kmh or 0) >= MOVING_KMH else "stopped"
    # a parked vehicle's device often stops measuring its place but still reports: the place stands while the engine is off
    d = dev or {}
    heard = d.get("heard")
    if d.get("status") not in (1, 3, 4, 5) and d.get("acc") != 1 and heard and (now - heard).total_seconds() <= SIGNAL_S:
        return "stopped"
    return "offline"


def on_map(vehicle_id: Optional[str], now: datetime) -> Optional[dict]:
    p = eng._pos.get(vehicle_id) if vehicle_id else None
    if not p or p["source"] != PROVIDER:
        return None
    ref = next((k for k, v in S.links.items() if v == vehicle_id), None)
    kmh = round((p["speed"] or 0) * 3.6)
    st = state_of(p["at"], kmh, now, S.dev.get(ref) if ref else None)
    age = (now - p["at"]).total_seconds()
    return {"state": st, "lat": round(p["lat"], 5), "lng": round(p["lng"], 5), "at": p["at"].isoformat(), "ago_s": max(0, round(age)),
            "kmh": kmh if age <= FRESH_S and p["speed"] is not None else None, "heading": p["heading"] if st == "moving" else None, "fresh": age <= FRESH_S}


def linked(org_id: str) -> set:
    return set(S.links.values()) if S.org == org_id else set()


# ── linking a device to a vehicle ───────────────────────────────────────────
_LATIN = str.maketrans({"a": "ا", "b": "ب", "g": "ج", "d": "د", "r": "ر", "s": "س", "c": "ص", "t": "ط", "e": "ع", "f": "ف", "k": "ق", "l": "ل", "m": "م", "n": "ن", "h": "ه", "w": "و", "y": "ي"})


def plate_key(v: Any) -> Optional[tuple]:
    """(digits, letters) of a plate: Arabic or English digits and letters, any spaces, letters written from either side."""
    t = tc.norm(v).translate(_LATIN)
    digits, letters = "".join(re.findall(r"[0-9]", t)), "".join(re.findall(r"[^\W\d_]", t))
    return (digits, min(letters, letters[::-1])) if digits and letters else None


def suggestions(refs: tc.Refs, listed: dict, links: dict) -> dict:
    """{vehicle id: {device, why}}: only where one free device and one free vehicle fit each other and nobody else. A person confirms."""
    free = {v["id"]: v for v in refs.vehicles.values() if v["id"] not in set(links.values()) and v.get("status") != "removed"}
    by: dict = {}
    for ref, d in listed.items():
        if ref in links:
            continue
        texts = [x for x in (d.get("plate"), d.get("name")) if x]
        plates = {plate_key(x) for x in texts} - {None}
        numbers = {n for x in texts for n in re.findall(r"\d+", tc.norm(x)) if len(n) < 8}
        for vid, v in free.items():
            if v.get("plate") and plate_key(v["plate"]) in plates:
                by.setdefault("plate", []).append((ref, vid))
            elif not v.get("plate") and tc.norm(v["no"]) in numbers:
                by.setdefault("number", []).append((ref, vid))
    out: dict = {}
    for why in ("plate", "number"):
        pairs = by.get(why, [])
        for ref, vid in pairs:
            if sum(1 for r, _ in pairs if r == ref) == 1 and sum(1 for _, x in pairs if x == vid) == 1 and vid not in out and ref not in {o["device"] for o in out.values()}:
                out[vid] = {"device": ref, "why": why}
    return out


def state(org_id: str) -> dict:
    """Everything the settings screen shows. No account name, no token."""
    if (S.org or company()) != org_id:
        return {"on": False}
    now, refs = tc.now_utc(), tc.refs(org_id)
    links = {k: r["vehicle_id"] for k, r in _linked(org_id).items() if r["vehicle_id"] in refs.vehicles}
    eng.load_org(org_id)
    of = {v: k for k, v in links.items()}
    listed = S.listed
    wants = suggestions(refs, listed, links)
    cars = []
    for v in sorted(refs.vehicles.values(), key=lambda v: (len(str(v["no"])), str(v["no"]))):
        ref = of.get(v["id"])
        if v.get("status") == "removed" and not ref:
            continue
        cars.append({"id": v["id"], "device": ref, "seen": on_map(v["id"], now) if ref else None, "refused": bool(ref and refused(ref)), "suggest": wants.get(v["id"])})
    down = [a for a in S.accounts if a.problem]
    all_down = down[0] if down and len(down) == len(S.accounts) else None
    seen = max((a.ok_at for a in S.accounts if a.ok_at), default=None)
    return {"on": True, "problem": S.problem or (all_down.problem if all_down else None), "code": None if S.problem or not all_down else all_down.code, "ok_at": seen.isoformat() if seen else None,
            "accounts": [{"n": a.n, "problem": a.problem, "code": a.code, "devices": len(a.listed)} for a in S.accounts], "list": any(a.list_ok for a in S.accounts), "vehicles": cars,
            "devices": [{"device": k, "name": d["name"], "plate": d["plate"], "vehicle_id": links.get(k)} for k, d in sorted(listed.items(), key=lambda x: (x[1]["plate"] or x[1]["name"] or x[0]))]}


def link(org_id: str, vehicle_id: str, device: str) -> None:
    import transport_devices as dev
    if (S.org or company()) != org_id:
        raise tc.bad("لا يوجد حساب تتبع مرتبط بهذه الشركة.", "No tracking account belongs to this company.", 404)
    refs = tc.refs(org_id)
    if vehicle_id not in refs.vehicles:
        raise tc.bad("هذه السيارة غير موجودة.", "This vehicle was not found.", 404)
    ref = re.sub(r"[\s\-]", "", tc.en_digits(tc.clean(device)))
    listed = S.listed
    if ref not in listed and not re.fullmatch(r"\d{15}", ref):
        raise tc.bad("رقم الجهاز مكوّن من ١٥ رقمًا. تجده على الجهاز أو في حساب التتبع.", "A device number has 15 digits. It is written on the device and in the tracking account.")
    had = tc.rows(supabase.table("tr_devices").select("vehicle_id").eq("org_id", org_id).eq("device_ref", ref).limit(1))
    on = refs.vehicles.get(had[0]["vehicle_id"]) if had and had[0].get("vehicle_id") else None
    if on and on["id"] != vehicle_id:
        raise tc.bad(f"هذا الجهاز مربوط بالسيارة {on['no']}. ألغِ ربطه هناك أولًا.", f"This device is linked to vehicle {on['no']}. Remove it there first.", 409)
    feed = _connection(org_id)
    supabase.table("tr_devices").update({"vehicle_id": None}).eq("org_id", org_id).eq("vehicle_id", vehicle_id).neq("device_ref", ref).execute()
    d = listed.get(ref) or {}
    supabase.table("tr_devices").upsert({"org_id": org_id, "device_ref": ref, "vehicle_id": vehicle_id, "feed_id": feed, "label": d.get("plate") or d.get("name")}, on_conflict="org_id,device_ref").execute()
    for a in S.accounts:
        a.refused.pop(ref, None)
    _changed(dev, org_id, vehicle_id)


def unlink(org_id: str, vehicle_id: str) -> None:
    import transport_devices as dev
    refs = [k for k, r in _linked(org_id).items() if r["vehicle_id"] == vehicle_id]
    if refs:
        supabase.table("tr_devices").update({"vehicle_id": None}).eq("org_id", org_id).in_("device_ref", refs).execute()
    _changed(dev, org_id, vehicle_id)


def _changed(dev, org_id: str, vehicle_id: str) -> None:
    """A place that came from another device must not stay on the vehicle."""
    dev._devs.pop(org_id, None)
    S.links_ver += 1
    S.links_at = -1e9
    S.links = {k: v for k, v in S.links.items() if v != vehicle_id}
    for d in list(S.dev.values()):
        if d.get("put") == vehicle_id:
            d["put"] = None                           # linked again later: its place is put back even if it has not moved
    eng.forget_gps(vehicle_id)
    _wake.set()
