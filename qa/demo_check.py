"""Live result of demo runs, read from the database (service role).

    fleet-management/venv/Scripts/python qa/demo_check.py [minutes_back | full run ids ...]

Per run: the trip, every alert (EN/AR, severity, live/converted, notified,
escalated), deliveries, stop visits, trip_events counts, rider messages."""
import sys, os, collections
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fleet-management")
sys.path.insert(0, HERE)
os.chdir(HERE)
from database import supabase as S

TZ = ZoneInfo("Africa/Cairo")


def loc(v):
    if not v:
        return "-"
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d.astimezone(TZ).strftime("%H:%M:%S")


args = [a for a in sys.argv[1:] if not a.startswith("--")]
q = S.table("demo_runs").select("*").order("created_at")
if args and len(args[0]) > 10:
    q = q.in_("id", args)
else:
    mins = int(args[0]) if args else 120
    q = q.gte("created_at", (datetime.now(timezone.utc) - timedelta(minutes=mins)).isoformat())
runs = q.execute().data or []
routes = {r["id"]: r["name"] for r in S.table("routes").select("id,name").in_("id", list({r["route_id"] for r in runs if r.get("route_id")}) or ["00000000-0000-0000-0000-000000000000"]).execute().data}
for r in runs:
    if r["source"] == "schedule" and r["status"] == "queued":
        continue
    p = r.get("progress") or {}
    print(f"\n=== {r['scenario']} [{r['status']}] {routes.get(r['route_id'], '?')} run {r['id'][:8]} sched {loc(r['scheduled_start'])} err={r.get('error')}")
    print("   phone:", {k: p.get(k) for k in ("at", "waiting", "end_reason")}, p.get("stats"))
    tid = r.get("trip_id") or p.get("trip_id")
    if not tid:
        ev = S.table("alert_events").select("type,severity,status,started_at,message_en,notified_at,escalated_at").eq("assignment_id", r.get("assignment_id") or "00000000-0000-0000-0000-000000000000").execute().data or []
        for e in ev:
            print(f"   EV {e['type']:<18} {e['severity']:<6} {e['status']:<9} {loc(e['started_at'])} notified {loc(e['notified_at'])} esc {loc(e['escalated_at'])} | {(e['message_en'] or '')[:110]}")
        continue
    t = S.table("trips").select("trip_no,status,started_at,ended_at,end_reason,end_detail,is_test,is_test_reasons,start_mode").eq("id", tid).execute().data[0]
    print(f"   trip TR-{t['trip_no']} {t['status']} {loc(t['started_at'])}->{loc(t['ended_at'])} end={t['end_reason']} test={t['is_test']} {t.get('is_test_reasons') or ''} mode={t['start_mode']}")
    for e in S.table("alert_events").select("id,type,severity,status,started_at,ended_at,peak_value,limit_value,message_en,message_ar,notified_at,escalated_at,source").eq("trip_id", tid).order("started_at").execute().data or []:
        print(f"   EV {e['type']:<18} {e['severity']:<6} {e['status']:<9} {loc(e['started_at'])}-{loc(e['ended_at'])} peak={e['peak_value']} lim={e['limit_value']} src={e['source']} notified {loc(e['notified_at'])} esc {loc(e['escalated_at'])}")
        print(f"      en: {(e['message_en'] or '')[:150]}")
        print(f"      ar: {(e['message_ar'] or '')[:150]}")
    d = S.table("notification_deliveries").select("channel,status,reason,kind,recipient_role").eq("trip_id", tid).execute().data or []
    if d:
        print("   deliveries:", dict(collections.Counter(f"{x['kind']}/{x['channel']}/{x['status']}/{x['reason']}" for x in d)))
    v = S.table("stop_visits").select("stop_order,status,decided_by,arrival_time,departure_time,actual_dwell_seconds").eq("trip_id", tid).order("stop_order").execute().data or []
    print("   visits:", " ".join(f"{x['stop_order']}:{x['status']}/{x.get('decided_by') or '-'}@{loc(x['arrival_time'])}" for x in v))
    te = S.table("trip_events").select("type,source").eq("trip_id", tid).execute().data or []
    print("   trip_events:", dict(collections.Counter(f"{x['source']}:{x['type']}" for x in te if x["source"] != "app")), "app:", sum(1 for x in te if x["source"] == "app"))
    rn = S.table("rider_notices").select("message_en").eq("trip_id", tid).execute().data or []
    if rn:
        print("   rider notices:", [x["message_en"][:80] for x in rn])
