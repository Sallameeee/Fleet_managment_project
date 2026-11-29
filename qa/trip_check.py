"""READ-ONLY server-side check of one trip (GET via the service key): what the
driver app delivered and what the backend decided.

  python qa/trip_check.py <trip_id> [--since ISO]

Prints: fixes stored (accepted / tagged rejects by reason), accuracy present,
recorded_at vs created_at lag (clock / buffering), the longest gap between fixes,
heartbeats, live_state + last_fix_at, progress (next stop, statuses), stop
visits, and the app's own decision log (counts per event type).
"""
import argparse
import collections
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_lib import cairo, sb  # noqa: E402


def dt(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trip_id")
    a = ap.parse_args()
    tid = a.trip_id
    trip = sb("GET", f"trips?select=id,status,started_at,ended_at,live_state,live_state_at,last_fix_at,progress_state,route_id&id=eq.{tid}")[0]
    print(f"trip {tid[:8]} status={trip['status']} started={cairo(trip['started_at'])} live_state={trip['live_state']} "
          f"last_fix_at={trip['last_fix_at'] and cairo(trip['last_fix_at'])}")
    pings = sb("GET", f"location_pings?select=recorded_at,created_at,accuracy,is_outlier,reject_reason&trip_id=eq.{tid}&order=recorded_at&limit=20000")
    rej = collections.Counter(p.get("reject_reason") for p in pings if p.get("is_outlier"))
    with_acc = sum(1 for p in pings if p.get("accuracy") is not None)
    print(f"fixes stored={len(pings)} accepted={len(pings) - sum(rej.values())} rejects={dict(rej)} with_accuracy={with_acc}")
    if pings:
        lags = sorted((dt(p["created_at"]) - dt(p["recorded_at"])).total_seconds() for p in pings)
        gaps = [(dt(b["recorded_at"]) - dt(a_["recorded_at"])).total_seconds() for a_, b in zip(pings, pings[1:])]
        print(f"  upload lag s: median={lags[len(lags) // 2]:.1f} max={lags[-1]:.1f} min={lags[0]:.1f}  "
              f"longest gap between fixes={max(gaps) if gaps else 0:.0f}s  first={cairo(pings[0]['recorded_at'])} last={cairo(pings[-1]['recorded_at'])}")
        utc_ok = all(str(p["recorded_at"]).endswith(("+00:00", "Z")) for p in pings)
        print(f"  recorded_at stored as UTC: {utc_ok}")
    hb = sb("GET", f"trip_heartbeats?select=sent_at,net_state&trip_id=eq.{tid}&order=sent_at")
    print(f"heartbeats={len(hb)} net_states={dict(collections.Counter(h.get('net_state') for h in hb))}")
    ps = trip.get("progress_state") or {}
    stops = sb("GET", f"route_stops?select=id,name,stop_order&route_id=eq.{trip['route_id']}&order=stop_order")
    st = {s["id"]: (ps.get("stops") or {}).get(s["id"], {}).get("status") for s in stops}
    print(f"progress k={ps.get('k')} of {len(stops)}: " + ", ".join(f"{s['name']}={st[s['id']]}" for s in stops))
    vis = sb("GET", f"stop_visits?select=stop_id,status,decided_by,closest_m,arrival_time,departure_time&trip_id=eq.{tid}")
    names = {s["id"]: s["name"] for s in stops}
    for v in sorted(vis, key=lambda v: v["arrival_time"] or ""):
        print(f"  visit {names.get(v['stop_id'], v['stop_id'][:8])}: {v['status']} by {v.get('decided_by')} closest={v.get('closest_m')} "
              f"arr={v['arrival_time'] and cairo(v['arrival_time'])} dep={v['departure_time'] and cairo(v['departure_time'])}")
    ev = sb("GET", f"trip_events?select=source,type&trip_id=eq.{tid}&limit=20000")
    app = collections.Counter(e["type"] for e in ev if e["source"] == "app")
    srv = collections.Counter(e["type"] for e in ev if e["source"] == "server")
    print(f"app events={sum(app.values())}: {dict(sorted(app.items()))}")
    print(f"server events={sum(srv.values())}: {dict(sorted(srv.items()))}")


if __name__ == "__main__":
    main()
