"""Critical anomalies (anomalies.py): app alive but GPS lost, trip not started
on time, off-route notification. In-memory DB; qa_ fixtures only.

Checks: an alert row + Trip debug line + (School only) a manager notification;
once per episode / per assignment per day / per 15 min (not spammy); Edit
Logs `enabled` and `notify` switches; University never gets notifications;
before migration 050 it still logs to Trip debug and stores no alert rows.

The per-type notifications checked here are the LEGACY path, used when the calm
event policy is switched off (EVENT_POLICY_ENABLED=0); with the policy on, the
event engine notifies red events only (test_event_engine.py)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
os.environ["LIFECYCLE_SWEEP"] = "0"

import fake_supabase  # noqa: E402

DB = fake_supabase.install()

import anomalies  # noqa: E402
import trip_events  # noqa: E402
import trip_lifecycle  # noqa: E402
from capacity_logic import LOCAL_TZ  # noqa: E402

ORG_U, ORG_S = "11111111-0000-4000-8000-0000000000a1", "22222222-0000-4000-8000-0000000000a2"
DRV = "aaaaaaaa-0000-4000-8000-0000000000d9"
TRIP = "f0000000-0000-4000-8000-0000000000a9"
NOW = datetime(2026, 11, 30, 5, 30, tzinfo=timezone.utc)  # 07:30 Cairo


def seed(org=ORG_S, log_settings=None, missing_enum=False):
    DB.reset()
    trip_events._probe.update(ok=None, at=0.0)
    trip_events._module_cache.clear()
    trip_lifecycle._probe.clear()
    anomalies._logged_episodes.clear()
    anomalies._off_route_sent.clear()
    try:
        import capacity_logic
        getattr(capacity_logic, "_module_cache", {}).clear()
    except Exception:
        pass
    t = DB.tables
    t["organizations"] = [
        {"id": ORG_U, "name": "qa_ Anom Uni", "module": "university", "status": "active", "log_settings": log_settings or {}},
        {"id": ORG_S, "name": "qa_ Anom School", "module": "school", "status": "active", "log_settings": log_settings or {}},
    ]
    t["routes"] = [{"id": "qa-route", "org_id": org, "name": "qa_ Route A"}]
    t["route_stops"] = []
    t["alerts"] = []
    t["notifications"] = []
    t["trip_events"] = []
    t["assignments"] = []
    t["trips"] = []
    t["location_pings"] = []
    t["profiles"] = [{"id": DRV, "org_id": org, "role": "driver", "name": "qa_ driver"}]
    if missing_enum:
        anomalies.types_available = lambda: False
    else:
        anomalies.types_available = lambda: True


def trip_row(org, last_fix_min_ago=6, hb_s_ago=20):
    return {"id": TRIP, "org_id": org, "driver_id": DRV, "route_id": "qa-route", "status": "active",
            "started_at": (NOW - timedelta(minutes=30)).isoformat(),
            "last_fix_at": (NOW - timedelta(minutes=last_fix_min_ago)).isoformat() if last_fix_min_ago is not None else None,
            "last_signal_at": (NOW - timedelta(seconds=hb_s_ago)).isoformat(),
            "last_heartbeat_at": (NOW - timedelta(seconds=hb_s_ago)).isoformat(), "live_state": "online_no_gps"}


LEGACY_POLICY = mock.patch.dict(os.environ, {"EVENT_POLICY_ENABLED": "0"})


class GpsLost(unittest.TestCase):
    @LEGACY_POLICY
    def test_school_alert_notification_and_debug_once_per_episode(self):
        seed(ORG_S)
        tr = trip_row(ORG_S)
        DB.tables["trips"] = [tr]
        self.assertEqual(anomalies.check_gps_lost(tr, now=NOW), "alerted")
        self.assertIsNone(anomalies.check_gps_lost(tr, now=NOW + timedelta(seconds=30)))  # same episode
        self.assertEqual(len([a for a in DB.tables["alerts"] if a["type"] == "gps_lost"]), 1)
        a = DB.tables["alerts"][0]
        self.assertIn("no GPS position for 6 min", a["detail"])
        self.assertIn("message_ar", a["meta"])
        notes = [n for n in DB.tables["notifications"] if n["type"] == "gps_lost"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["audience"], "manager")
        ev = [e for e in DB.tables["trip_events"] if e["type"] == "anomaly_gps_lost"]
        self.assertEqual(len(ev), 1)
        self.assertIn("Location may be switched off", ev[0]["message"])

    def test_new_episode_after_gps_came_back(self):
        seed(ORG_S)
        tr = trip_row(ORG_S)
        anomalies.check_gps_lost(tr, now=NOW)
        tr2 = trip_row(ORG_S, last_fix_min_ago=4)  # a newer fix, then lost again
        self.assertEqual(anomalies.check_gps_lost(tr2, now=NOW + timedelta(minutes=2)), "alerted")
        self.assertEqual(len([a for a in DB.tables["alerts"] if a["type"] == "gps_lost"]), 2)

    def test_below_threshold_or_really_offline_is_quiet(self):
        seed(ORG_S)
        self.assertIsNone(anomalies.check_gps_lost(trip_row(ORG_S, last_fix_min_ago=2), now=NOW))   # 2 < 3 min
        self.assertIsNone(anomalies.check_gps_lost(trip_row(ORG_S, hb_s_ago=900), now=NOW))         # app silent = offline
        self.assertEqual(DB.tables["alerts"], [])

    def test_university_gets_alert_but_no_notification(self):
        seed(ORG_U)
        anomalies.check_gps_lost(trip_row(ORG_U), now=NOW)
        self.assertEqual(len(DB.tables["alerts"]), 1)
        self.assertEqual(DB.tables["notifications"], [])

    def test_edit_logs_switches(self):
        seed(ORG_S, log_settings={"gps_lost": {"enabled": True, "threshold": 3, "notify": False}})
        anomalies.check_gps_lost(trip_row(ORG_S), now=NOW)
        self.assertEqual(len(DB.tables["alerts"]), 1)
        self.assertEqual(DB.tables["notifications"], [])
        seed(ORG_S, log_settings={"gps_lost": {"enabled": False}})
        self.assertIsNone(anomalies.check_gps_lost(trip_row(ORG_S), now=NOW))
        self.assertEqual(DB.tables["alerts"], [])
        seed(ORG_S, log_settings={"gps_lost": {"enabled": True, "threshold": 10}})
        self.assertIsNone(anomalies.check_gps_lost(trip_row(ORG_S), now=NOW))  # 6 < 10 min

    def test_before_migration_050_logs_to_trip_debug_only(self):
        seed(ORG_S, missing_enum=True)
        tr = trip_row(ORG_S)
        self.assertEqual(anomalies.check_gps_lost(tr, now=NOW), "logged")
        self.assertIsNone(anomalies.check_gps_lost(tr, now=NOW + timedelta(seconds=30)))
        self.assertEqual(DB.tables["alerts"], [])
        self.assertEqual(len([e for e in DB.tables["trip_events"] if e["type"] == "anomaly_gps_lost"]), 1)

    def test_sweeper_runs_it(self):
        seed(ORG_S)
        DB.tables["trips"] = [trip_row(ORG_S)]
        out = trip_lifecycle.sweep_once(only_trip_ids={TRIP}, now=NOW)
        self.assertEqual(out.get("gps_lost"), 1, out)


class NotStarted(unittest.TestCase):
    def _asg(self, org, start="07:00", end="09:00"):
        today = NOW.astimezone(LOCAL_TZ).date().isoformat()
        return {"id": "qa-asg-1", "org_id": org, "driver_id": DRV, "route_id": "qa-route", "trip_date": today,
                "start_time": start, "end_time": end, "shift_label": "Morning"}

    @LEGACY_POLICY
    def test_late_assignment_alerts_once(self):
        seed(ORG_S)
        DB.tables["assignments"] = [self._asg(ORG_S)]
        self.assertEqual(anomalies.check_not_started(now=NOW, force=True), 1)       # 07:30, 30 min late
        self.assertEqual(anomalies.check_not_started(now=NOW + timedelta(minutes=5), force=True), 0)
        a = [x for x in DB.tables["alerts"] if x["type"] == "trip_not_started"]
        self.assertEqual(len(a), 1)
        self.assertIn("was due at 07:00 and is 30 min late", a[0]["detail"])
        self.assertIsNone(a[0]["trip_id"])
        self.assertEqual(len([n for n in DB.tables["notifications"] if n["type"] == "trip_not_started"]), 1)

    def test_started_trip_or_not_yet_due_is_quiet(self):
        seed(ORG_S)
        DB.tables["assignments"] = [self._asg(ORG_S)]
        DB.tables["trips"] = [{"id": TRIP, "org_id": ORG_S, "assignment_id": "qa-asg-1", "status": "active",
                               "started_at": (NOW - timedelta(minutes=25)).isoformat()}]
        self.assertEqual(anomalies.check_not_started(now=NOW, force=True), 0)
        seed(ORG_S)
        DB.tables["assignments"] = [self._asg(ORG_S, start="07:25")]               # due 07:35
        self.assertEqual(anomalies.check_not_started(now=NOW, force=True), 0)
        seed(ORG_S)
        DB.tables["assignments"] = [self._asg(ORG_S, start="05:00", end="07:00")]  # window over
        self.assertEqual(anomalies.check_not_started(now=NOW, force=True), 0)

    def test_university_alert_without_notification(self):
        seed(ORG_U)
        DB.tables["assignments"] = [self._asg(ORG_U)]
        self.assertEqual(anomalies.check_not_started(now=NOW, force=True), 1)
        self.assertEqual(DB.tables["notifications"], [])


class OffRouteNotify(unittest.TestCase):
    @LEGACY_POLICY
    def test_at_most_one_notification_per_15_min(self):
        seed(ORG_S)
        tr = trip_row(ORG_S)
        sent = [anomalies.off_route_detected(tr, "qa_ 420 m off the route", NOW + timedelta(minutes=m)) for m in (0, 3, 9)]
        self.assertEqual(sent.count(True), 1)
        self.assertEqual(len([e for e in DB.tables["trip_events"] if e["type"] == "anomaly_off_route"]), 3)
        self.assertEqual(len(DB.tables["notifications"]), 1)


class EditLogsCatalog(unittest.TestCase):
    def test_notify_flag_validated(self):
        import log_settings_logic as L
        seed(ORG_S)
        merged = L.validate_and_merge(ORG_S, "school", {"gps_lost": {"notify": False, "threshold": 5}})
        self.assertEqual(merged["gps_lost"], {"notify": False, "threshold": 5.0, "enabled": True})
        with self.assertRaises(ValueError):
            L.validate_and_merge(ORG_S, "school", {"speeding": {"notify": True}})
        eff = L.effective_log_settings(ORG_S)
        self.assertTrue(eff["trip_not_started"]["notify"])
        self.assertNotIn("notify", eff["speeding"])


if __name__ == "__main__":
    unittest.main()
