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
| Design doc | done (+ §8 changes made while building) |
| Backend | done: driver_scoring.py (rules), driver_scoring_text.py (sentences), driver_scoring_runtime.py (DB, sweeper hook), routers/scoring.py (10 paths, 133 -> 143), migration 055, core feature `driver_evaluation`, Overview top-driver score |
| Tests (backend) | 239 + new pass; test_driver_scoring (rules + backtest checks), test_scoring_api (real FastAPI on the in-memory DB) |
| Backtest | 10/10 checks PASS (tests/scoring_backtest.py) |
| Real replay | qa/replay_scoring.py READ-ONLY (qa/out/scoring_replay.json) |
| Dashboard | done: /manager/evaluation (+ person, report, settings, how), Today/Overview highlight, Trip debug section, Performance merged as the School "Trip log" tab, tsc clean |
| App | done: 1.6.0+8, lib/evaluation/my_evaluation_screen.dart, Profile -> تقييمي, tests + screenshot suite |
| Screenshots | C:/Users/ibrah/RouteMind_DEMO/screens_scoring (dash_*, app_*, weekly_report_{ar,en}.pdf) from qa/scoring_demo_server.py |
| Ship | in progress |

## Facts found
- Production: 44 trips (acme 16, school-test 16, engy 7, qa-longrun-uni 5); fixes every 5-10 s; device speed
  readings of 150-396 km/h exist on old-build real trips -> speeding must be confirmed by positions.
- School: trips.driver_id = supervisor; the bus driver is assignments.bus_driver_id (no app account).
- trips.score column exists (unused, null everywhere); dashboard Overview "top driver" had a score placeholder.
- No email sender exists (report_schedules stored, never sent).
- trip_events purge after 30 days -> per-trip measures are extracted once and stored.

## Gotchas this session
- Bash heredocs with apostrophes break: write JSON/scripts with the Write tool (scratchpad add_dict.py + json).
- Demo data must be shifted in Cairo WALL-CLOCK time: the simulated weeks cross the end of Egyptian DST (30 Oct);
  shifting UTC instants moved September trips by an hour and made the timetable look broken.
- Next dev compiles a route on first visit: the CDP screenshot of a never-visited route can come out blank -> retake.
- qa_ names are excluded by the cleaning rule: API tests on the in-memory DB rename the shared qa_ fixtures.
- Local tools: demo backend `qa/scoring_demo_server.py 8768`, dashboard `NEXT_PUBLIC_API_URL=http://127.0.0.1:8768
  npx next dev -p 3011`, session seed `fleet-dashboard/public/_qa/ev_seed.html` (git-excluded), CDP script
  scratchpad cdp_shots.py (name ending `_pdf` = Page.printToPDF).
