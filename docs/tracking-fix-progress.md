# Real-world tracking fix — progress log

# Session 3 (2026-11-29 ~05:10–06:15 UTC) — Part 5 merged, deployed, APK 1.2.0+3

| Step | State |
|---|---|
| Pull | Fleet up to date; RouteMind-app up to date. App remote = `https://Sallameeee@github.com/...`: fetch/push only via the default Git Credential Manager (stored Sallameeee login) with `GIT_TERMINAL_PROMPT=0 GCM_INTERACTIVE=never`; the `gh` helper is ibrahim212-wq, which cannot see RouteMind-app ("Repository not found"). Fleet push still via the `gh` helper. |
| App Part 5 | Worktree (old session scratchpad) `.../3041d8e3.../scratchpad/app-p5`. `flutter test` first run: 3 stop_tracker failures + 8 screenshot failures. stop_tracker: the test parked on EXACTLY identical coordinates = stale/stuck fix to the new shared rule; helper now jitters 1 m like a real receiver + new test "phone repeats one position while parked → credited on resume". Screenshots: render-only suite, PNGs gitignored → now skipped unless `--update-goldens` (verified: 8/8 render with the flag). Version 1.2.0+3 (pubspec + kAppVersion/kAppBuild). Result: 288 pass, 8 skipped; analyze: infos only. Commit ce7f65a. NOTE: `analysis_options.yaml` in that worktree was modified by something else during the run (analyzer exclude build/android/ios) — not committed. |
| Tests before merge | backend 91 OK; Dart parity 60/60; scenarios 42/42; dashboard `tsc` clean + `next build` OK; flutter test 288/0 (8 skipped). |
| Merge | Fleet main fast-forwarded → **f136baa** (pushed). RouteMind-app main fast-forwarded → **ce7f65a** (pushed). Both feat branches pushed too. |
| Migration 050 | Applied to prod 05:4x UTC: dry run (rolled back) → apply → apply again (idempotent). alert_type now has gps_lost, trip_not_started. Row checksums of alerts / trips / location_pings / stop_visits / profiles / organizations identical before, after, and after cleanup. |
| Deploy | Railway auto-deployed f136baa (deployment 1a6643e2, SUCCESS) via the native trigger; GitHub CI (backend image + parity) success. Vercel Production deployment for f136baa success; production bundle has the new Edit Logs "Notify admin" control. GET / → commit f136baac4720, sweeper running. |
| Verify | `QA_LEDGER=session3_fixtures.json python qa/smoke.py` (venv python): **13/13 PASS** (117 paths). Live qa_ run (scratch s3_live.py): School trip with heartbeats only → `gps_lost` alert + "Bus GPS lost" manager notification + Trip debug `anomaly_gps_lost` + diagnosis; drv2 assignments (no trip) → `trip_not_started` in BOTH orgs, notification School only (separation kept); University trace → Trip debug: A "stood still 5 s", B "passed ~1 m … without stopping (fastest 40 km/h)", C/D visited, departures "high confidence". /manager/trip-debug serves 200. Credentials were NOT typed into the production dashboard (API checks with an owner impersonation token). |
| APK | `flutter build apk --release --android-skip-build-dependency-validation` (PUB_CACHE=G:\toolbox\pub-cache, GRADLE_USER_HOME=G:\grad_all\.gradle-home, local mapbox 2.24.3 override) worked after the reboot (~20 min, no lock). `C:\Users\ibrah\RouteMind_DEMO\RouteMind_Fleet_Driver_v1.2.0+3_release.apk` (118.9 MB, sha256 280415275d5e…). versionCode 3 / 1.2.0, API = Railway prod, signed with this machine's Android Debug key (SHA-256 b17be293…) → phones with the old build must uninstall first. |
| Cleanup | `QA_LEDGER=session3_fixtures.json python qa/cleanup_ledger.py --apply`: 2 trips (+children), 4 assignments, 2 routes, 4 buses, 2 students, 10 qa_ users; non-qa counts identical, trips 46 → 44. One leftover trip_not_started notification (related_id = assignment) deleted by id; cleanup_ledger.py now deletes assignment-linked notifications. Ledger renamed session3_fixtures.cleaned.json. |
| Python | `qa/db.py` needs the system `python` (has psycopg, not with `-I`); API scripts (`smoke.py`, `setup_fixtures.py`, `cleanup_ledger.py`) need `fleet-management/venv/Scripts/python.exe` (system python lacks idna). |

Still missing (owner actions): Mapbox DOWNLOADS token (secret `sk.`) for SDK 11.25.1 — builds use the local
2.24.3 override; a release keystore (APK is debug-signed); Google Cloud billing for Places search.

# Session 2 (2026-11-28, continuation) — ship it

Owner OK given: apply migrations to prod, deploy Railway, merge to main (both repos).
App source now at `G:\RouteMind-app` (github.com/Sallameeee/RouteMind-app), one Flutter
app `fleet_driver_app` 1.0.0+1 (driver + school supervisor/staff + parent + student roles).

| Step | State |
|---|---|
| P1 Supabase access | DONE. `python qa/db.py -c "..."` / `--file x.sql [--dry-run]`; DATABASE_URL (Session pooler URI) in `.secrets/db.env` (gitignored, never printed). psycopg needs gssencmode=disable on Windows (built in). |
| P1 Railway | DONE. CLI logged in (device code: `railway login --browserless`), linked: project easygoing-wonder (Khaled Sallam's workspace) / production / service Fleet_managment_project (id ce5e8be3). Source = GitHub Sallameeee/Fleet_managment_project, branch main, root /fleet-management, Railpack. deploymentTriggers = [] (NO auto-deploy) ⇒ pushes never deployed; last deploy 24 Nov 0609b8a (manual). |
| P2 048 | DONE on prod 2026-11-28: real enum = owner, manager, dispatcher, viewer, driver, passenger. Whitelist owner/manager as text. Applied twice (idempotent). Verified: table, RLS on, policy, purge exec only service_role, columns, constraints; row checksums of trips/location_pings/stop_visits/profiles/organizations identical before/after; RLS simulated (owner same org 1, driver 0, other org owner 0, anon 0, rolled back). Commits 4293aa5 + 2c79c39 pushed to main. |
| P3 Flutter | Flutter 3.50.1 at `G:	oolboxlutter-3.50.1`, run as `flutter.bat` with PUB_CACHE=`G:	oolbox\pub-cache` (G:\dev-cache\pub refused writes). System Flutter 3.41.7 untouched. |
| P3 app | branch `fix/real-world-tracking` (RouteMind-app) commit 29c46a6: tracking rewrite + tracking_core + tests (flutter test: all pass; screenshot suite is golden-generation, run with --update-goldens: 8/8 render). |
| P3 backend | branch `fix/app-tracking-merge` (Fleet) commit 71f5b94 (on top of main 2c79c39): gap jump, never-downgrade stop visits, server visit → child_arrived. 68 tests pass. docs/stop-logic-merge.md = merge table. |
| P3 build blockers | android/gradle.properties (MAPBOX_DOWNLOADS_TOKEN, gitignored) MISSING → mapbox 11.25.1 not downloadable. Emulator test build uses a LOCAL uncommitted pubspec_overrides.yaml (mapbox_maps_flutter 2.24.3, SDK 11.24.3 cached in GRADLE_USER_HOME=G:\grad_all\.gradle-home). Release APK needs the token. Release signing = debug keys (build.gradle), no keystore needed. |
| P3 emulator | AVD Pixel_4 (G:\grad_all\maps-mobile-application\.avd) needs system-images;android-34;google_apis;x86_64 — not installed; downloading official x86_64-34_r14.zip to G:	oolboxndroid-sysimg (use emulator -sysdir). |
| Local backend | port 8001, LIFECYCLE_SWEEP=0, prod Supabase, qa_ fixtures in qa/out/session2_fixtures.json (orgs qa-longrun-uni / qa-auth-school). NOTE: a leftover `uvicorn --reload` (PID 8180, started 11:58 today, sweeper ON, prod DB) serves port 8000 — not started this session; ask owner before stopping. |
| Deploy cause | GitHub workflow "Deploy verified image to Railway" is disabled_manually (last run 18 Sep); Railway service has deploymentTriggers=[] (source GitHub repo, Railpack). Plan: Railway native trigger on main with checkSuites (wait for CI). |

## P3 root cause (app) — evidence so far
- 24 Nov heartbeats: 97, ALL `net_state=online`. In `tracking_service.dart` net_state is
  computed from the PING upload result (`online=false` on any failed /pings POST). So no
  ping upload ever failed ⇒ the buffer never held a ping ⇒ `pingOnce()` threw before
  `PingBuffer.enqueue` on every tick (the `catch (_) {}` swallowed it).
- Suspect: commit 0406db6 (22 Nov) — fused `getCurrentPosition` in the background isolate
  (no Activity) fails whenever the location-settings check is "resolvable"
  (geolocator_android FusedLocationClient: `activity == null → locationServicesDisabled`),
  e.g. Google Location Accuracy off, or just the 8 s timeLimit at a cold start; then
  `useLocationManager = true` is cleared ONLY by a successful upload, which never happens
  without a fix. Verification on the emulator pending.

## P3 merge inventory (keep every scenario)
- App (old evaluate): forward scan to ANY later stop within 50 m (skips in between),
  per-stop dwell countdown (waiting phase, notification "At X · mm:ss left"), leave-early
  at 70 m, never backwards, live plausible fixes only, progress persisted/resumed,
  POST /stop-visits arrival+departure (drives school parents' child_arrived) and skipped.
- Server old: geofence stop_events 75 m + short_stop alert, long_stop, off_route,
  speeding, offline gap (unchanged). record_stop_visit upsert (can DOWNGRADE — to fix).
- Server/shared new: stop_progress (segment closest approach, visited/passed/skipped,
  lookahead 2 + movement advance, exit hysteresis, upgrades, near-stop wait, ETA).
- Gaps found: server-decided visits never fire child_arrived; app far-jump (GPS gap) not
  in shared rule.


Branch: `fix/real-world-tracking` (from `main` @ 38dd99c, 2026-11-28).
Rules: University/School separation; real trips read-only; qa_ accounts only; UTC stored,
`ZoneInfo("Africa/Cairo")` for display; no deploy / merge / prod migration without the owner's OK.

## Status

| Part | State |
|---|---|
| 0 Preflight | done (findings below) |
| A Forensics | done (server-side evidence); app-side cause BLOCKED on the driver-app source |
| B Trip decision log | in progress |
| C Fix tracking | server/dashboard: pending · app: BLOCKED (no source on this machine) |
| D Stop progression | pending |
| E Route search key | pending |
| F Tests | pending |
| G Report | pending |

## Part 0 — preflight (2026-11-28)

- **Driver app source is NOT on this machine.** Package id `com.fleet.fleet_driver_app`
  (from `qa/nox_*.sh`). The QA scripts reference `ROOT=/d/Fleet_managment_project` —
  another machine. Neither GitHub account visible here (`ibrahim212-wq`, `Sallameeee`)
  has a driver-app repo. `D:\cairoWay` / `G:\cairoWay` / `G:\grad_all\maps-mobile-application`
  are a *different* app (RouteMind maps, `name: routemind`).
- Tools: Flutter 3.41.7 / Dart 3.11.5 OK; adb 1.0.41 at
  `%LOCALAPPDATA%\Android\Sdk\platform-tools` (not on PATH); Android emulator with AVD
  `Pixel_4` OK; **NoxPlayer not installed**; **Railway CLI not installed**.
- Supabase read access via `fleet-management/.env` (service key) OK — used with GET only.
- `G:\` root is ACL'd RX for users (only Administrators can create folders), so
  `G:\RouteMind_DEMO` could not be created. Forensics went to
  `C:\Users\ibrah\RouteMind_DEMO\trip_forensics\` instead.

## Part A — forensic findings

Trips identified (route `test22`, org **Engy** (university), driver 6de843a3):
stop 1 at 29.978,30.928 (6th of October) → stop 5 at 30.952,31.152 (El Mahalla).

| trip | Cairo time | pings | heartbeats | alerts | stop visits |
|---|---|---|---|---|---|
| 32dfac81 | 24 Nov 18:10–18:47 | **0** | 38 (all `online`) | started, connection_lost@start, ended(normal) | 0 |
| e491bc37 | 24 Nov 18:48–19:46 | **0** | 59 (all `online`) | started, connection_lost@start, ended(uncertain) | 0 |

There is no trip after 26 Nov 02:37 Cairo (QA only), so the "most recent real trip
6 Oct → El Mahalla" and the "24 Nov trip" are these two trips (the driver ended and
restarted once at 18:47/18:48).

- Heartbeat clock offset (created_at − sent_at): median 0.7 s → phone clock and UTC
  conversion are correct for heartbeats.
- `conn_lost_at == started_at` on both trips: the sweeper logged "connection lost — app
  still alive, GPS not reporting" 90 s after start, because no fix ever arrived.
- Same driver account, real phone, **September** (older APK, no heartbeats): 277 / 686 /
  142 / 73 / 5 pings per trip → GPS used to work on this phone.
- Same day (24 Nov 10:52–15:40 UTC) a Nox QA trip (qa_ LongRun) stored 2,261 pings via
  the same backend → server ingest worked that day.
- `post_pings` stores EVERY validated fix (outliers incl. `future_timestamp` are stored
  tagged; only exact duplicates are dropped; the first fix of a trip is always
  accepted). **Zero rows ⇒ no `/pings` request ever succeeded.** Either the app never
  sent one, or every request failed validation/auth before insert.
- Live backend commit `0609b8a` == `main` for `fleet-management/`. Railway deploys from
  GitHub source (`RAILWAY_GIT_COMMIT_SHA`); the Actions deploy job last ran 18 Sep.
  Backend was not stale.
- Dashboard OFFLINE: `live_logic.driver_live_positions` sets `online = on_trip and
  newest accepted ping < 2 min old`. Heartbeats are ignored, so a trip with heartbeats
  but no fixes is always OFFLINE.

September trips of the same driver account, replayed read-only:
- `5d2229f2` / `67e9bb31` / `787efaa5` start at 33.9858,-118.2541 (Los Angeles = the
  Android EMULATOR default location) → emulator trips, not real-phone evidence.
- REAL phone: `ea835a73` (El Mahalla → Cairo corridor, 686 fixes) and `fd8cca3f`
  (6th of October, 142 fixes). Exact coordinate repeats happen only while standing
  (0 repeats at > 3 m/s), so "cached fix while moving" is NOT shown on this phone.
- On `ea835a73` the old gps_filter / Dart SpikeGate rejected 21 real fixes as
  impossible_speed (implied 122–396 km/h) while the device reported ≤ 20 m/s; on
  `fd8cca3f` 3 (device max 59 km/h). Pattern: positions LAG under ~10 s poll-time
  stamps, then a catch-up jump is judged over one interval; plus ±20–40 m noise with
  no accuracy allowance under a 120 km/h ceiling.
  New rule (accuracy allowance, 160 km/h, first-seen time for repeats): 21 → 6 and
  3 → 0; the 6 left are inconsistent with their own timestamps and stay stored, tagged.
- This explains MISSING segments on the phone's live marker / arrival detection
  (SpikeGate) and on maps, but NOT zero pings: the server stores tagged rejects too.

Root cause (server-side view): the 24 Nov APK on a real phone never delivered a single
fix while its heartbeat channel worked. That is an app-side regression between the
September build and the 22–24 Nov build in the GPS → gate → buffer → send path. It
cannot be pinned to a line without the app source (the 22 Nov Android fallback/dup
gate and a non-encodable/poison row at the buffer head are the leading candidates).
The server and dashboard turned it into a silent failure: no record of what the app
did, and "OFFLINE" instead of "online, no GPS".

## Done so far (commits on fix/real-world-tracking)

- 048 migration (`trip_events`, RLS staff-read own org, `purge_trip_events`, trips
  last_fix_at / live_state / progress_state, pings.accuracy, stop_visits passed/closest_m).
- `trip_events.py` (bounded, scrubbed, best-effort), `live_status.py` (one online rule),
  `stop_progress.py` (shared progression), `progress_runtime.py` (state + visits + events),
  `tracking_rejects.py` (422 logging), `routers/trip_debug.py` (admin API + export).
- Ingest/heartbeat/app-state/lifecycle/sweeper all write the decision log;
  POST /trips/{id}/events (app log), GET /trips/{id}/progress.
- All 6 "online" readers use live_status (online / online_no_gps / offline).
- Dashboard: /manager/trip-debug, Full View 3 states, History link.
- Tests: `fleet-management/tests` — 55 pass (`python -m unittest discover -s tests`),
  incl. an end-to-end pipeline test via the real FastAPI app on an in-memory DB.
  CI runs them in the image.

- qa/replay_real_trips.py — real fixes/heartbeats replayed (read-only) through the
  real pipeline; results in C:\Users\ibrah\RouteMind_DEMO\trip_forensics\replay\.
  Near-stop wait rule added (MSA University pin 174 m off; bus waited 4.5 min).
- shared/dart: Dart port of stop_progress + GPS gate; 16/16 golden vectors match.
- docs/driver-app-tracking-contract.md — what the app must change.

## Part E — route search (Google Places)

- Deployed key (Vercel bundle) == local `.env.local` key `AIzaSy…wrAg`.
- Legacy Places autocomplete: `REQUEST_DENIED — You must enable Billing on the
  Google Cloud Project`; same for the Vercel referrer, localhost and no referrer.
  Places API (New): `403 PERMISSION_DENIED`. Maps JS loader: 200.
  ⇒ cause = billing disabled on the key's GCP project (not referrer, not a deleted key).
- Mapbox (existing token): towns OK (المحلة الكبرى), POIs poor (MSA University,
  Mall of Arabia, Sadat metro, a gas station → nothing / wrong). Not switched.

## Verification (2026-11-28)

- `python -m unittest discover -s tests` (fleet-management): 62 pass — GPS filter,
  stop progression, live state, end-to-end pipeline, pre-048 deploy-order safety,
  vector freshness. `dart run test/vectors_test.dart` (shared/dart): 16/16.
- Dashboard: `tsc` clean, `next build` OK. Browser check via `qa/debug_view_server.py`
  (in-memory backend): Trip debug for the 24 Nov replay + a 117 km synthetic run,
  Full View amber "Online — no GPS fix", 375 px no horizontal scroll.
- No production writes were made (all reads were GET); nothing to clean up.
- Drive scan: no driver-app source / fleet APK on G: (APKs found are the cairoWay
  maps app). D:/C: were checked for `pubspec.yaml` earlier: none is the driver app.

## Blocked / not done

- Driver app changes + release APK + emulator scenarios (screen lock, swipe, offline):
  need the app repo (`com.fleet.fleet_driver_app`). Contract: docs/driver-app-tracking-contract.md.
- NoxPlayer not installed (Android emulator AVD `Pixel_4` is available instead).
- Railway CLI not installed → no Railway request logs for 24 Nov.
- Migration 048 written, NOT applied anywhere (no prod migrations without OK);
  its RLS policy is therefore unverified on real Postgres.
- Google Places: enable billing on the key's GCP project (owner action).

## Next

Owner review → PR to main → apply 048 → merge → verify (see final report).

## Session 2 — real phone (2026-11-29 00:00 Cairo)

- Owner's phone on USB: Redmi 12 `23053RN02Y`, Android 15 (HyperOS/MediaTek), serial `32db220c7d74`.
  Owner enabled Install via USB + USB debugging (Security settings) + Stay awake, no screen lock.
  Shell has `android:mock_location`; mock GPS = Android test providers gps/network/fused via
  `qa/emu_gps_drive.py --phone 32db220c7d74` (noise, accuracy, red lights, spikes, dwell).
  UI driving: `qa/phone_ui.py` (login from the qa_ ledger, tap, screenshot). Wi-Fi was OFF → turned on
  (`cmd wifi set-wifi-enabled enabled`, joined saved network). Battery was 13–14 % (charging).
- The phone had the OLD app `com.fleet.fleet_driver_app` 1.0.0+1, lastUpdateTime 2026-11-24 17:38 (30 min
  before the zero-fix trips) → almost certainly the 24 Nov phone. All location perms were granted.
  Data cleared (`pm clear`, removes the real driver's session) to reproduce with the qa_ driver.
- Repro with the OLD build, qa_drv1_u / qa-longrun-uni, production Railway (old code), trip 819fe8d6:
  screen ON, app foreground, mock GPS ready → fixes DO arrive (5 in 35 s, fused HIGH_ACCURACY every 5 s).
  Logcat shows HyperOS `GnssBackgroundUsageOpt` intercepting the app's GPS requests. Next: screen OFF.
- Leftover backend PID 8180 (port 8000, sweeper ON vs prod) STOPPED with owner's OK.
- OLD-build repro result (trip 819fe8d6, qa_, prod): 37 fixes in 6 min incl. 3 min SCREEN LOCKED; heartbeats online.
  ⇒ with GPS available immediately + Google Location Accuracy ON the old build works. The 24 Nov zero is a
  CONDITIONAL failure in the old code path (fused one-shot read fails once → useLocationManager stuck on;
  every error swallowed). Not reproduced live: could not toggle GLA (needs an unlocked phone). Trip cancelled
  via the API as the qa_ owner; mock providers removed.
- PHONE IS PIN/PATTERN-LOCKED (deviceLocked=1) after I pressed POWER at 00:18 — the owner's "screen lock = None"
  did not apply. Everything needing taps on the phone (install new build, log in, end trip) is BLOCKED until the
  owner unlocks it. NEVER press POWER on it again. Fallback: emulator Pixel_4 (sysdir
  G:\toolbox\android-sysimg\system-images\android-34\google_apis\x86_64), emulator-5554.
- Port-8000 backend was RE-STARTED at 00:10 by the other Claude session "Project setup on local machine"
  (local_99a41424…); stopped again; that session acked: it won't restart it and won't touch either repo.
- Debug build needs `--android-skip-build-dependency-validation` (Flutter 3.50.1 wants Gradle ≥ 9.3.1; project pins 9.1.0).
- ROOT-CAUSE REPRO (same phone, exact 24 Nov build, qa_ driver, prod): Google "Location Accuracy" OFF →
  the app's own foreground screen shows Google's "turn on Location Accuracy" dialog (driver taps "No, thanks").
  Trip a5829d7d started 00:31:05 Cairo: logcat shows geolocator's **LocationManagerClient** (= the 0406db6
  fallback is active, the fused read already failed) registering on the platform fused provider and being
  REMOVED EVERY 10 s (one-shot timeLimit) then re-requested 5 s later. Server: **0 fixes, heartbeats all
  'online'** — identical to trips 32dfac81 / e491bc37.
  Then mock GPS (gps test provider) delivered a fix EVERY SECOND for > 2 min (dumpsys: `gps … mock`) and the
  old build still stored **0 fixes, 7 heartbeats all 'online'** → reproduced on the same phone with the same
  build. Trip a5829d7d cancelled via API. GLA is still OFF on the phone — restore ON after the new-build tests.
  Note: with GLA off, GMS's platform fused provider ignores test-provider gps fixes, so new-build tests mock
  gps+network+fused (= a phone with a real GPS lock).
- App build recipe on this machine (8 GB RAM): PUB_CACHE=G:\toolbox\pub-cache, flutter.bat 3.50.1,
  `--android-skip-build-dependency-validation`, android/gradle.properties (gitignored) has
  org.gradle.jvmargs=-Xmx2560m; LOCAL pubspec_overrides.yaml (mapbox_maps_flutter 2.24.3, uncommitted) and the
  cached mapbox_maps_flutter-2.24.3/android/build.gradle patched compileSdk 35→36 (same patch the teammate
  applied to 2.25.1). First full build ≈ 1 h. Test build: --debug --dart-define=API_BASE=http://127.0.0.1:8001
  + `adb reverse tcp:8001 tcp:8001` (local backend, LIFECYCLE_SWEEP=0, prod DB, qa_ only).
- Old app 1.0.0+1 (signer d8cda4b) UNINSTALLED from the phone at 23:44 UTC (owner's instruction; the new debug
  build is signed by this machine's debug key).
- GOTCHA: from Git Bash, `--dart-define=API_BASE=http://...` is mangled by MSYS path conversion (APK held
  `\127.0.0.1`, login "couldn't reach the server"). Always export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
  (or build from PowerShell). Verify: unzip kernel_blob.bin and grep the URL.
- Xiaomi "Install via USB" dialog auto-denies after a countdown: tap "Remember my choice" (166,2122) then
  Install (310,2251) while focus = com.miui.securitycenter/...AdbInstallActivity (done once; remembered).
- New debug build 1.1.0+2 installed (all location perms granted, battery-opt whitelisted, adb reverse 8001).

### New build on the phone — trip 91bb4b5e (qa_drv1_u, local backend :8001, GLA OFF), 2026-11-29 00:47–01:10 UTC
| Scenario | Result |
|---|---|
| GLA off + "No, thanks" (the 24 Nov condition) | PASS — fixes from 1st second, all with accuracy, UTC, one persistent fused registration |
| Background + forced light Doze 3 min | PASS — 106 fixes, longest gap 6 s, stop B arrival while backgrounded |
| Wi-Fi off 3 min (+ USB tunnel removed) | PASS — 39 buffered fixes, uploaded up to 180 s late, 0 out of order, longest gap 4.7 s; dashboard online→offline at ~3 min |
| Battery saver 2 min | PASS — 26 fixes, longest gap 5 s |
| Swiped from Recents | PASS — process + location FGS kept running, 10 fixes in 50 s |
| Hard kill (`run-as … kill -9`) | FAIL → FIX — plugin is START_NOT_STICKY, its watchdog alarm is one-shot (5 s after start): no restart (Autostart ON or OFF). Reopen resumes (svc.started resumed=true, first fix +1 s). Fix: native TrackingWatchdog.kt (alarm every ~60 s while flutter.tracking_active) + OEM Autostart prompt (oem_settings.dart). Build + retest pending. |
| Trip debug (local dashboard :3011, qa_mgr_u given manage_settings) | PASS — 168/168 accepted, 179 decisions (server 124 / app 55), stop timeline, live state |
| Stop C driven through at 15 km/h | WRONG (visited) — Part 5 "crawl" scenario |
| Student API (/passenger/live, /me/track) | PASS — route, stops, bus position, live_state |
| BUG found: app events never stored on prod (partial unique index, 42P10, endpoint said 200) | FIXED — migration 049 (applied to prod) + 503 on failed write (commit 70bf030) |
- Autostart enabled on the phone for OUR Fleet Driver only (Settings → Background autostart).
- Watchdog retest (trip e4f2fe3c): kill -9 01:50:09 → TrackingWatchdog restarted the service 01:50:12 → svc.restarted
  01:50:17 → first fix 01:50:20 → 24 fixes in 2 min. PASS. (Android: an FGS started from the background gets no
  while-in-use location — works because "Allow all the time" is granted.) End trip from the app: completed/normal. PASS.
- School trip 58e195db (qa_drv1_s, drop-off of qa_ Student s set to qa_Stop B): parent got "Bus started" and exactly ONE
  "Bus arrived" (02:05:25, 4 s after stop B visited); parent /children/{id}/track online with fresh position. PASS.
  Finding (pre-existing, not fixed): with two assignments on one route the parent card shows the other bus's number.
  App fixes: after-midnight School start lock; "N stops stops" text (dc8ba6f).
- Phone restored: mock providers removed, Google Location Accuracy back ON, qa_ trips cancelled. Autostart left ON for
  our app (harmless). Old app uninstalled earlier (owner's instruction).

## Part 4 — ship (2026-11-29 ~02:20–UTC)
- RouteMind-app: fix/real-world-tracking fast-forwarded into main → dc8ba6f, pushed (committed pubspec.lock keeps
  mapbox_maps_flutter 2.25.1; the 2.24.3 override is local-only, saved at scratch pubspec.lock.override).
- Fleet: fix/app-tracking-merge fast-forwarded into main → ada2e2b, pushed. GOTCHA: `git push` hung on Git Credential
  Manager (invisible prompt); push with `git -c credential.helper= -c "credential.helper=!gh auth git-credential" push`.
- Railway: deploymentTrigger created (id 4df27726…, provider github, Sallameeee/Fleet_managment_project, branch main,
  checkSuites=true = waits for GitHub CI). GitHub workflow "Deploy verified image to Railway" stays disabled (no double
  deploys). Script: scratch railway_trigger.py (show / --create).
- Migrations on prod: 048 + 049 applied (verified).
- DEPLOYED: Railway deployment 9633c1c5 (auto, via the new trigger) = ada2e2b, SUCCESS 02:35:29 UTC. NOTE: Railway
  started it ~30 s after the push, while GitHub CI was still running → "wait for CI" (checkSuites) did NOT visibly hold;
  CI then passed (Build/test/publish + Python↔Dart parity: success). Vercel production = ada2e2b.
- VERIFIED prod: GET / commit ada2e2bd143c; qa/smoke.py 13/13 PASS (QA_LEDGER=session2_fixtures.json); production
  /trip-debug/91bb4b5e → 200, 296 decisions (server 201 / app 95), diagnosis explains the kill gap; live page
  /manager/trip-debug redirects to /org-login when signed out (no credentials typed on production).
- Release APK: building (1.1.0+2, default API = Railway prod, mapbox 2.24.3 local override, debug signing).
- Cleanup still TODO at the very end: tonight's qa_ trips 819fe8d6 a5829d7d 91bb4b5e e4f2fe3c 58e195db (+children),
  session2 fixtures (qa/out/session2_fixtures.json), qa_mgr_u manage_settings, qa_ Student s drop-off.

## Part 5 — smart driver algorithms (MERGED + DEPLOYED in session 3: Fleet f136baa, app ce7f65a, 050 applied)
Full write-up: **docs/algorithms-report.md**. Status 2026-11-29 ~06:50 UTC:
- Commits on the branch (pushed to origin): cf0222f (stand-time rule, stale-fix guard, confidence, 42-scenario
  catalog), 4f7a5bd (replay-driven fixes: stale-repeat credit, stood-near), 955ee07 (anomalies gps_lost /
  trip_not_started / off_route notify, app_event_text, Edit Logs notify), db3f2e2 (report), 111cf11 (stop_config
  inside every progress summary).
- Tests: backend 91 pass (`venv/Scripts/python.exe -m unittest discover -s tests`); Dart parity 60/60
  (`cd shared/dart && dart run test/vectors_test.dart`); scenarios `python tests/scenarios.py --before`,
  robustness `--seeds 25`; real trips `python qa/replay_trips.py` (READ-ONLY).
- Migration 050 written, NOT applied. Dashboard Edit Logs got a "Notify admin" checkbox (tsc clean).
- RouteMind-app: branch feat/smart-driver-algorithms (from main dc8ba6f) in a worktree at
  scratchpad/app-p5: vendored stop_progress.dart + vectors.json copied, StopTracker.setStopConfig, pipeline
  vector tests. Run `flutter test` there, commit, push the branch (no merge).
- GOTCHA: the first release build froze inside R8 (gradle daemon 17324 became an unkillable zombie that still
  holds android/.gradle/9.1.0/checksums/checksums.lock → `flutter build apk` times out on that lock until a
  reboot). Workaround: `android\gradlew.bat assembleRelease --project-cache-dir <scratch>\gradle-pcache
  -PskipDependencyChecks=true` with JAVA_HOME=G:\android\jbr; APK in build/app/outputs/apk/release/.
- CLEANUP DONE 06:44 UTC (`QA_LEDGER=session2_fixtures.json python qa/cleanup_ledger.py --apply`, new targeted
  script — never touches other qa_ fixtures): trips 58e195db 819fe8d6 a5829d7d 91bb4b5e e4f2fe3c (+pings,
  alerts, stop events/visits, heartbeats, trip_events, notifications), 8 assignments, qa_Route s/u, 4 qa_BUS,
  qa_ Student s/u, 10 qa_ users (profiles + auth). Non-qa counts identical before/after; trips 49 -> 44.
  Evidence (trip_check summaries) saved first in qa/out/evidence/. Ledger renamed session2_fixtures.cleaned.json.
  Kept: older qa_ fixtures in the same orgs (qa_as_*, qa_lr_*, qa_E2E trips) — not created this session.
