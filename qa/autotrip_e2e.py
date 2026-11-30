"""qa_ end-to-end harness for automatic trips (QA orgs ONLY: qa-longrun-uni / qa-auth-school).

  python qa/autotrip_e2e.py setup [minutes_until_start]   fixtures + schedule + org settings + driver token
  python qa/autotrip_e2e.py today                          GET /today for both qa orgs (separation check)
  python qa/autotrip_e2e.py trip                           the qa driver's newest trip today (status, mode, end)
  python qa/autotrip_e2e.py restore                        put the qa org's auto_trip settings back

Ledger: qa/out/$QA_LEDGER (default session6_fixtures.json); cleanup with qa/cleanup_ledger.py.
The phone test token (8 h, signed like an impersonation token) is minted separately into qa/out/drv_token.txt (gitignored), never printed.
"""
import os
import sys
from datetime import datetime, timedelta

os.environ.setdefault("QA_UNI_SLUG", "qa-longrun-uni")
os.environ.setdefault("QA_SCHOOL_SLUG", "qa-auth-school")
os.environ.setdefault("QA_LEDGER", "session6_fixtures.json")
assert os.environ["QA_UNI_SLUG"].startswith("qa-") and os.environ["QA_SCHOOL_SLUG"].startswith("qa-")

import setup_fixtures  # noqa: E402
from qa_lib import CAIRO, OUT, S_SLUG, U_SLUG, api, evidence, load_ledger, mint_impersonation, save_ledger, sb  # noqa: E402


def owner_token(o):
    return mint_impersonation(o["owner_id"], o["org_id"])


def setup(minutes: int) -> None:
    setup_fixtures.main()
    led = load_ledger()
    u = led["orgs"][U_SLUG]
    s = led["orgs"][S_SLUG]
    tok = owner_token(u)
    # Org settings: automatic start ON, short waits for the test (original kept for restore).
    if "auto_trip_original" not in u:
        cur = sb("GET", f"organizations?select=log_settings&id=eq.{u['org_id']}")[0].get("log_settings") or {}
        u["auto_trip_original"] = cur.get("auto_trip")
        save_ledger(led)
    code, d, _ = api("PATCH", "/log-settings/auto-trip", tok, {"auto_start": True, "end_wait_min": 2, "end_parked_min": 2,
                                                               "reminder_repeat_min": 3})
    assert code == 200, (code, d)
    now = datetime.now(CAIRO)
    start = now + timedelta(minutes=minutes)
    for akey, at in (("asg_drv1", start), ("asg_drv2", now - timedelta(minutes=30))):
        sb("PATCH", f"assignments?id=eq.{u[akey]['id']}",
           {"start_time": at.strftime("%H:%M"), "end_time": (at + timedelta(hours=3)).strftime("%H:%M")})
    # School org: one late assignment too (separation check on the Today screen).
    sb("PATCH", f"assignments?id=eq.{s['asg_drv2']['id']}",
       {"start_time": (now - timedelta(minutes=20)).strftime("%H:%M"), "end_time": (now + timedelta(hours=2)).strftime("%H:%M")})
    code, d, _ = api("POST", "/auth/login", None, {"login": f"{u['drv1']['username']}@{U_SLUG}", "password": u["drv1"]["password"]})
    assert code == 200, (code, str(d)[:200])
    evidence(f"autotrip e2e setup: qa_drv1_u assignment starts {start:%H:%M} Cairo; auto_start ON, end wait 2 min; driver login OK")


def today() -> None:
    led = load_ledger()
    for slug in (U_SLUG, S_SLUG):
        o = led["orgs"][slug]
        code, d, _ = api("GET", "/today", owner_token(o))
        print(slug, code, d.get("counts") if isinstance(d, dict) else d)
        for r in (d.get("rows") or [])[:8]:
            print("  ", r["group"], r["problem"], r["route_name"], "|", r["sentence_en"])


def trip() -> None:
    led = load_ledger()
    u = led["orgs"][U_SLUG]
    rows = sb("GET", f"trips?select=id,status,start_mode,started_at,ended_at,end_reason,end_detail&driver_id=eq.{u['drv1']['id']}"
                     f"&order=started_at.desc&limit=1")
    print(rows)
    if rows:
        led.setdefault("trips", [])
        if rows[0]["id"] not in led["trips"]:
            led["trips"].append(rows[0]["id"])
            save_ledger(led)
        ev = sb("GET", f"trip_events?select=occurred_at,type,message&trip_id=eq.{rows[0]['id']}"
                       f"&type=in.(auto_start,auto_end,auto_end_waiting,auto_end_held,lifecycle_trip_started,lifecycle_trip_ended)&order=occurred_at")
        for e in ev:
            print("  ", e["occurred_at"], e["type"], "|", e["message"])


def restore() -> None:
    led = load_ledger()
    u = led["orgs"][U_SLUG]
    cur = sb("GET", f"organizations?select=log_settings&id=eq.{u['org_id']}")[0].get("log_settings") or {}
    orig = u.get("auto_trip_original")
    if orig is None:
        cur.pop("auto_trip", None)
    else:
        cur["auto_trip"] = orig
    sb("PATCH", f"organizations?id=eq.{u['org_id']}", {"log_settings": cur})
    evidence("autotrip e2e: qa org auto_trip settings restored")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "today"
    if cmd == "setup":
        setup(int(sys.argv[2]) if len(sys.argv) > 2 else 14)
    elif cmd == "today":
        today()
    elif cmd == "trip":
        trip()
    elif cmd == "restore":
        restore()
