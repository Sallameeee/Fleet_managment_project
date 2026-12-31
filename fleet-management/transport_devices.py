"""TRANSPORT MODULE — GPS devices on the buses, from any provider.

One door: POST /transport/ingest with the company's own key. Whatever a
provider sends is turned into plain fixes by an ADAPTER (below), the device is
looked up in the company's own list, and the fixes go to the same engine as the
driver's phone (transport_engine.feed), which makes sure they are never counted
twice. Adding a provider = one small class here; nothing else changes.

A device nobody has linked to a bus is remembered and shown in the settings, so
the office only has to choose its bus. No provider is called from here, and none
is shown as connected until its positions really arrive.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import transport_core as tc
import transport_engine as eng
from database import supabase

log = logging.getLogger("transport_devices")
MAX_BATCH = 1000
PER_MINUTE = 240


def _when(v: Any) -> Optional[datetime]:
    if v is None or v == "":
        return None
    try:
        if isinstance(v, (int, float)) or str(v).strip().lstrip("-").replace(".", "", 1).isdigit():
            f = float(v)
            return datetime.fromtimestamp(f / 1000 if f > 1e11 else f, tz=timezone.utc)
        t = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f and abs(f) < 1e12 else None
    except (TypeError, ValueError):
        return None


class Adapter:
    """Turns one provider's message into [{ref, at, lat, lng, speed (m/s), heading, label?}]."""
    key = "generic"
    name = "Generic JSON"

    def fixes(self, body: Any) -> list:
        items = body if isinstance(body, list) else body.get("positions") if isinstance(body, dict) and "positions" in body else [body]
        out = []
        for p in items if isinstance(items, list) else []:
            if not isinstance(p, dict):
                continue
            kmh = _num(p.get("speed_kmh"))
            mps = _num(p.get("speed_mps")) if kmh is None else kmh / 3.6
            out.append({"ref": str(p.get("device") or p.get("imei") or "").strip()[:80], "at": _when(p.get("at") or p.get("time") or p.get("timestamp")), "lat": _num(p.get("lat")), "lng": _num(p.get("lng") if p.get("lng") is not None else p.get("lon")),
                        "speed": mps, "heading": _num(p.get("heading")), "label": str(p.get("label") or "")[:80] or None})
        return out


class Traccar(Adapter):
    """Traccar's position forwarding (JSON): {"position": {...}, "device": {"uniqueId", "name"}}; speeds in knots."""
    key = "traccar"
    name = "Traccar"

    def fixes(self, body: Any) -> list:
        out = []
        for m in body if isinstance(body, list) else [body]:
            p, d = (m or {}).get("position") or {}, (m or {}).get("device") or {}
            v = _num(p.get("speed"))
            if p.get("valid") is False:
                continue
            out.append({"ref": str(d.get("uniqueId") or "").strip()[:80], "at": _when(p.get("fixTime") or p.get("deviceTime")), "lat": _num(p.get("latitude")), "lng": _num(p.get("longitude")),
                        "speed": v * 0.514444 if v is not None else None, "heading": _num(p.get("course")), "label": str(d.get("name") or "")[:80] or None})
        return out


ADAPTERS = {a.key: a for a in (Adapter(), Traccar())}


# ── keys ────────────────────────────────────────────────────────────────────
_feeds: dict = {}
_devs: dict = {}
_rate: dict = {}


def _hash(k: str) -> str:
    return hashlib.sha256(k.encode()).hexdigest()


def new_feed(org_id: str, name: str, provider: str, by: Optional[str]) -> dict:
    tc.need(provider in ADAPTERS, 400, "Unknown provider format.")
    key = "rmt_" + secrets.token_urlsafe(32)
    r = supabase.table("tr_feeds").insert({"org_id": org_id, "name": tc.clean(name)[:80] or ADAPTERS[provider].name, "provider": provider, "key_hash": _hash(key), "key_prefix": key[:10], "created_by": by}).execute().data[0]
    return {"id": r["id"], "key": key, "name": r["name"]}


def revoke(org_id: str, fid: str) -> None:
    got = supabase.table("tr_feeds").update({"active": False, "revoked_at": tc.now_utc().isoformat()}).eq("org_id", org_id).eq("id", fid).execute().data
    tc.need(got, 404, "Not found.")
    _feeds.clear()


def _feed(key: Optional[str]) -> Optional[dict]:
    if not key or not key.startswith("rmt_") or len(key) > 100:
        return None
    h = _hash(key)
    hit = _feeds.get(h)
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    r = tc.rows(supabase.table("tr_feeds").select("id, org_id, provider, active, name").eq("key_hash", h).eq("active", True).limit(1))
    f = r[0] if r else None
    if len(_feeds) > 2000:
        _feeds.clear()
    _feeds[h] = (time.monotonic(), f)
    return f


def _devices(org_id: str) -> dict:
    hit = _devs.get(org_id)
    if hit and time.monotonic() - hit[0] < 60:
        return hit[1]
    d = {x["device_ref"]: x for x in tc.all_rows(lambda: supabase.table("tr_devices").select("*").eq("org_id", org_id).order("id"))}
    _devs[org_id] = (time.monotonic(), d)
    return d


def ingest(key: Optional[str], body: Any) -> dict:
    f = _feed(key)
    if f is None:
        raise tc.HTTPException(401, "Unknown or revoked key.")
    import module_orgs
    if not tc.enabled() or not module_orgs.is_transport(f["org_id"]):
        raise tc.HTTPException(403, "Not available.")
    m = int(time.time() // 60)
    n = _rate.get(f["id"])
    n = [m, 1] if not n or n[0] != m else [m, n[1] + 1]
    _rate[f["id"]] = n
    if n[1] > PER_MINUTE:
        raise tc.HTTPException(429, "Too many requests. Send positions in batches.")
    fixes = ADAPTERS.get(f["provider"], ADAPTERS["generic"]).fixes(body)
    if len(fixes) > MAX_BATCH:
        raise tc.HTTPException(413, f"At most {MAX_BATCH} positions in one request.")
    now = tc.now_utc()
    devs = _devices(f["org_id"])
    refs = tc.refs(f["org_id"])
    per: dict = {}
    bad, new, waiting = 0, {}, 0
    for x in fixes:
        if not x["ref"] or x["at"] is None or x["lat"] is None or x["lng"] is None or not (-90 <= x["lat"] <= 90 and -180 <= x["lng"] <= 180) or (abs(x["lat"]) < 0.01 and abs(x["lng"]) < 0.01) \
                or x["at"] > now + timedelta(minutes=5) or x["at"] < now - timedelta(days=2) or (x["speed"] is not None and not 0 <= x["speed"] < 60):
            bad += 1
            continue
        d = devs.get(x["ref"])
        if d is None:
            new[x["ref"]] = x
            waiting += 1
        elif not d.get("vehicle_id") or d["vehicle_id"] not in refs.vehicles:
            waiting += 1
            d["_seen"] = x["at"]
        else:
            d["_seen"] = x["at"]
            per.setdefault(d["vehicle_id"], []).append({k: x[k] for k in ("at", "lat", "lng", "speed", "heading")})
    if new and len(devs) < 3000:
        supabase.table("tr_devices").upsert([{"org_id": f["org_id"], "feed_id": f["id"], "device_ref": k, "label": x["label"], "last_seen_at": x["at"].isoformat()} for k, x in list(new.items())[:300]],
                                            on_conflict="org_id,device_ref").execute()
        _devs.pop(f["org_id"], None)
    ok = 0
    for vid, pts in per.items():
        eng.feed(f["org_id"], vid, pts, "device")
        ok += len(pts)
    _touch(f, devs, now)
    return {"accepted": ok, "rejected": bad, "waiting_for_a_bus": waiting}


_touched: dict = {}


def _touch(f: dict, devs: dict, now: datetime) -> None:
    if time.monotonic() - _touched.get(f["id"], -1e9) < 60:
        return
    _touched[f["id"]] = time.monotonic()
    supabase.table("tr_feeds").update({"last_used_at": now.isoformat()}).eq("id", f["id"]).execute()
    seen = [{"id": d["id"], "org_id": f["org_id"], "device_ref": d["device_ref"], "last_seen_at": d.pop("_seen").isoformat()} for d in devs.values() if d.get("_seen")]
    for part in tc.chunks(seen, 200):
        supabase.table("tr_devices").upsert(part).execute()


def state(org_id: str) -> dict:
    now = tc.now_utc()
    feeds = tc.rows(supabase.table("tr_feeds").select("id, name, provider, key_prefix, active, simulated, last_used_at, created_at, revoked_at").eq("org_id", org_id).neq("provider", "itrack").order("created_at"))
    ours = {f["id"] for f in feeds}                          # the iTrack account has a screen of its own (transport_itrack.py)
    devs = [{k: v for k, v in x.items() if k != "feed_id"} for x in tc.all_rows(lambda: supabase.table("tr_devices").select("id, device_ref, label, vehicle_id, last_seen_at, first_seen_at, feed_id").eq("org_id", org_id).order("device_ref"))
            if not x["feed_id"] or x["feed_id"] in ours]
    for f in feeds:
        f["receiving"] = bool(f["active"] and f["last_used_at"] and (now - eng._dt(f["last_used_at"])).total_seconds() < 900)
    import transport_sim
    sim = transport_sim.is_demo(org_id)
    return {"feeds": feeds, "devices": devs, "adapters": [{"key": a.key, "name": a.name} for a in ADAPTERS.values()], "simulated": sim,
            "from_devices": sum(1 for p in eng._pos.values() if p["org"] == org_id and p["source"] == "device" and (now - p["at"]).total_seconds() < 600) if not sim else 0,
            "from_phones": sum(1 for p in eng._pos.values() if p["org"] == org_id and p["source"] == "phone" and (now - p["at"]).total_seconds() < 600)}


def link(org_id: str, device_ref: str, vehicle_id: Optional[str], label: Optional[str] = None) -> dict:
    ref = tc.clean(device_ref)[:80]
    tc.need(ref, 400, "The device id is missing.")
    if vehicle_id:
        tc.need(vehicle_id in tc.refs(org_id).vehicles, 400, "Unknown bus.")
        supabase.table("tr_devices").update({"vehicle_id": None}).eq("org_id", org_id).eq("vehicle_id", vehicle_id).neq("device_ref", ref).execute()
    row = {"org_id": org_id, "device_ref": ref, "vehicle_id": vehicle_id}
    if label:
        row["label"] = tc.clean(label)[:80]
    r = supabase.table("tr_devices").upsert(row, on_conflict="org_id,device_ref").execute().data[0]
    _devs.pop(org_id, None)
    return r


def link_many(org_id: str, text: str) -> dict:
    """'device id <tab or comma or space> bus number' per line, pasted from the provider's own list."""
    refs = tc.refs(org_id)
    by_no = {str(v["no"]): v["id"] for v in refs.vehicles.values()}
    by_plate = {tc.norm_plate(v["plate"]): v["id"] for v in refs.vehicles.values() if v.get("plate")}
    ok, bad = 0, []
    for i, ln in enumerate((text or "").splitlines()[:1000]):
        s = tc.en_digits(tc.clean(ln))
        if not s:
            continue
        parts = [p for p in s.replace(",", "\t").replace(";", "\t").split("\t") if p.strip()]
        if len(parts) < 2:
            parts = s.split(None, 1)
        vid = by_no.get(parts[1].strip()) or by_plate.get(tc.norm_plate(parts[1])) if len(parts) > 1 else None
        if not vid:
            bad.append({"line": i + 1, "text": s[:80]})
            continue
        link(org_id, parts[0].strip(), vid)
        ok += 1
    return {"linked": ok, "not_understood": bad[:50]}


def unlink(org_id: str, did: str) -> None:
    supabase.table("tr_devices").delete().eq("org_id", org_id).eq("id", did).execute()
    _devs.pop(org_id, None)
