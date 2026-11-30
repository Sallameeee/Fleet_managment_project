"""Mapbox Directions (driving-traffic) for the ETA — cached and rate-limited.

Only travel times are asked for (overview=false: no geometry), at most 3
coordinates per request (the driving-traffic limit):
  * the CURRENT leg: bus position -> next stop (-> the stop after), refreshed at
    most every CUR_REFRESH_S per bus;
  * stop-to-stop legs ahead, two per request, refreshed every LEG_REFRESH_S.
Free-tier guard (Mapbox: 100 000 Directions requests / month free):
  * per bus at most MAX_PER_TRIP_HOUR requests an hour;
  * a monthly counter in the database (eta_mapbox_usage, atomic RPC) with a hard
    cap MAPBOX_MONTHLY_CAP (default 50 000, half the free tier); at the cap the
    ETA simply runs on live + history.
No token, tests, or any error -> None (the ETA works without Mapbox).
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Optional

log = logging.getLogger("mapbox_eta")

CUR_REFRESH_S = 180.0
LEG_REFRESH_S = 1200.0
MAX_PER_TRIP_HOUR = 30
TIMEOUT_S = 6.0
URL = "https://api.mapbox.com/directions/v5/mapbox/driving-traffic/"

_month_count: dict = {}


def token() -> Optional[str]:
    return os.getenv("MAPBOX_TOKEN") or os.getenv("MAPBOX_ACCESS_TOKEN") or None


def enabled() -> bool:
    return bool(token()) and os.getenv("ETA_MAPBOX", "1") != "0"


def monthly_cap() -> int:
    try:
        return int(os.getenv("MAPBOX_MONTHLY_CAP", "50000"))
    except ValueError:
        return 50000


def _count_call() -> bool:
    """Reserve one request in this month's budget. False = cap reached."""
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    try:
        from database import supabase
        res = supabase.rpc("eta_mapbox_count", {"p_month": month, "p_add": 1}).execute()
        calls = res.data if isinstance(res.data, int) else (res.data[0] if isinstance(res.data, list) and res.data else 0)
        _month_count[month] = int(calls or 0)
    except Exception:
        _month_count[month] = _month_count.get(month, 0) + 1  # counter table missing: local count
    return _month_count[month] <= monthly_cap()


def directions(points: list) -> Optional[list]:
    """Leg durations (s) for 2-3 points [(lat, lng), ...] with live traffic, or None."""
    if not enabled() or not 2 <= len(points) <= 3:
        return None
    if not _count_call():
        return None
    coords = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in points)
    q = urllib.parse.urlencode({"access_token": token(), "overview": "false", "alternatives": "false", "steps": "false"})
    try:
        with urllib.request.urlopen(URL + coords + "?" + q, timeout=TIMEOUT_S) as r:
            data = json.loads(r.read().decode("utf-8"))
        routes = data.get("routes") or []
        if data.get("code") != "Ok" or not routes:
            return None
        return [float(leg.get("duration") or 0.0) for leg in routes[0].get("legs") or []]
    except Exception as exc:
        log.info("mapbox directions failed: %s", str(exc)[:120])
        return None


def refresh(cache: dict, pos: Optional[tuple], stops: list, k: int, rem_m: Optional[float], at_stop: bool,
            now: Optional[float] = None) -> dict:
    """Bring a trip's Mapbox cache up to date (mutates and returns it):
    cache = {"cur": {"k", "s", "rem_m", "at"}, "legs": {"a>b": s}, "legs_at": {"a>b": t}, "calls": [t, ...]}.
    `stops` = [{id, lat, lng}], k = next stop index. Times are epoch seconds."""
    now = now or time.time()
    calls = [t for t in cache.get("calls") or [] if now - t < 3600]
    cache["calls"] = calls
    budget = MAX_PER_TRIP_HOUR - len(calls)
    if budget <= 0 or not enabled():
        return cache
    n = len(stops)
    cur = cache.get("cur") or {}
    if pos is not None and k < n and not at_stop and rem_m and \
            (cur.get("k") != k or now - float(cur.get("at") or 0) >= CUR_REFRESH_S):
        pts = [pos, (stops[k]["lat"], stops[k]["lng"])]
        if k + 1 < n:
            pts.append((stops[k + 1]["lat"], stops[k + 1]["lng"]))
        legs = directions(pts)
        calls.append(now)
        budget -= 1
        if legs:
            cache["cur"] = {"k": k, "s": legs[0], "rem_m": rem_m, "at": now}
            if len(legs) > 1:
                key = f"{stops[k]['id']}>{stops[k + 1]['id']}"
                cache.setdefault("legs", {})[key] = legs[1]
                cache.setdefault("legs_at", {})[key] = now
    la = cache.setdefault("legs_at", {})
    j = k
    while budget > 0 and j + 1 < n:
        key = f"{stops[j]['id']}>{stops[j + 1]['id']}"
        if now - float(la.get(key) or 0) >= LEG_REFRESH_S:
            pts = [(stops[j]["lat"], stops[j]["lng"]), (stops[j + 1]["lat"], stops[j + 1]["lng"])]
            if j + 2 < n:
                pts.append((stops[j + 2]["lat"], stops[j + 2]["lng"]))
            legs = directions(pts)
            calls.append(now)
            budget -= 1
            if not legs:
                break
            for m, d in enumerate(legs):
                kk = f"{stops[j + m]['id']}>{stops[j + m + 1]['id']}"
                cache.setdefault("legs", {})[kk] = d
                la[kk] = now
            j += 2
            break  # one stop-to-stop request per refresh: spread the calls over time
        j += 1
    return cache


def for_predict(cache: dict, k: int) -> Optional[dict]:
    """The eta_predict view of the cache."""
    if not cache:
        return None
    cur = cache.get("cur") or {}
    return {"cur": {"s": cur["s"], "rem_m": cur["rem_m"]} if cur.get("k") == k and cur.get("s") is not None else None,
            "legs": cache.get("legs") or {}}
