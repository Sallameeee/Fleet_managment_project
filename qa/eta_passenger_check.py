"""LIVE: the qa_ student sees the server's ONE ETA for their stop (production,
qa_ fixtures only). Sets the qa_ student's stop to qa_Stop C on the qa_ route,
starts a short qa_ trip, drives toward stop C in real time and reads
/passenger/me/track while the trip runs. Ends the trip."""
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, __import__("os").path.dirname(__file__))
from qa_lib import api, load_ledger, save_ledger, sb  # noqa: E402

led = load_ledger()
o = led["orgs"]["qa-longrun-uni"]
pax = sb("GET", f"profiles?select=id&email=eq.{o['passenger']['email']}")
pid = pax[0]["id"]
sb("PATCH", f"passengers?id=eq.{pid}&name=like.qa_*", {"route_id": o["route"]["id"], "drop_off_stop": "qa_Stop C"})
code, d, _ = api("POST", "/auth/login", None, {"login": f"{o['drv1']['username']}@qa-longrun-uni", "password": o["drv1"]["password"]})
tok = d["access_token"]
code, t, _ = api("POST", "/trips/start", tok, {"assignment_id": o["asg_drv1"]["id"]})
trip_id = t.get("id") or t.get("trip", {}).get("id") or t.get("trip_id")
led.setdefault("live_trips", []).append(trip_id)
save_ledger(led)
stops = sb("GET", f"route_stops?select=lat,lng&route_id=eq.{o['route']['id']}&order=stop_order")
A, C = (stops[0]["lat"], stops[0]["lng"]), (stops[2]["lat"], stops[2]["lng"])
code, p, _ = api("POST", "/auth/passenger/login", None, {"email": o["passenger"]["email"], "password": o["passenger"]["default_password"]})
ptok = p["access_token"]
t0 = time.time()
while time.time() - t0 < 75:
    f = min(1.0, (time.time() - t0) / 400.0)
    fix = {"lat": A[0] + (C[0] - A[0]) * f, "lng": A[1] + (C[1] - A[1]) * f, "speed": 2.8, "accuracy": 8.0,
           "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
    api("POST", f"/trips/{trip_id}/pings", tok, [fix])
    time.sleep(5)
code, tr, _ = api("GET", "/passenger/me/track", ptok)
print("trip", trip_id, "| student stop:", tr.get("effective_stop"), "| eta:", tr.get("eta"))
print("end", api("POST", f"/trips/{trip_id}/end", tok, {})[0])
