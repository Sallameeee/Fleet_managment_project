# Route-aware tracking + learning ETA — progress log

Started 2026-11-30. Owner brief: route-aware tracking (Part A), learning ETA (B), accuracy measurement (C),
backtest (D), ship (E). Finish, merge, deploy, report; no questions. Branch `feat/route-eta` in BOTH repos
(Fleet from main e55432d, RouteMind-app from main 083c5ba). Build recipe / machine gotchas:
docs/tracking-fix-progress.md, docs/readiness-and-updates-progress.md, docs/today-and-autotrip-progress.md.

## Design (decided)
- `fleet-management/route_match.py` = `shared/dart/lib/route_match.dart`: prepare(route line, stops) →
  projected polyline, cumulative distance, stop placements (monotonic pass choice so a road used twice
  never puts a stop on the wrong pass), quality good | fair | poor | missing, per-stop "far from the line".
  update(route, rm, fix) → along / offset / on-route / heading (fwd | back | cross) / wrong-way / rejoin.
- stop_progress.step(..., route=None): with a usable route every stop distance becomes a ROUTE distance
  (hypot(along gap, offset)); near rules need the bus ON the line; a first arrival is blocked while the bus
  drives the wrong way or crosses the route (flyover). Revisits stay direction-agnostic (C2/C3 keep working).
  route=None → the old rule, byte-identical (old vectors unchanged).
- App = server: new golden vectors `route_prepare` + `pipeline_route` (all scenarios in route mode).

## Status
| Step | State |
|---|---|
| Read docs, pull both repos | done (both up to date) |
| Part A route_match.py + stop_progress route mode | in progress |
