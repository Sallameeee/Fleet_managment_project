"""LIVE check of route-aware tracking + the server ETA on production, with the
qa_ University fixtures only (QA_LEDGER=..., QA_UNI_SLUG=qa-longrun-uni).

Starts a qa_ trip, sends fixes in real time (stand 2.5 min at qa_Stop A, drive
to qa_Stop B at ~12 km/h, stand 40 s), then checks: the /pings response
carries progress.eta + progress.route (on the route), GET progress carries the
route_line for the phone, the Mapbox source appears, snapshots and an accuracy
record exist, the qa_ passenger's track carries one ETA. Ends the trip.
Everything it creates is a qa_ trip of the ledger's driver (cleanup_ledger.py).
"""
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, __import__("os").path.dirname(__file__))
from qa_lib import api, load_ledger, sb  # noqa: E402

led = load_ledger()
o = led["orgs"]["qa-longrun-uni"]
slug = "qa-longrun-uni"
code, d, _ = api("POST", "/auth/login", None, {"login": f"{o['drv1']['username']}@{slug}", "password": o["drv1"]["password"]})
assert code == 200, (code, d)
tok = d["access_token"]
code, t, _ = api("POST", "/trips/start", tok, {"assignment_id": o["asg_drv1"]["id"]})
assert code in (200, 201), (code, t)
trip_id = t.get("id") or t.get("trip", {}).get("id") or t.get("trip_id")
print("trip", trip_id)
led.setdefault("live_trips", []).append(trip_id)
json.dump(led, open(__import__("qa_lib").LEDGER, "w"), indent=2)
code, pr, _ = api("GET", f"/trips/{trip_id}/progress", tok)
prog = pr["progress"]
print("route quality", (prog.get("route") or {}).get("quality"), "route_line points", len(prog.get("route_line") or []))
stops = sb("GET", f"route_stops?select=id,name,lat,lng,stop_order&route_id=eq.{o['route']['id']}&order=stop_order")
A, B = (stops[0]["lat"], stops[0]["lng"]), (stops[1]["lat"], stops[1]["lng"])
t0 = time.time()
STAND_A, DRIVE, STAND_B = 150.0, 165.0, 40.0


def pos(el):
    if el < STAND_A:
        return A, 0.0
    if el < STAND_A + DRIVE:
        f = (el - STAND_A) / DRIVE
        return (A[0] + (B[0] - A[0]) * f, A[1] + (B[1] - A[1]) * f), 3.4
    return B, 0.0


last = None
seen = {"eta": 0, "mapbox": 0, "on_route": 0}
while time.time() - t0 < STAND_A + DRIVE + STAND_B:
    el = time.time() - t0
    (la, ln), sp = pos(el)
    j = math.sin(el) * 0.00003
    fix = {"lat": la + j, "lng": ln - j, "speed": sp, "accuracy": 8.0,
           "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
    code, res, _ = api("POST", f"/trips/{trip_id}/pings", tok, [fix])
    p = (res or {}).get("progress") or {}
    if p.get("eta"):
        seen["eta"] += 1
        if any("mapbox" in s.get("sources", {}) for s in p["eta"]["stops"]):
            seen["mapbox"] += 1
        last = p
    if (p.get("route") or {}).get("on_route"):
        seen["on_route"] += 1
    time.sleep(5)
print("responses with eta:", seen)
if last:
    nx = last["eta"]["stops"][0] if last["eta"]["stops"] else None
    print("next stop eta:", nx and {k: nx[k] for k in ("name", "eta_s", "approx", "sources")})
code, pax, _ = api("POST", "/auth/passenger/login", None, {"email": o["passenger"]["email"], "password": o["passenger"]["default_password"]})
if code == 200:
    code, tr, _ = api("GET", "/passenger/me/track", pax["access_token"])
    print("passenger track eta:", code, (tr or {}).get("eta"), "stop:", (tr or {}).get("effective_stop"))
code, end, _ = api("POST", f"/trips/{trip_id}/end", tok, {})
print("end", code)
snaps = sb("GET", f"eta_snapshots?select=id&trip_id=eq.{trip_id}")
acc = sb("GET", f"eta_accuracy?select=stop_id,horizon_min,source,error_s&trip_id=eq.{trip_id}")
usage = sb("GET", "eta_mapbox_usage?select=month,calls")
print("snapshots", len(snaps), "accuracy rows", len(acc), acc[:4], "mapbox usage", usage)
ev = sb("GET", f"trip_events?select=type&trip_id=eq.{trip_id}&type=in.(route_left,route_rejoined,route_wrong_way,stop_arrived,stop_departed)")
print("route/stop events:", sorted({e['type'] for e in ev}))
