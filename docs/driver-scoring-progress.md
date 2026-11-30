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
| Tests before merge | backend 239 OK; scenarios 42/42; Dart parity 166/166; dashboard tsc clean + next build OK; flutter test 464 pass / 32 skipped (render-only) |
| Migration 055 | APPLIED to prod 2026-11-30 ~09:50 UTC: dry run -> apply -> apply again; real-data fingerprint (trips, pings, stop visits, profiles, orgs, alerts, assignments, routes, stops) identical before / after / after backfill / after cleanup |
| Merge + deploy | Fleet main 9394880 (then 1df4dcd, qa script only); Railway GET / commit 1df4dcd, sweeper running, 143 paths; Vercel Production success; CI (backend image + parity) success. RouteMind-app main 9197140 (1.6.0+8) |
| Backfill | 44 finished trips measured (rt.backfill, writes only to the new tables); nobody rated yet in production (too few real trips in the last 8 weeks) |
| Live check | qa/smoke.py 13/13 PASS; qa/scoring_live_check.py 13/13 PASS (a qa_ trip measured by the sweeper in ~140 s and excluded as qa_account; admin, driver and School separation) |
| APK | C:/Users/ibrah/RouteMind_DEMO/RouteMind_Fleet_Driver_v1.6.0+8_release.apk (120.4 MB, sha256 804ecba5...6e09, versionCode 8 / 1.6.0, release key 7B82...A00D, API = Railway prod; libapp contains /scoring/me) |
| Release | 1.6.0 build 8 PUBLISHED optional (release 58860e68, 4 parts, signer match); qa_ super admin permissions restored to view_all |
| Cleanup | session8 ledger -> .cleaned: trip 1928024c (+children, its evaluation row cascaded), 4 assignments, 2 routes, 4 buses, 2 students, 10 qa_ users; qa org settings restored; no qa_ evaluation rows; public/_qa seed removed; local servers stopped |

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
