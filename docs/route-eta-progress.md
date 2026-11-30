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
| Part A route_match.py + stop_progress route mode | DONE 23b3dd8: 48/48 route mode, 42/42 2D, 166/166 Python = Dart vectors |
| Part B/C backend | DONE 638c7d0: eta_learn / eta_predict / eta_metrics / eta_runtime / eta_learning / mapbox_eta / route_runtime, routers/eta.py (paths 129 -> 133), migrations 053 + 054 (NOT applied yet), 210 tests pass |
| Part D backtest | DONE: docs/eta-report.md (blended 75 % -> 91 % within 2 min over 8 weeks; ours beats Mapbox from week 2-3) |
| Dashboard | DONE 72db646 + review fixes: /dashboard/eta-accuracy, Reports line, Trip debug ETA + test switch, History test switch, route quality |
| App | DONE RouteMind-app c5b9c56 (feat/route-eta): 1.5.0+7, flutter test 457 pass / 20 skipped |
| Migrations 053 + 054 | APPLIED to prod 2026-11-30 (dry run, apply, apply again); real-data fingerprints identical (qa/out/checksums_054_*.txt) |
| Mapbox | MAPBOX_TOKEN (existing public pk. token, works server-side) + MAPBOX_MONTHLY_CAP=50000 set on Railway |
| Backfill | 44 trips assessed, 6 learned (acme 5, engy 1), real data unchanged |
| APK | C:/Users/ibrah/RouteMind_DEMO/RouteMind_Fleet_Driver_v1.5.0+7_release.apk, sha256 955765b3..., release key 7B82...A00D |
| Screenshots | C:/Users/ibrah/RouteMind_DEMO/screens_eta (qa/eta_demo_server.py + backtest records; reviewed: chart axis RTL, Arabic percent, Arabic minute agreement, mobile chart fixed) |
| Merge | Fleet main f1921ec (ff), RouteMind-app main c5b9c56 (ff), both pushed |
| Deploy | Railway GET / commit f1921ec3a7f1, sweeper running, 133 paths; Vercel Production f1921ec success; CI (backend image + parity) success |
| Live check (prod, qa_) | qa/eta_live_check.py: 53/53 ping responses with server ETA + Mapbox source + on_route; 16 snapshots, accuracy rows written; 3 Mapbox calls in 6 min. qa/eta_passenger_check.py: student track eta "حوالي 09:43 (بعد حوالي 6 دقائق)" |
| Smoke | 13/13 PASS with session7 fixtures; final run after cleanup 7/7 infra PASS |
| Release | 1.5.0 build 7 PUBLISHED optional (release 8629ac5c, 4 parts, signer match); /app/update: build 6 -> 1.5.0, build 7 -> none |
| Cleanup | session7 ledger -> .cleaned: 2 qa_ trips (+children, ETA rows cascaded), 4 assignments, 2 routes, 4 buses, 2 students, 10 qa_ users; real-data fingerprints identical to the pre-migration baseline; dev servers stopped; _qa/eta_seed.html removed |

## Limits / next
- History layer trusts a stretch from 5 samples: today no real route has that (6 eligible real trips); ETA = live + Mapbox until 1.5.0 trips accumulate.
- Jam length cannot be known from the bus: ETA moves ~3 min into a jam, may overshoot near its end.
- Old app builds (< 1.5.0) do not send the route line / mock flag; the server still decides with the route and serves the ETA to passengers.
- Demo server needs qa/out/eta_backtest_records.json (gitignored): tests/eta_backtest.py --records qa/out/eta_backtest_records.json.

## Gotchas
- Bash heredocs containing apostrophes break in this tool: write patch scripts with the Write tool.
- eta_runtime snapshots only on fresh fixes (<= 90 s old): late backlog is not what anybody saw.
- Mapbox driving-traffic allows max 3 coordinates per request (bus -> next -> next+1).
