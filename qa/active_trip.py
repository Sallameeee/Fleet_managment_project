"""READ-ONLY: the qa_ driver's most recent trip and what reached the server.
  python qa/active_trip.py <org_slug> <ledger_key>     (QA_LEDGER=session2_fixtures.json)
"""
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_lib import cairo, load_ledger, sb  # noqa: E402

slug, key = sys.argv[1], sys.argv[2]
drv = load_ledger()["orgs"][slug][key]["id"]
t = sb("GET", f"trips?select=id,status,started_at,ended_at,live_state,last_fix_at&driver_id=eq.{drv}&order=started_at.desc&limit=1")
if not t:
    print("no trip")
    raise SystemExit
t = t[0]
tid = t["id"]
pings = sb("GET", f"location_pings?select=recorded_at,accuracy,is_outlier&trip_id=eq.{tid}&order=recorded_at")
hb = sb("GET", f"trip_heartbeats?select=net_state&trip_id=eq.{tid}")
ev = sb("GET", f"trip_events?select=source,type&trip_id=eq.{tid}&limit=5000")
print(f"trip {tid} status={t['status']} started={cairo(t['started_at'])} live_state={t.get('live_state')}")
print(f"pings={len(pings)} (accuracy on {sum(1 for p in pings if p.get('accuracy') is not None)}) "
      f"last={pings[-1]['recorded_at'] if pings else None} heartbeats={len(hb)} {dict(collections.Counter(h['net_state'] for h in hb))}")
print("app events:", dict(collections.Counter(e["type"] for e in ev if e["source"] == "app")))
