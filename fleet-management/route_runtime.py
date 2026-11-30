"""Route lines for the stop rule and the ETA: load, simplify, prepare, cache.

The stop progression (stop_progress.py, route mode) and the ETA both need the
route line prepared by route_match.prepare(). This module loads routes.geometry,
simplifies it deterministically (Douglas-Peucker, 3 m, so a 2 000-point road-
snapped line becomes a few hundred points) and prepares it with the trip's stops.
The SAME simplified coordinates are sent to the driver app (GET
/trips/{id}/progress -> route_line), which prepares them with the Dart port, so
the phone and the server match the bus on the identical line.

Cached per route: a cheap `updated_at` probe decides whether the geometry must be
reloaded. Never raises: any failure means "no route line" -> the 2D rule.
Module-agnostic (School and University alike); a route belongs to one org.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Optional

import route_match as rmatch
from database import supabase

log = logging.getLogger("route_runtime")

SIMPLIFY_M = 3.0
PROBE_EVERY_S = 60.0
_CACHE: dict = {}   # route_id -> {"updated_at", "coords", "probed", "prepared": {sig: route}}


def simplify(coords: Optional[list], tol_m: float = SIMPLIFY_M) -> Optional[list]:
    """Douglas-Peucker on a local metric plane; keeps the first and last point.
    Iterative (no recursion limit on long lines). Coordinates are returned as
    they came ([lng, lat]); points are only dropped, never moved."""
    pts = []
    for c in coords or []:
        if isinstance(c, (list, tuple)) and len(c) >= 2 and isinstance(c[0], (int, float)) and isinstance(c[1], (int, float)):
            if not pts or pts[-1][0] != c[0] or pts[-1][1] != c[1]:
                pts.append([float(c[0]), float(c[1])])
    if len(pts) < 3:
        return pts if len(pts) >= 2 else None
    lat0 = pts[0][1]
    kx = rmatch.K * math.cos(math.radians(lat0))
    xy = [((p[0] - pts[0][0]) * kx, (p[1] - lat0) * rmatch.K) for p in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        ax, ay = xy[i]
        bx, by = xy[j]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for m in range(i + 1, j):
            px, py = xy[m]
            if l2 == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > best:
                best, idx = d, m
        if idx >= 0 and best > tol_m:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [p for p, k in zip(pts, keep) if k]


def _coords(route_id: str) -> Optional[list]:
    now = time.monotonic()
    c = _CACHE.get(route_id)
    if c and now - c["probed"] < PROBE_EVERY_S:
        return c["coords"]
    try:
        row = supabase.table("routes").select("updated_at").eq("id", route_id).limit(1).execute().data
        upd = row[0].get("updated_at") if row else None
        if c and c["updated_at"] == upd and upd is not None:
            c["probed"] = now
            return c["coords"]
        geo = supabase.table("routes").select("geometry, updated_at").eq("id", route_id).limit(1).execute().data
        coords = simplify(rmatch.line_coords(geo[0].get("geometry"))) if geo else None
        _CACHE[route_id] = {"updated_at": upd, "coords": coords, "probed": now, "prepared": {}}
        return coords
    except Exception as exc:
        log.info("route line %s unavailable: %s", route_id, str(exc)[:120])
        return c["coords"] if c else None


def load(route_id: Optional[str], stops: list, far_m: float) -> tuple:
    """(prepared route or None, simplified coords or None) for a trip's route.
    The prepared route may be not ok (poor / missing) — callers pass it to the
    stop rule anyway (it falls back to 2D) and show its quality to admins."""
    if not route_id:
        return None, None
    coords = _coords(route_id)
    if not coords:
        return rmatch.prepare(None, stops, far_m), None
    sig = (round(far_m, 3), tuple((s["id"], s.get("lat"), s.get("lng")) for s in stops))
    entry = _CACHE.get(route_id) or {"prepared": {}}
    route = entry["prepared"].get(sig)
    if route is None:
        route = rmatch.prepare(coords, stops, far_m)
        entry.setdefault("prepared", {})
        if len(entry["prepared"]) > 8:
            entry["prepared"].clear()
        entry["prepared"][sig] = route
    return route, coords


def clear(route_id: Optional[str] = None) -> None:
    if route_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(route_id, None)


def quality_report(route: dict, stops: list) -> dict:
    """Plain admin view of a route's line: quality + one sentence per problem
    (EN + AR, formal). Used by GET /routes/{id}/quality and the routes list."""
    by_id = {s["id"]: s for s in stops}
    items = []
    for i in route.get("issues") or []:
        s = by_id.get(i.get("stop_id")) or {}
        name = s.get("name") or (f"#{s.get('stop_order')}" if s else "")
        code = i["code"]
        if code == "stop_far":
            t = rmatch.stop_far_text(i["offset_m"])
            en, ar = f"{name}: {t['en']}", f"{name}: {t['ar']}"
        elif code == "stop_off_line":
            m = int(round(i["offset_m"]))
            en = f"{name}: the route line does not pass this stop ({m} m away)."
            ar = f"{name}: خط المسار لا يمر بهذه المحطة (يبعد {m} مترًا)."
        elif code == "stop_order":
            en = f"{name}: the stop order does not follow the route line."
            ar = f"{name}: ترتيب المحطة لا يتبع اتجاه خط المسار."
        elif code == "too_short":
            en, ar = "The route line is too short to use.", "خط المسار قصير جدًا ولا يمكن استخدامه."
        elif code == "no_line":
            en, ar = "The route has no drawn line.", "لا يوجد خط مرسوم لهذا المسار."
        else:
            continue
        items.append({"code": code, "stop_id": i.get("stop_id"), "stop_name": s.get("name"),
                      "stop_order": s.get("stop_order"), "offset_m": i.get("offset_m"), "text_en": en, "text_ar": ar})
    q = route.get("quality") or "missing"
    summary_en = {"good": "The route line is good.",
                  "fair": "The route line is usable; some stop pins are far from it.",
                  "poor": "The route line has problems; tracking uses the stop pins only.",
                  "missing": "The route has no line; tracking uses the stop pins only."}[q]
    summary_ar = {"good": "خط المسار سليم.",
                  "fair": "خط المسار صالح للاستخدام، وبعض مواقع المحطات بعيدة عنه.",
                  "poor": "في خط المسار مشكلات؛ يعتمد التتبع على مواقع المحطات فقط.",
                  "missing": "لا يوجد خط للمسار؛ يعتمد التتبع على مواقع المحطات فقط."}[q]
    return {"quality": q, "usable": bool(route.get("ok")), "length_m": round(route.get("length_m") or 0.0, 1),
            "summary_en": summary_en, "summary_ar": summary_ar, "issues": items}
