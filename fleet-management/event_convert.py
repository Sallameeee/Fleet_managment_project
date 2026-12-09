"""HISTORICAL CONVERSION: stored `alerts` rows -> `alert_events` (the event
model of event_engine.py), so old and new data look and query the same.

Rules
  * The original `alerts` rows are only READ — never deleted, never rewritten.
  * Every original row ends up in exactly one event, and the ledger
    `alert_event_conversions` (migration 057) records which event and by which
    rule. Re-running skips rows already in the ledger (idempotent); events are
    upserted by the engine (same key / same time span = same event), so a
    re-run never duplicates anything.
  * Old-style rows are rebuilt as real events from the trip's stored fixes with
    the very same rules the live engine uses:
      speeding / off_route   the old rising-edge rows ("81 km/h exceeded 80")
                             are grouped into the episode that contains them,
                             recomputed with its true start, end, peak, duration
      connection_lost + connection_restored   one event: lost at X, back at Y
      offline                folded into the connection loss it belongs to
      long_stop              the real end of the stand-still, from the fixes
      trip_not_started       one event per assignment and day (late start ->
                             started / never), "moved without a trip" = red
      wrong_way              detections within 10 min = one event
      the rest               one event per row
    A row that no recomputed episode contains is converted as it is.
  * Converted events never notify anyone; they are unread only if the original
    rows were unread and the event is not green.

Usage (from fleet-management/, with the production .env):
  python event_convert.py --dry-run        # what would happen, writes nothing
  python event_convert.py                  # convert (safe to re-run: converted rows are skipped)
  python event_convert.py --rebuild        # drop the CONVERTED events + their ledger rows and convert
                                           # again (after a conversion rule changed); live events and
                                           # the original alerts are never touched
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

import episodes
import event_engine as ee
import event_text as tx
import gps_filter
from database import supabase

P = gps_filter.parse_dt
MATCH_PAD_S = 35  # an old rising-edge row sits at most one merge gap away from its episode


def _all(table: str, cols: str, order: str = "id", **eq) -> list:
    rows, off = [], 0
    while True:
        q = supabase.table(table).select(cols)
        for k, v in eq.items():
            q = q.eq(k, v)
        page = q.order(order).range(off, off + 999).execute().data or []
        rows += page
        if len(page) < 1000:
            return rows
        off += 1000


def _pings(trip_id: str) -> list:
    rows, off = [], 0
    while True:
        page = gps_filter.select_pings_tolerant(
            lambda cols: supabase.table("location_pings").select(cols).eq("trip_id", trip_id)
            .order("recorded_at", desc=False).range(off, off + 999))
        rows += page
        if len(page) < 1000:
            break
        off += 1000
    clean = gps_filter.clean_pings([r for r in rows if r.get("lat") is not None and r.get("lng") is not None])
    return [{"lat": r["lat"], "lng": r["lng"], "speed": r.get("speed"), "recorded_dt": P(r["recorded_at"]),
             **{k: r[k] for k in ("accuracy", "trust", "speed_src", "speed_raw") if r.get(k) is not None}} for r in clean]


def _meta(a: dict) -> dict:
    return a.get("meta") if isinstance(a.get("meta"), dict) else {}


def _num(rx: str, text: Optional[str]) -> Optional[float]:
    m = re.search(rx, text or "")
    return float(m.group(1)) if m else None


def _brief_speed(v: float, limit: float, source: Optional[str]) -> tuple:
    """An old single-moment speeding row (the rising-edge detector) that no
    real episode holds: a brief reading, said as such."""
    from alert_text import _LIMIT_SOURCE, ar_num
    src_en, src_ar = _LIMIT_SOURCE.get(source or "org", _LIMIT_SOURCE["org"])
    vi, li = int(round(v)), int(round(limit))
    if v <= limit + 0.5:
        return (f"Brief speed reading at the {src_en} of {li} km/h (under 10 s)",
                f"قراءة سرعة لحظية عند {src_ar} {ar_num(li)} كم/س (أقل من ١٠ ثوانٍ)")
    return (f"Brief speed reading of {vi} km/h over the {src_en} of {li} km/h (under 10 s)",
            f"قراءة سرعة لحظية {ar_num(vi)} كم/س فوق {src_ar} {ar_num(li)} كم/س (أقل من ١٠ ثوانٍ)")


class Converter:
    def __init__(self, dry_run: bool, run_id: str):
        self.dry = dry_run
        self.run_id = run_id
        self.ledger: list = []
        self.events: list = []
        self.counts = Counter()

    # -- output --------------------------------------------------------------
    def emit(self, rows: list, rule: str, ev: Optional[dict], note: str = "") -> None:
        for a in rows:
            self.ledger.append({"alert_id": a["id"], "event_id": (ev or {}).get("id"), "org_id": a["org_id"], "rule": rule,
                                "run_id": self.run_id, "note": note[:300] or None})
        self.counts[rule] += len(rows)

    def record(self, rows: list, rule: str, trip: dict, type_: str, **kw) -> None:
        unread = any(not a.get("is_read") for a in rows)
        if kw.get("messages"):
            from alert_text import strip_rule
            kw["messages"] = tuple(strip_rule(m) if m else m for m in kw["messages"])
        if self.dry:
            sev = ee.evaluate(type_, ee.org_rules(rows[0]["org_id"]), start=kw["start"], end=kw.get("end") or kw["start"],
                              samples=kw.get("samples"), value=kw.get("value"), value_at=kw.get("value_at"),
                              fixed=kw.get("fixed") or ee.TYPES.get(type_, {}).get("fixed"), forced=kw.get("forced"))["severity"]
            ev = {"id": None, "type": type_, "severity": sev, "started_at": kw["start"].isoformat(),
                  "message_en": (kw.get("messages") or (None,))[0]}
        else:
            ev = ee.record(trip, type_, source="converted", is_read=not unread, now=datetime.now(timezone.utc), **kw)
            if ev and unread and ev.get("severity") == "green":
                ee._update(ev["id"], {"is_read": True})
            if ev:
                for a in rows:  # link the raw rows to the event
                    if a["id"] not in (ev.get("alert_ids") or []):
                        ev["alert_ids"] = sorted(set((ev.get("alert_ids") or []) + [a["id"]]))
                ee._update(ev["id"], {"alert_ids": ev["alert_ids"]})
        self.events.append(ev or {"type": type_, "failed": True})
        self.emit(rows, rule, ev)

    # -- per trip --------------------------------------------------------------
    def trip(self, trip: dict, rows: list) -> None:
        by = defaultdict(list)
        for a in rows:
            t = a["type"]
            if t == "short_stop" and str(a.get("detail") or "").startswith("Long stop:"):
                t = "long_stop"  # pre-039 rows stored a long stop under short_stop
            by[t].append(a)
        need_fixes = any(by.get(t) for t in ("speeding", "off_route", "long_stop", "gps_lost", "short_stop"))
        fixes = _pings(trip["id"]) if need_fixes and trip.get("id") else []
        self.speeding(trip, by.pop("speeding", []), fixes)
        self.off_route(trip, by.pop("off_route", []), fixes)
        self.connections(trip, by.pop("connection_lost", []), by.pop("connection_restored", []), by.pop("offline", []))
        for a in by.pop("long_stop", []):
            self.long_stop(trip, a, fixes)
        for a in by.pop("gps_lost", []):
            self.gps_lost(trip, a, fixes)
        for a in by.pop("short_stop", []):
            self.short_stop(trip, a, fixes)
        self.wrong_way(trip, by.pop("wrong_way", []))
        for t, items in by.items():
            for a in items:
                self.instant(trip, a)

    def speeding(self, trip: dict, rows: list, fixes: list) -> None:
        if not rows:
            return
        lims = Counter()
        for a in rows:
            m = _meta(a)
            lim = m.get("limit_kmh") or (m.get("episode") or {}).get("limit") or _num(r"limit (\d+(?:\.\d+)?) km/h", a.get("detail"))
            if lim:
                lims[float(lim)] += 1
        limit = lims.most_common(1)[0][0] if lims else 80.0
        src = next((_meta(a).get("limit_source") for a in rows if _meta(a).get("limit_source")), None)
        if not src:
            named = any("rule '" in (a.get("detail") or "") and "Edit Logs" not in (a.get("detail") or "") for a in rows)
            src = "org" if named else ("default" if limit == 80.0 else "org")
        eps = episodes.speeding_episodes(fixes, lambda _p: limit) if fixes else []
        self._episodes(trip, rows, eps, "speeding", lambda ep: tx.speeding(ep, src, False),
                       dict(limit_value=limit, limit_source=src))

    def off_route(self, trip: dict, rows: list, fixes: list) -> None:
        if not rows:
            return
        lims = Counter()
        dur = 0.0
        for a in rows:
            m = _meta(a)
            lim = m.get("limit_m") or _num(r"limit (\d+(?:\.\d+)?) m", a.get("detail"))
            if lim:
                lims[float(lim)] += 1
            dur = max(dur, float(m.get("duration_limit_s") or _num(r"m / (\d+(?:\.\d+)?) s", a.get("detail")) or 0))
        limit = lims.most_common(1)[0][0] if lims else 300.0
        eps: list = []
        basis = "route line"
        if fixes and trip.get("route_id"):
            try:
                from routers.trips import _line_distance, _nearest_stop_m
                rr = supabase.table("routes").select("geometry").eq("id", trip["route_id"]).limit(1).execute().data
                coords = gps_filter.route_line_coords(rr[0].get("geometry")) if rr else None
                stops = supabase.table("route_stops").select("lat, lng").eq("route_id", trip["route_id"]).execute().data or []
                line = _line_distance(trip["route_id"], coords) if coords else None
                basis = "route line" if line is not None else "nearest stop"

                def dist(p):
                    d = line(p["lat"], p["lng"]) if line is not None else None
                    return d if d is not None else (_nearest_stop_m(p["lat"], p["lng"], stops) if stops else None)
                eps = episodes.off_route_episodes(fixes, dist, limit, dur)
            except Exception as exc:
                print(f"  off_route recompute failed for {trip['id'][:8]}: {exc}", file=sys.stderr)
        self._episodes(trip, rows, eps, "off_route", lambda ep: tx.off_route(ep, basis, False),
                       dict(limit_value=limit, limit_source=_meta(rows[0]).get("limit_source") or "org"),
                       metrics={"basis": basis, "duration_limit_s": dur})

    def _episodes(self, trip, rows, eps, type_, msg, extra, metrics=None) -> None:
        pad = timedelta(seconds=MATCH_PAD_S)
        left = list(rows)
        for ep in eps:
            mine = [a for a in left if ep["start"] - pad <= P(a["occurred_at"]) <= ep["end"] + pad]
            if not mine:
                continue
            left = [a for a in left if a not in mine]
            ep["closed"] = True
            samples = ep.get("samples") or []
            m = {"points": ep.get("points"), "peak_sustained": ee.peak_sustained(type_, samples), "converted_rows": len(mine),
                 **(metrics or {})}
            if type_ == "speeding":
                m["peak_pct"] = round((float(ep["peak"]) - float(ep["limit"])) / float(ep["limit"]) * 100.0, 1)
                m["time_over_s"] = ee.time_at_or_above(type_, samples)
            if type_ in ee.GRADED:
                m["rules_v"] = ee.RULES_VERSION
                m["at_yellow_s"] = ee.time_at_yellow_s(type_, ee.org_rules(trip.get("org_id")), samples)
            self.record(mine, f"{type_}_episode_rebuilt", trip, type_, start=ep["start"], end=ep["end"], samples=samples,
                        peak=(round(float(ep["peak"]), 1), ep["peak_at"], ep.get("peak_lat"), ep.get("peak_lng")),
                        lat=ep.get("start_lat"), lng=ep.get("start_lng"), end_lat=ep.get("end_lat"), end_lng=ep.get("end_lng"),
                        metrics=m, messages=msg(ep), last_seen=ep["end"], **extra)
        for a in left:  # no recomputed episode holds it (a blip, or the fixes are gone): as it is
            ep = (_meta(a).get("episode") or {})
            if type_ == "speeding" and not ep:
                # A brief reading (under 10 s) does not count — so it is not shown either.
                # The raw alerts row stays, and the ledger says why it has no event.
                self.emit([a], "speeding_brief_not_counted", None, note="brief reading under 10 s: not an event")
                continue
            t = P(ep.get("start") or a["occurred_at"])
            end = P(ep.get("end")) if ep.get("end") else t
            v = _num(r"(\d+(?:\.\d+)?) km/h exceeded", a.get("detail")) if type_ == "speeding" else _num(r"by (\d+(?:\.\d+)?) m", a.get("detail"))
            value = None
            if type_ == "speeding" and v and extra.get("limit_value"):
                value = v - extra["limit_value"]
            elif type_ == "off_route":
                value = v
            msgs = (_meta(a).get("message_en") or a.get("detail"), _meta(a).get("message_ar") or a.get("detail"))
            if type_ == "speeding" and v and not ep:
                msgs = _brief_speed(v, extra.get("limit_value") or 80.0, extra.get("limit_source"))
            self.record([a], f"{type_}_row_as_is", trip, type_, start=t, end=end, value=value, value_at=t,
                        peak=(ep.get("peak") or v, t, a.get("lat"), a.get("lng")) if (ep.get("peak") or v) else None,
                        lat=a.get("lat"), lng=a.get("lng"), metrics={"converted_rows": 1, "brief": not ep, **(metrics or {})},
                        messages=msgs, **extra)

    def connections(self, trip: dict, lost: list, restored: list, offline: list) -> None:
        lost = sorted(lost, key=lambda a: P(a["occurred_at"]))
        restored = sorted(restored, key=lambda a: P(a["occurred_at"]))
        used = set()
        groups = []
        for i, a in enumerate(lost):
            t = P(a["occurred_at"])
            nxt = P(lost[i + 1]["occurred_at"]) if i + 1 < len(lost) else None
            back = next((r for r in restored if r["id"] not in used and P(r["occurred_at"]) >= t and (nxt is None or P(r["occurred_at"]) <= nxt)), None)
            if back:
                used.add(back["id"])
            groups.append((a, back))
        for r in restored:  # a "restored" whose "lost" row is gone: the loss started gap minutes earlier
            if r["id"] not in used:
                gap = float(_meta(r).get("gap_min") or 0)
                groups.append((None, r))
        for a, back in groups:
            rows = [x for x in (a, back) if x]
            if a is not None:
                start = P(a["occurred_at"])
                ma = _meta(a)
            else:
                ma = {}
                start = P(back["occurred_at"]) - timedelta(minutes=float(_meta(back).get("gap_min") or 0))
            mb = _meta(back) if back else {}
            end = P(back["occurred_at"]) if back else (P(ma.get("gps_gap_until")) if ma.get("gps_gap_until") else None)
            not_restored = back is None
            if end is None:
                end = P(trip.get("ended_at")) if trip.get("ended_at") else start
            mine_off = [o for o in offline if start - timedelta(minutes=2) <= P(o["occurred_at"]) <= end]
            offline = [o for o in offline if o not in mine_off]
            rows += mine_off
            m = {"place": ma.get("place"), "app_alive": bool(ma.get("app_alive")), "gps_off": bool(ma.get("gps_lost")),
                 "no_fix_yet": bool(ma.get("no_fix_yet")), "buffered": int(mb.get("buffered") or 0),
                 "not_restored": not_restored, "converted_rows": len(rows)}
            if trip.get("id"):
                gap = ee.recorded_gap_s(trip["id"], start, end)
                if gap is not None:
                    m["data_gap_s"] = gap
                m["buffered"] = max(m["buffered"], ee.recorded_points(trip["id"], start, end))
            en, ar = tx.connection_lost(start, end, (end - start).total_seconds(), ongoing=False, place=m["place"],
                                        buffered=m["buffered"], app_alive=m["app_alive"], gps_off=m["gps_off"],
                                        no_fix_yet=m["no_fix_yet"], not_restored=not_restored,
                                        data_gap_s=m.get("data_gap_s"))
            src = a or back
            self.record(rows, "connection_lost_restored_merged" if (a and back) else "connection_single_row", trip, "connection_lost",
                        start=start, end=end, lat=src.get("lat"), lng=src.get("lng"), metrics=m, messages=(en, ar))
        for o in offline:
            start = P(o["occurred_at"])
            gap = _num(r"No GPS data for (\d+(?:\.\d+)?) min", o.get("detail")) or 0
            end = start + timedelta(minutes=gap)
            en, ar = tx.offline(start, end, (end - start).total_seconds())
            self.record([o], "offline_gap", trip, "offline", start=start, end=end, lat=o.get("lat"), lng=o.get("lng"),
                        metrics={"data_gap_s": gap * 60, "converted_rows": 1}, messages=(en, ar))

    def long_stop(self, trip: dict, a: dict, fixes: list) -> None:
        from routers.trips import LONG_STOP_JITTER_M, LONG_STOP_MOVING_MPS
        start = P(a["occurred_at"])
        end = start
        for p in fixes:
            if p["recorded_dt"] < start:
                continue
            moving = p.get("speed") is not None and float(p["speed"]) >= LONG_STOP_MOVING_MPS
            far = a.get("lat") is not None and gps_filter.haversine_m(a["lat"], a["lng"], p["lat"], p["lng"]) > LONG_STOP_JITTER_M
            if moving or far:
                break
            end = p["recorded_dt"]
        if end == start:
            end = start + timedelta(minutes=_num(r"stationary for (\d+(?:\.\d+)?) min", a.get("detail")) or 0)
        near = _num(r"\((\d+(?:\.\d+)?) m from the nearest stop", a.get("detail"))
        en, ar = tx.long_stop((end - start).total_seconds(), near, False)
        self.record([a], "long_stop_end_from_fixes", trip, "long_stop", start=start, end=end, lat=a.get("lat"), lng=a.get("lng"),
                    metrics={"near_m": near, "converted_rows": 1}, messages=(en, ar))

    def short_stop(self, trip: dict, a: dict, fixes: list) -> None:
        """The old geofence rule logged a drive-through as "Stopped 0.0 min at X"
        (Task 1). A dwell under 15 s is converted to what the system says today:
        did not stop at X, with the speed it passed at (from the fixes)."""
        x = _num(r"Stopped (\d+(?:\.\d+)?) min", a.get("detail"))
        n = _num(r"required (\d+(?:\.\d+)?) min", a.get("detail"))
        place = re.search(r" min at (.+?), required", a.get("detail") or "")
        if x is None or x * 60 >= 15 or not n or not place:
            return self.instant(trip, a)
        t = P(a["occurred_at"])
        # The live rule's "fastest while passing": fixes within the pass radius (150 m) of the stop.
        near = [p for p in fixes if abs((p["recorded_dt"] - t).total_seconds()) <= 180 and p.get("speed") is not None
                and a.get("lat") is not None and gps_filter.haversine_m(a["lat"], a["lng"], p["lat"], p["lng"]) <= 150]
        top = max((float(p["speed"]) * 3.6 for p in near), default=None)
        from alert_text import stop_missed_messages
        en, ar = stop_missed_messages(place.group(1), n, top)
        self.record([a], "short_stop_zero_dwell_is_missed_stop", trip, "stop_missed", start=t, end=t,
                    key=f"stop_missed:{trip.get('id')}:{a['id']}", match="key", lat=a.get("lat"), lng=a.get("lng"),
                    value=float(top or 0.0), value_at=t, snapshot=False, messages=(en, ar),
                    metrics={"max_speed_kmh": round(top, 1) if top is not None else None, "required_s": n * 60,
                             "old_detail": a.get("detail"), "converted_rows": 1})

    def gps_lost(self, trip: dict, a: dict, fixes: list) -> None:
        start = P(_meta(a).get("since") or a["occurred_at"])
        nxt = next((p["recorded_dt"] for p in fixes if p["recorded_dt"] > start), None)
        end = nxt or (P(trip.get("ended_at")) if trip.get("ended_at") else start)
        en, ar = tx.gps_lost(start, end, (end - start).total_seconds(), False)
        self.record([a], "gps_lost_end_from_fixes", trip, "gps_lost", start=start, end=end, metrics={"converted_rows": 1},
                    messages=(en, ar))

    def wrong_way(self, trip: dict, rows: list) -> None:
        rows = sorted(rows, key=lambda a: P(a["occurred_at"]))
        groups: list = []
        for a in rows:
            if groups and (P(a["occurred_at"]) - P(groups[-1][-1]["occurred_at"])).total_seconds() <= ee.WRONG_WAY_MERGE_S:
                groups[-1].append(a)
            else:
                groups.append([a])
        for g in groups:
            start, end = P(g[0]["occurred_at"]), P(g[-1]["occurred_at"])
            back = max((float(_meta(a).get("back_m") or 0) for a in g), default=0.0) or None
            en, ar = tx.wrong_way(None, start, end, back, False)
            self.record(g, "wrong_way_grouped", trip, "wrong_way", start=start, end=end, value=back or 0.0, value_at=start,
                        lat=g[0].get("lat"), lng=g[0].get("lng"), metrics={"back_m": back, "detections": len(g)},
                        messages=(en, ar))

    def instant(self, trip: dict, a: dict) -> None:
        t = P(a["occurred_at"])
        m = _meta(a)
        en, ar = m.get("message_en") or a.get("detail"), m.get("message_ar")
        if not ar:
            from alert_text import alert_message_ar
            ar = alert_message_ar(a["type"], a.get("detail")) or a.get("detail")
        type_ = a["type"]
        kw: dict = {}
        if type_ == "short_stop":
            x = _num(r"Stopped (\d+(?:\.\d+)?) min", a.get("detail"))
            n = _num(r"required (\d+(?:\.\d+)?) min", a.get("detail"))
            if x is not None and n:
                kw["value"] = max(0.0, (n - x) / n * 100.0)
            key = f"short_stop:{trip.get('id')}:{m.get('stop_id') or a['id']}:{t.isoformat()}"
        elif type_ == "stop_missed":
            kw["value"] = float(m.get("max_speed_kmh") or 0.0)
            key = f"stop_missed:{trip.get('id')}:{m.get('stop_id') or a['id']}"
        elif type_ == "trip_ended":
            kw["fixed"] = ee.END_REASON_LEVEL.get(m.get("reason") or "", "green")
            key = f"trip_ended:{trip.get('id')}"
        elif type_ == "trip_started":
            key = f"trip_started:{trip.get('id')}"
        else:
            key = f"{type_}:{trip.get('id')}:{a['id']}"
        self.record([a], f"{type_}_instant", trip, type_, start=t, end=t, key=key, match="key", lat=a.get("lat"),
                    lng=a.get("lng"), value_at=t, metrics={k: v for k, v in m.items() if k not in ("message_en", "message_ar")},
                    messages=(en, ar), snapshot=False, **kw)

    # -- trip-less: late starts -------------------------------------------------
    def not_started(self, rows: list) -> None:
        groups = defaultdict(list)
        for a in rows:
            m = _meta(a)
            local = P(a["occurred_at"]).astimezone(tx.CAIRO).date().isoformat()
            groups[(m.get("assignment_id") or a["id"], local)].append(a)
        for (aid, day), g in groups.items():
            m0 = next((_meta(a) for a in g if _meta(a).get("event") != "moved_without_start"), _meta(g[0]))
            due = P(m0.get("due_at")) if m0.get("due_at") else P(g[0]["occurred_at"])
            asg = {}
            try:
                asg = (supabase.table("assignments").select("id, org_id, driver_id, route_id, vehicle_id").eq("id", aid)
                       .limit(1).execute().data or [{}])[0]
            except Exception:
                pass
            started = None
            try:
                day_start = datetime.fromisoformat(day).replace(tzinfo=tx.CAIRO).astimezone(timezone.utc)
                t = (supabase.table("trips").select("id, started_at").eq("assignment_id", aid)
                     .gte("started_at", day_start.isoformat()).lt("started_at", (day_start + timedelta(days=1)).isoformat())
                     .order("started_at").limit(1).execute().data)
                started = t[0] if t else None
            except Exception:
                pass
            moved = next((a for a in g if _meta(a).get("event") == "moved_without_start"), None)
            end = P(started["started_at"]) if started else due + timedelta(hours=3)
            route = None
            if m0.get("route_id"):
                try:
                    route = (supabase.table("routes").select("name").eq("id", m0["route_id"]).limit(1).execute().data or [{}])[0].get("name")
                except Exception:
                    pass
            late = (end - due).total_seconds()
            en, ar = tx.trip_not_started(route, due, late, ongoing=False, started_at=P(started["started_at"]) if started else None,
                                         moved_from=_meta(moved).get("stop_name") if moved else None,
                                         moved_at=P(moved["occurred_at"]) if moved else None)
            ctx = {"org_id": g[0]["org_id"], "trip_id": started["id"] if started else None, "driver_id": g[0].get("driver_id"),
                   "vehicle_id": asg.get("vehicle_id"), "route_id": m0.get("route_id") or asg.get("route_id"),
                   "assignment_id": aid if asg else None}
            forced = {"red": {"at": P(moved["occurred_at"]), "by": "moved", "lat": None, "lng": None}} if moved else None
            self.record(g, "trip_not_started_per_assignment_day", {}, "trip_not_started", start=due, end=end,
                        key=f"trip_not_started:{aid}:{day}", match="key", ctx=ctx, forced=forced, snapshot=False,
                        metrics={"assignment_id": aid, "due_at": due.isoformat(), "late_s": round(late, 1), "route_name": route,
                                 "started_at": started["started_at"] if started else None, "never_started": not started,
                                 "converted_rows": len(g)}, messages=(en, ar))


def rebuild(org_id: Optional[str] = None) -> int:
    """Remove the CONVERTED events and their ledger rows (derived data only —
    live events and the original alerts rows are never touched)."""
    eq = {"source": "converted", **({"org_id": org_id} if org_id else {})}
    ids = [r["id"] for r in _all(ee.TABLE, "id", **eq)]
    for i in range(0, len(ids), 100):
        supabase.table("alert_event_conversions").delete().in_("event_id", ids[i:i + 100]).execute()
        supabase.table(ee.TABLE).delete().in_("id", ids[i:i + 100]).eq("source", "converted").execute()
    return len(ids)


def run(*, dry_run: bool = False, org_id: Optional[str] = None) -> dict:
    run_id = datetime.now(timezone.utc).strftime("conv-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]
    if not ee.available():
        raise SystemExit("alert_events is missing — apply migration 057 first")
    alerts = _all("alerts", "id, org_id, trip_id, driver_id, type, lat, lng, detail, occurred_at, is_read, meta",
                  **({"org_id": org_id} if org_id else {}))
    done = {r["alert_id"] for r in _all("alert_event_conversions", "alert_id", order="alert_id")}
    covered: dict = {}
    for ev in _all(ee.TABLE, "id, alert_ids, source"):
        for aid in ev.get("alert_ids") or []:
            covered[aid] = ev["id"]
    conv = Converter(dry_run, run_id)
    todo = [a for a in alerts if a["id"] not in done]
    live = [a for a in todo if a["id"] in covered]
    conv.ledger += [{"alert_id": a["id"], "event_id": covered[a["id"]], "org_id": a["org_id"], "rule": "already_in_live_event",
                     "run_id": run_id, "note": None} for a in live]
    conv.counts["already_in_live_event"] += len(live)
    todo = [a for a in todo if a["id"] not in covered]
    by_trip = defaultdict(list)
    tripless = []
    for a in todo:
        (by_trip[a["trip_id"]] if a.get("trip_id") else tripless).append(a)
    trips = {}
    ids = list(by_trip)
    for i in range(0, len(ids), 100):
        for t in supabase.table("trips").select("id, org_id, driver_id, vehicle_id, route_id, assignment_id, started_at, ended_at, status") \
                .in_("id", ids[i:i + 100]).execute().data or []:
            trips[t["id"]] = t
    for tid, rows in by_trip.items():
        trip = trips.get(tid) or {"id": tid, "org_id": rows[0]["org_id"], "driver_id": rows[0].get("driver_id")}
        try:
            conv.trip(trip, rows)
        except Exception as exc:
            print(f"trip {tid[:8]} failed: {exc}", file=sys.stderr)
    nots = [a for a in tripless if a["type"] == "trip_not_started"]
    conv.not_started(nots)
    for a in tripless:
        if a["type"] != "trip_not_started":
            conv.instant({"id": None, "org_id": a["org_id"], "driver_id": a.get("driver_id")}, a)
    # ledger: every original row -> its event (or why not)
    mapped = {r["alert_id"] for r in conv.ledger}
    missing = [a["id"] for a in todo if a["id"] not in mapped]
    if not dry_run and conv.ledger:
        for i in range(0, len(conv.ledger), 200):
            supabase.table("alert_event_conversions").upsert(conv.ledger[i:i + 200], on_conflict="alert_id",
                                                             ignore_duplicates=True).execute()
    sev = Counter(e.get("severity") for e in conv.events if e)
    return {"run_id": run_id, "dry_run": dry_run, "alerts_total": len(alerts), "already_converted": len(done),
            "converted_now": len(conv.ledger), "unmapped": missing, "events_written": len([e for e in conv.events if e and not e.get("failed")]),
            "failed": len([e for e in conv.events if e.get("failed")]), "by_rule": dict(conv.counts),
            "events_by_type": dict(Counter(e.get("type") for e in conv.events)), "events_by_severity": dict(sev)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--org")
    ap.add_argument("--rebuild", action="store_true")
    a = ap.parse_args()
    if a.rebuild and not a.dry_run:
        print(f"removed {rebuild(a.org)} converted events (and their ledger rows)")
    print(json.dumps(run(dry_run=a.dry_run, org_id=a.org), indent=1, ensure_ascii=False, default=str))
