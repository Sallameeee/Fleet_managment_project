# Automatic trip start/end + "Today" screen — progress log

Started 2026-11-29 (owner brief: finish, merge, deploy, report; no questions). Branch
`feat/today-and-autotrip` in BOTH repos (Fleet from main cdeccac, RouteMind-app from main e93c033).
Build recipe / machine gotchas: docs/tracking-fix-progress.md + docs/readiness-and-updates-progress.md.

## Design decisions
- **Authority split.** Auto-END is decided by the SERVER (it already runs the shared stop progression on
  every fix): after each ping batch and in the 30 s sweeper. The app only shows "تم إنهاء الرحلة تلقائيًا"
  when it learns the trip ended (`end_reason = auto_completed` in /pings, /heartbeat, /status).
  Auto-START / "moved without starting" is decided by the APP (no trip exists yet, so the server has no
  fixes): a short location check runs only inside the window around the scheduled start.
- **Shared stop progression for both.** The app's departure watch feeds the window's fixes through the
  vendored `stepProgress` (stop 1 visited-then-departed, or passed); after an auto-start those same fixes are
  uploaded as the trip's first pings and `started_at` is set to the first of them, so the server's own
  progression credits stop 1 instead of calling it skipped (scenario D2).
- **Settings** live in `organizations.log_settings.auto_trip` (jsonb, no column needed), every number clamped
  (`auto_trip.BOUNDS`). Auto-start OFF by default; reminders and auto-end ON (end after 5 min at the last stop).
- **Loop routes** (last stop within 2 x arrive radius of the first): the last-stop rule needs the pointer AT the
  last stop (every earlier stop decided) AND at least one middle stop visited or passed — standing at the depot
  at the start can never end the trip.
- **Several assignments a day**: every reminder / watch / auto-start carries its assignment id; the server checks
  the window against THAT assignment, refuses when the driver already has an active trip (044 + 409), and the
  app's Home now shows the next assignment that has not been run (it used to show only the first of the day).
- Migration 052: `trips.start_mode` (manual | auto) + `auto_completed` in the end_reason check.
- "Moved without starting" reports become a `trip_not_started` alert row (meta.event = moved_without_start;
  existing enum value, so no enum change) → Logs + the Today screen sentence.

## Status
| Step | State |
|---|---|
| Read docs, pull both repos | done (both up to date) |
| Backend | done: auto_trip.py (rules + glue), today_logic.py, routers/today.py, POST /trips/departure-notice, start_mode=auto validation, auto-end in post_pings + sweeper, /log-settings/auto-trip, end_reason in /pings /heartbeat /status. Paths 126 → 129 |
| Tests (backend) | 167 pass (new: test_auto_trip 22, test_today_logic 21, test_auto_trip_api 13 through the real FastAPI app on the in-memory DB) |
| Dashboard | done: /manager/today (landing page after org login + impersonation; nav "Today" first, old Dashboard renamed "Overview"), Automatic trips section in Settings → Tracking; tsc clean |
| App | done (RouteMind-app feat/today-and-autotrip): TripReminders.kt (exact alarms, Start trip action, boot re-arm), lib/trip_reminders.dart, departure watch (lib/tracking_core/departure_watch.dart on the vendored stepProgress), auto-start in the tracking isolate (window fixes uploaded as the trip's first fixes), auto-end notice, Home shows the next unrun assignment. 1.4.0+6. flutter test: 349 pass / 20 skipped; update_test "allow-installs" failed once under full-suite load, passes alone (timing flake on this machine) |
| Migration 052 | APPLIED to prod 2026-11-30 ~00:40 Cairo: dry run → apply → apply again. Checksums of trips / location_pings / stop_visits / profiles / organizations / alerts / assignments identical before and after; 44 trips start_mode=manual |
| Deploy | Fleet main 5d10f85: Railway GET / commit 5d10f85c496c, sweeper running; Vercel Production 5d10f85 success; CI (backend image + parity) success; smoke 13/13 PASS (129 paths) |
| Screenshots | C:/Users/ibrah/RouteMind_DEMO/screens_today/today_{ar,en}_{light,dark}_{desktop,mobile}.png from qa/today_demo_server.py (in-memory fictional day, clock frozen 07:50; no production data) |

## Review fixes from the screenshots
- Tone rule (red/amber edge) showed only on the first attention row: the list's divide-* border colour overrode it → own element.
- "٦ / ٤ محطات" ambiguous in RTL → "٤ من ٦ محطات".
- English UI with Arabic data: route name ran into the shift label, "محطة 5" flipped → flex items + <bdi>, server sentences wrap names in FSI/PDI isolates.
- Phone indicator truncated the route on phones → moved under the driver line.
- Departure rule: phones without a speed reading report 0 → a growing distance from stop 1 also counts as moving (+ test).

## Gotchas this session
- Headless Chrome --screenshot hangs on the Next dev HMR socket → CDP script (scratchpad cdp_shots.py, websockets).
- qa_lib defaults to slugs school-test / acme-bus-co: ALWAYS set QA_UNI_SLUG=qa-longrun-uni QA_SCHOOL_SLUG=qa-auth-school (qa/autotrip_e2e.py asserts it).
- PATCH /assignments needs the full body; qa harness sets times with the service role on qa_ rows.
- qa_ fixtures: qa/out/session6_fixtures.json (+ qa org auto_trip settings changed: restore with `qa/autotrip_e2e.py restore`).

## Session 2026-11-30 morning (owner: no emulator — real phone on USB)
- Emulator attempt abandoned (8 GB RAM: system_server died under load). Owner's Redmi 12 (32db220c7d74) used instead.
- Phone safety: no readiness report from any account since 1.3.0 was installed → app was signed out; the QA build
  (lib/main_qa.dart, 8 h signed test token for qa_drv1_u) installed with `install -r` (same key, nothing uninstalled);
  every report after launch came from qa_drv1_u.
- PASS: start reminder fired at the exact minute (06:01:02) "حان موعد رحلة qa_Route u" with «بدء الرحلة»; second
  reminder at +3 min "لم تبدأ رحلة qa_Route u بعد"; tapping «بدء الرحلة» opened the pre-trip readiness check;
  the departure-watch notice "يُستخدم الموقع حتى ٠٦:٣١ فقط للتحقق من بدء رحلة qa_Route u." shows while it runs.
- BUG found + fixed (da68885, then next commit): the watch's location stream died when a screen using the same
  location plugin closed (readiness check), and a naive restart was killed by the late cancel of the old stream
  (one plugin stream per engine). Now: restart after 45 s without a position, and cancel BEFORE re-listening.
- Mock GPS on HyperOS: test providers get dropped (Play services / HyperOS) → qa/emu_route_drive.py re-registers
  them every 4 fixes; with PHONE_SERIAL set it drives the phone instead of the emulator.
- CORRECTION: the location request dropping 2-8 s after each (re)registration was caused by the HARNESS (the
  keep-alive re-added the test providers every 8 s; re-adding replaces the provider and drops its clients). Fixed:
  re-add only when missing. The app changes stay as safeguards (stall restart like the trip's GPS watchdog, cancel
  before re-listen).
- PASS (phone, production, qa_drv1_u, trip 7743c018): automatic start (start_mode=auto, started_at = arrival at
  qa_Stop A 06:45:04, "the bus left qa_Stop A at 6:51 AM and was 403 m away") + notification "بدأت الرحلة تلقائيًا";
  Today API: Running "Next stop: qa_Stop B, in about 1 min."; automatic end at qa_Stop D after 2 min ("The trip
  will end automatically at 6:56 AM if the bus is still there" → ended 6:56, end_reason auto_completed, rule
  at_last_stop); phone notification "تم إنهاء الرحلة تلقائيًا" 18 s later; Home reset.
- Fixed after the device run: speed omitted from the auto-start log when the phone has no speed reading (Fleet
  a6589ec, deployed); a reminder of an assignment whose trip started is cleared on the next sync; Home says
  "لا توجد رحلات أخرى اليوم" when all of today's trips are done (app 083c5ba).
- App main = 083c5ba (fast-forward of feat/today-and-autotrip), pushed. flutter test 351 pass / 20 skipped.
- Cleanup 07:0x: qa org auto_trip settings restored (none), `cleanup_ledger.py --apply` (session6 → .cleaned):
  trip 7743c018 (+children), 4 assignments, 2 routes, 4 buses, 2 students, 10 qa_ users; real-data checksums of
  trips / location_pings / stop_visits / profiles / organizations / alerts / assignments identical to the
  pre-migration baseline. Mock location providers removed from the phone.
- APK: C:/Users/ibrah/RouteMind_DEMO/RouteMind_Fleet_Driver_v1.4.0+6_release.apk (built from app main 083c5ba,
  lib/main.dart; 1.4.0 / versionCode 6; release key 7B82…A00D; sha256 de80dca2…94c6; no QA entry point inside).
- PUBLISHED 1.4.0 build 6 (optional, release e7037c19, 4 parts) through the App releases API (qa/publish_release.py;
  standing qa_ super admin given manage_app_releases for the run, restored to view_all). /app/update: build 5 →
  1.4.0 offered, build 6 → none. A first attempt was refused by the script's own check (signer_status is "match");
  its 4 orphaned upload parts were deleted from the bucket.
- Phone left with the official 1.4.0 (app data cleared: it only held the qa_ session), signed out, no mock providers.

## Final state
| Item | State |
|---|---|
| Fleet main | a6589ec (Railway a6589ec8975c, sweeper running; Vercel production from 5d10f85 onward) |
| RouteMind-app main | 083c5ba |
| Migration 052 | applied |
| App release | 1.4.0+6 published (optional) |
| qa_ data | cleaned; real-data checksums identical to the baseline |
