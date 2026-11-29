"""App events must never be silently lost (bug found on the real phone,
2026-11-29): 048's PARTIAL unique index made every PostgREST upsert of app
events fail with 42P10 on real Postgres, the endpoint still answered 200, and
the phone deleted the batch.

  * no partial unique index survives the migrations (PostgREST on_conflict
    cannot use one) — 049 replaces 048's;
  * when the decision log cannot store a batch, POST /trips/{id}/events answers
    503 (the app keeps the batch and retries), never 200.
"""

import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import test_pipeline as tp  # noqa: E402  (in-memory DB + test auth)
import trip_events  # noqa: E402

MIG = Path(HERE).parent / "migrations"


class NoPartialUniqueIndex(unittest.TestCase):
    def test_no_upsert_targets_a_partial_unique_index(self):
        """Partial unique indexes are fine as plain constraints, but an
        `on_conflict=` upsert on the same columns fails on real Postgres (42P10)."""
        root = Path(HERE).parent
        targets = set()
        for py in list(root.glob("*.py")) + list((root / "routers").glob("*.py")):
            src = py.read_text(encoding="utf-8")
            for m in re.finditer(r"on_conflict\s*=\s*[\"']([\w, ]+)[\"']", src):
                tables = re.findall(r"table\(\s*[\"'](\w+)[\"']", src[max(0, m.start() - 400):m.start()])
                if tables:
                    targets.add((tables[-1], tuple(sorted(c.strip() for c in m.group(1).split(",")))))
        live = {}
        for f in sorted(MIG.glob("*.sql")):
            sql = re.sub(r"--[^\n]*", "", f.read_text(encoding="utf-8")).lower()
            for m in re.finditer(r"create\s+unique\s+index\s+(?:if\s+not\s+exists\s+)?(\w+)\s+on\s+(\w+)\s*\(([^)]*)\)([^;]*);", sql, re.S):
                cols = tuple(sorted(c.strip() for c in m.group(3).split(",")))
                live[m.group(1)] = ((m.group(2), cols), bool(re.search(r"\bwhere\b", m.group(4))), f.name)
            for m in re.finditer(r"drop\s+index\s+(?:if\s+exists\s+)?(\w+)", sql):
                live.pop(m.group(1), None)
        bad = {name: (cols, src) for name, (cols, partial, src) in live.items() if partial and cols in targets}
        self.assertEqual(bad, {}, f"upsert on_conflict targets a PARTIAL unique index: {bad}")
        self.assertIn(("trip_events", ("client_event_id", "trip_id")), {c for c, p, s in live.values() if not p},
                      "trip_events needs a plain unique index on (trip_id, client_event_id)")


class EventsNeverLostSilently(unittest.TestCase):
    TRIP = "f0000000-0000-4000-8000-0000000000e1"

    def setUp(self):
        tp.seed(datetime.now(timezone.utc) - timedelta(minutes=10), self.TRIP)
        self.batch = {"app_version": "1.1.0", "build": "2", "platform": "android", "events": [
            {"id": "11111111-1111-4111-8111-111111111111", "type": "gps.first_fix",
             "at": datetime.now(timezone.utc).isoformat(), "data": {"provider": "location_manager"}}]}

    def test_stored_batch_is_200(self):
        r = tp.CLIENT.post(f"/trips/{self.TRIP}/events", json=self.batch, headers=tp.H("drv_u"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["stored"], 1)

    def test_storage_error_is_503_not_200(self):
        orig = trip_events.supabase.table

        def broken(name):
            t = orig(name)
            if name == "trip_events":
                def upsert(*a, **k):
                    raise RuntimeError("there is no unique or exclusion constraint matching the ON CONFLICT specification")
                t.upsert = upsert
            return t
        trip_events.supabase.table = broken
        try:
            r = tp.CLIENT.post(f"/trips/{self.TRIP}/events", json=self.batch, headers=tp.H("drv_u"))
        finally:
            trip_events.supabase.table = orig
        self.assertEqual(r.status_code, 503, r.text)

    def test_server_logging_stays_best_effort(self):
        orig = trip_events.supabase.table

        def broken(name):
            raise RuntimeError("db down")
        trip_events.supabase.table = broken
        try:
            n = trip_events.write([{"trip_id": self.TRIP, "type": "x", "client_event_id": "c1"}])
        finally:
            trip_events.supabase.table = orig
        self.assertEqual(n, 0)  # never raises without strict=True


if __name__ == "__main__":
    unittest.main()
