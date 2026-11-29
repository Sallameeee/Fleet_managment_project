# One stop logic for the driver app and the server (2026-11-28)

Before this change there were three stop logics: the driver app's own (tracking
isolate, `evaluate()`), the server's geofence/alert detection
(`routers/trips.py _process_pings`), and the shared progression added on
`fix/real-world-tracking` (`stop_progress.py` + `shared/dart`). They are now ONE
progression used by both sides, plus the server's alerts, which are unchanged.

- Server: `fleet-management/stop_progress.py` (rule), `progress_runtime.py` (state, visits, events).
- App: `RouteMind-app/lib/tracking_core/stop_progress.dart` (vendored copy of
  `shared/dart`, byte-identical, checked by a test), `lib/tracking_core/stop_tracker.dart`
  (the app's view: phase, countdown, missed stops, persistence, reconcile).
- Parity: the same 18 golden vectors (`shared/dart/test/vectors.json`) run in
  Python, in `shared/dart`, and in the app's `flutter test`.

## Every scenario, and where it lives now

| Scenario | Before (who) | Now | Kept / changed / removed and why |
|---|---|---|---|
| Bus at a stop (arrived) | App: within 50 m → arrived at once. Server geofence: within 75 m → `stop_events` arrival | Shared: within the org's arrive radius (default 60 m, org setting `log_settings.stop_progress.arrive_radius_m`) **and** stopped (≤ 1.5 m/s or 20 s inside) → VISITED | CHANGED. "Arrived" no longer fires for a bus that drives straight through; that sent parents "bus arrived" for a stop the bus never served. Geofence `stop_events` KEPT unchanged (it feeds the short-stop alert). |
| Bus left, heading to the next stop | App: wait timer ended **or** 70 m away → pointer moves | Shared: exit hysteresis (radius + 40 m on 2 consecutive fixes) moves the pointer; the dwell timer is the driver's cue only (`waitingOver`, "time to leave") | CHANGED. A bus still parked at X must not tell parents "heading to Y". The hysteresis absorbs GPS drift at the stop (no flip-flop). |
| Planned waiting time per stop (dwell_minutes) | App: countdown in the notification + screens | Same countdown (`arrivedAtMs`, `dwellSec`, notification "At X · mm:ss left"), `waitingOver` once per stop | KEPT. |
| Drove past a stop without stopping | App: only noticed when a LATER stop was reached → "skipped" | Shared: closest approach on the segment between fixes (no jump-over at 100 km/h); ≤ 150 m → PASSED, else SKIPPED; also moving-away detection | CHANGED (stronger). PASSED and SKIPPED both show as "missed" in the app (`skippedIndices`), PASSED is listed separately (`passedIndices`). |
| GPS didn't sample the middle stops (gap, tunnel, app killed) | App: forward scan to ANY later stop within 50 m | Shared: lookahead 2 + **GPS-gap jump** (new in the shared rule): after > 60 s without a fix during which the bus moved ≥ 150 m, reappearing within the radius of ANY later stop jumps there; the stops in between are closed by what was seen (usually skipped) | KEPT from the app, MERGED into the shared rule. Guarded (gap + real movement) so a depot that is also the last stop, or a loop route, cannot steal the pointer (vectors `gps_gap_far_stop`, `depot_loop_no_jump`). Without it the shared rule left the gap stops "passed" by a stale closest-approach. |
| Driver stopped on the other side of the road / pin misplaced (campus gate) | Nobody | Shared near-stop wait: stood ≥ 60 s within 300 m → VISITED "arrived near X" | NEW (kept from fix/real-world-tracking; seen on the real MSA University stop at 174 m). |
| Deviating from the stop list (out of order, doubling back) | App: never looks back. Server: `off_route` alert vs. route line | Shared: never moves the pointer back; a decided stop is only ever UPGRADED (skipped → passed → visited) when the bus really comes back; `off_route` alert unchanged | KEPT both; upgrade is new. |
| Off route, long stop away from a stop, speeding, offline gap, short stop | Server alerts | Unchanged | KEPT (not touched). |
| Stops very close together | App: nearest of the in-radius stops | Shared: "reached the next stop right after it" | KEPT (equivalent). |
| Plausibility of a fix for the live marker | App `SpikeGate` 120 km/h, no accuracy allowance | Shared `GpsGate` (= server `gps_filter`): 160 km/h + accuracy allowance, re-anchor after 3 | CHANGED: the old gate rejected 21 REAL fixes on one real Mahalla → Cairo trip. The gate never decides what is uploaded any more. |
| Progress survives a kill / reboot | App: `{nextIndex, phase, arrivedAtMs}` in secure storage (UI isolate) | Full progression state in SQLite (`kv` table, tracking isolate); old saved format still seeds the pointer | CHANGED (stronger). |
| App and server disagree | Each its own | The server runs the same rule on every fix it receives (including late-flushed backlog); the app adopts the server's state when the server is ahead (`/pings` response `progress`, `GET /trips/{id}/progress` at start). Never backwards, statuses only upgrade. | NEW. |
| Visit records (`stop_visits`) | App POST arrival/departure/skipped (overwrote anything) | Server writes its own decisions; app reports carry `status` + `closest_m`; neither side can DOWNGRADE (visited > passed > skipped); same verdict keeps the first arrival time | CHANGED: an old APK's "skipped" could overwrite a real visit. |
| Parents' "bus arrived" (school) | Only from the app's POST (lost when offline / killed / old APK) | Also fired when the SERVER decides VISITED; deduped per trip + child | CHANGED (stronger). Passed/skipped never notify. |

Nothing that worked before was removed: the geofence events, all alerts, the
dwell countdown, forward-only progress, skip detection and resume-after-kill all
still exist; each changed behaviour above is stricter or more robust, with the
reason given.
