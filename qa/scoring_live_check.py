"""LIVE check of the driver evaluation on production, with the qa_ fixtures only
(QA_LEDGER=..., QA_UNI_SLUG=qa-longrun-uni QA_SCHOOL_SLUG=qa-auth-school).

1. A qa_ driver runs a short trip (stands at qa_Stop A, drives to qa_Stop B at
   ~40 km/h, ends it). The backend sweeper must measure it within a few minutes
   and EXCLUDE it as test data (qa_account), with the decision explained.
2. The admin API answers for the qa_ owner (impersonation token): overview,
   settings (changed and restored), report, highlight, Trip debug section.
3. The driver's own screen API answers for the qa_ driver; a School qa_ owner
   gets the School kinds and none of the University's people.
Everything it creates is a qa_ trip of the ledger (cleanup_ledger.py).
"""
import json
import math
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, __import__("os").path.dirname(__file__))
import qa_lib  # noqa: E402
from qa_lib import api, load_ledger, mint_impersonation, sb  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


led = load_ledger()
slug = "qa-longrun-uni"
o = led["orgs"][slug]
code, d, _ = api("POST", "/auth/login", None, {"login": f"{o['drv1']['username']}@{slug}", "password": o["drv1"]["password"]})
assert code == 200, (code, d)
drv = d["access_token"]
org_u = sb("GET", f"organizations?select=id&slug=eq.{slug}")[0]["id"]
owner_u = sb("GET", f"profiles?select=id&org_id=eq.{org_u}&role=eq.owner&limit=1")[0]["id"]
adm = mint_impersonation(owner_u, org_u)

# 1. a real qa_ trip
code, t, _ = api("POST", "/trips/start", drv, {"assignment_id": o["asg_drv1"]["id"]})
assert code in (200, 201), (code, t)
trip_id = t.get("id") or t.get("trip", {}).get("id") or t.get("trip_id")
led.setdefault("live_trips", []).append(trip_id)
json.dump(led, open(qa_lib.LEDGER, "w"), indent=2)
print("trip", trip_id)
stops = sb("GET", f"route_stops?select=id,lat,lng,stop_order&route_id=eq.{o['route']['id']}&order=stop_order")
A, B = (stops[0]["lat"], stops[0]["lng"]), (stops[1]["lat"], stops[1]["lng"])
t0 = time.time()
while time.time() - t0 < 95:
    el = time.time() - t0
    if el < 45:
        (la, ln), sp = A, 0.0
    else:
        f = min(1.0, (el - 45) / 45)
        (la, ln), sp = (A[0] + (B[0] - A[0]) * f, A[1] + (B[1] - A[1]) * f), 11.0
    j = math.sin(el) * 0.00002
    fix = {"lat": la + j, "lng": ln - j, "speed": sp, "accuracy": 8.0,
           "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
    api("POST", f"/trips/{trip_id}/pings", drv, [fix])
    time.sleep(5)
code, _e, _ = api("POST", f"/trips/{trip_id}/end", drv, {"ended_at": datetime.now(timezone.utc).isoformat()})
check("qa_ trip ended", code == 200, f"HTTP {code}")

ts = None
for i in range(30):  # the sweeper measures finished trips >= 2 min old, a few per minute
    code, ts, _ = api("GET", f"/scoring/trips/{trip_id}", adm)
    if code == 200 and ts.get("measured"):
        break
    time.sleep(20)
check("sweeper measured the trip", ts and ts.get("measured"), f"after ~{(i + 1) * 20} s")
check("qa_ trip excluded as test data", ts and ts.get("status") == "excluded" and any(x["code"] == "qa_account" for x in ts.get("excluded") or []),
      json.dumps(ts.get("excluded") if ts else None, ensure_ascii=False))
check("the decision is explained", ts and any(d_.get("code") == "excluded_trip" and d_.get("ar") for d_ in ts.get("decisions") or []),
      (ts.get("decisions") or [{}])[0].get("en") if ts else "")

# 2. admin API
code, ov, _ = api("GET", "/scoring/overview", adm)
check("overview (University)", code == 200 and ov.get("kinds") == ["driver"], f"HTTP {code}, rows {len((ov or {}).get('rows') or [])}")
code, st, _ = api("GET", "/scoring/settings", adm)
check("settings read", code == 200 and st["effective"]["preset"] in ("balanced", "safety_first", "punctuality_first", "custom"), st.get("effective", {}).get("preset") if code == 200 else code)
saved_before = (st or {}).get("saved") or {}
code, pu, _ = api("PUT", "/scoring/settings", adm, {"speed_limit_kmh": 999, "preset": "safety_first"})
check("settings clamp", code == 200 and pu["effective"]["speed_limit_kmh"] == 140.0 and pu["effective"]["weights"]["speeding"] == 35,
      f"limit {pu.get('effective', {}).get('speed_limit_kmh') if code == 200 else code}")
# restore the qa_ org exactly as it was
ls = sb("GET", f"organizations?select=log_settings&id=eq.{org_u}")[0]["log_settings"] or {}
if saved_before:
    ls["driver_scoring"] = saved_before
else:
    ls.pop("driver_scoring", None)
sb("PATCH", f"organizations?id=eq.{org_u}", {"log_settings": ls})
code, rp, _ = api("GET", "/scoring/report", adm)
check("weekly report", code == 200 and rp.get("email") is False and "summary" in rp, f"HTTP {code}")
code, hl, _ = api("GET", "/scoring/highlight", adm)
check("highlight", code == 200 and hl.get("ready") is True, f"HTTP {code}")

# 3. driver + module separation
code, me, _ = api("GET", "/scoring/me", drv)
check("driver's own evaluation", code == 200 and me.get("enabled") is True and me.get("rank") is None,
      f"status {me.get('status') if code == 200 else code}, trips {me.get('trips') if code == 200 else '-'}")
code, _x, _ = api("GET", "/scoring/overview", drv)
check("a driver cannot read the ranking", code == 403, f"HTTP {code}")
s_slug = "qa-auth-school"
org_s = sb("GET", f"organizations?select=id&slug=eq.{s_slug}")[0]["id"]
owner_s = sb("GET", f"profiles?select=id&org_id=eq.{org_s}&role=eq.owner&limit=1")[0]["id"]
adm_s = mint_impersonation(owner_s, org_s)
code, ovs, _ = api("GET", "/scoring/overview", adm_s)
ids_u = {r["id"] for r in (ov or {}).get("rows") or []}
check("School sees School kinds only", code == 200 and ovs.get("kinds") == ["bus_driver", "supervisor"]
      and not ({r["id"] for r in ovs.get("rows") or []} & ids_u), f"HTTP {code}")
code, tss, _ = api("GET", f"/scoring/trips/{trip_id}", adm_s)
check("School cannot read the University trip", code == 200 and tss.get("measured") is False, f"measured={tss.get('measured') if code == 200 else code}")

print(f"\n{sum(1 for _, ok in results if ok)}/{len(results)} PASS")
sys.exit(0 if all(ok for _, ok in results) else 1)
