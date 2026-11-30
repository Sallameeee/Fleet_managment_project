# Driver evaluation — progress log

Started 2026-11-30. Owner brief: smart, fair driver evaluation (design, backend, dashboard, weekly report, app
screen, settings, backtest, ship). Finish, merge, deploy, report; no questions except new pipelines / paid services.
Branch `feat/driver-scoring` in BOTH repos (Fleet from main 032231c, RouteMind-app from main c5b9c56).
Build recipe / machine gotchas: docs/tracking-fix-progress.md, docs/readiness-and-updates-progress.md,
docs/today-and-autotrip-progress.md, docs/route-eta-progress.md.

Design: docs/driver-scoring-design.md. Report: docs/driver-scoring-report.md.

## Status
| Step | State |
|---|---|
| Read docs, pull both repos | done (both up to date) |
| Design doc | done |
| Backend | in progress |
| Backtest | pending |
| Dashboard | pending |
| App | pending |
| Screenshots | pending |
| Ship | pending |

## Facts found
- Production: 44 trips (acme 16, school-test 16, engy 7, qa-longrun-uni 5); fixes every 5–10 s; device speed
  readings of 150–396 km/h exist on old-build real trips -> speeding must be confirmed by positions.
- School: trips.driver_id = supervisor; the bus driver is assignments.bus_driver_id (no app account).
- trips.score column exists (unused, null everywhere); dashboard Overview "top driver" has a score placeholder.
- No email sender exists (report_schedules stored, never sent).
- trip_events purge after 30 days -> per-trip measures are extracted once and stored.
