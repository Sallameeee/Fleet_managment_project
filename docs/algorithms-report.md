# Smart stop / driver algorithms — Part 5 report

Branch `feat/smart-driver-algorithms` (Fleet repo; the app copy is on the same branch name in
RouteMind-app). Written 2026-11-29 for review. **Update 2026-11-29 06:10 UTC: merged to main in both repos
(Fleet f136baa, app ce7f65a), deployed (Railway + Vercel), migration 050 applied; APK 1.2.0+3 built** — see
tracking-fix-progress.md, Session 3.

## 1. Every algorithm that decides something about a bus

| # | Algorithm | Where | What it decides | Part 5 |
|---|---|---|---|---|
| 1 | GPS gate | `fleet-management/gps_filter.py` = `shared/dart/lib/gps_gate.dart` | accept / reject each fix (duplicate, same timestamp, impossible speed with accuracy allowance, low accuracy > 100 m, before trip start), cached-repeat flag, re-anchor after 3 disagreeing fixes | unchanged (already shared and golden-tested) |
| 2 | Stop progression | `fleet-management/stop_progress.py` = `shared/dart/lib/stop_progress.dart` (app: `lib/tracking_core/`) | stop entered / arrived / departed / passed / skipped / upgraded, next stop, ETA, GPS-gap jump, near-stop waits, revisits | **rewritten arrival rule, see §3** |
| 3 | Server runtime | `progress_runtime.py` | runs #2 on every ingested batch, stores state, stop_visits, parent "bus arrived" (School) | sends the org's effective thresholds to the app (`stop_config`) |
| 4 | App stop tracker | RouteMind-app `lib/tracking_core/stop_tracker.dart` | wraps #2 on the phone: waiting / planned-wait-over, server adoption, outbox of stop visits | uses `stop_config` from the server |
| 5 | Visit merge | `routers/trips.py` `record_stop_visit` | phone vs server verdicts: never downgrade, first arrival kept | unchanged |
| 6 | Live state | `live_status.py` | online / online_no_gps / offline from signal and fix ages | unchanged; feeds #9 |
| 7 | Trip lifecycle | `trip_lifecycle.py` | connection lost / restored, stale auto-close, end reason | sweeper now also runs #9 |
| 8 | Detection alerts | `routers/trips.py` | speeding, off_route (distance + duration), long_stop, short_stop and legacy geofence `stop_events` (75 m), offline | off_route now also notifies managers |
| 9 | **Critical anomalies (new)** | `anomalies.py` | gps_lost (app alive, no GPS), trip_not_started, off_route notification | **new** |
| 10 | App event text (new) | `app_event_text.py` | plain sentence for every app event in Trip debug | **new** |

Kept on purpose: the legacy geofence `stop_events` / short_stop detector (#8) is independent of #2 and still
feeds schedule adherence and short-stop alerts; changing it was out of scope.

## 2. How it was tested

* **Scenario harness** `fleet-management/tests/scenarios.py`: 42 scenarios, each a replayable *noisy* GPS trace
  (`tests/gps_sim.py`: Gaussian position noise 5-25 m clipped at 40 m, ~5 s jittered cadence like the app's
  `kPingInterval`, noisy device speed σ 0.4 m/s, reported accuracy, plus traffic jams, stop-and-go, cached
  repeats, tunnels, spikes, pocket noise, bogus Doppler speed, speedless phones). Each runs through the **real
  server pipeline** `gps_filter.filter_fixes -> stop_progress.step/finalize`.
* **App = server**: the same 42 traces are exported as `pipeline` golden vectors (`shared/dart/test/vectors.json`);
  the Dart port runs them through `GpsGate -> stepProgress` and must produce the identical decision list.
  Result: **60/60 vectors identical** (12 progression + 6 gate + 42 pipeline). CI's parity job runs this, and
  `tests/test_vectors_fresh.py` fails if the Python rule changes without regenerating them.
* **Robustness**: every scenario re-run with 25 other noise seeds (`python tests/scenarios.py --seeds 25`).
* **Real trips, read-only** (`qa/replay_trips.py`): the 22 completed trips in production that have a route and
  enough fixes are replayed through the rule on `main` (before) and this branch (after) and compared with what
  was stored at the time. Only GETs; raw positions are never printed or committed.
* `python -m unittest discover -s tests`: **90 backend tests pass** (was 72), including `test_scenarios.py`,
  `test_anomalies.py`, `test_app_event_text.py`.

## 3. What changed in the stop rule, and why

The old arrival rule was "inside the 60 m radius for 20 s, **or** any single fix at <= 1.5 m/s". That made a bus
crawling past a stop in traffic (5 km/h for 90 s inside the radius) a *visit*, and so did a stuck GPS fix
repeated inside the radius. The parent then got "bus arrived" for a bus that never stopped. This was seen on
the real phone in session 2 (stop C crawl wrongly visited).

New arrival rule (both languages, identical):

| How | Condition | Catches |
|---|---|---|
| `stood` | a **continuous** run of >= 2 consecutive fixes at <= `stand_mps` (0.8 m/s), lasting >= `min_stand_s` (5 s); speed is interpolated linearly between fixes, a faster fix ends the run | every real stop incl. a 10 s pickup; never a crawl, never one noisy dip, never a one-fix brake in a jam |
| `long` | no progress over `long_inside_s` (45 s): the centres of the first and second half of the inside fixes are within R/3 | parked while the phone reports a bogus speed (seen: qa_E2E simulator, Doppler noise) |
| `dwell` | legacy 20 s inside, **only** for fixes without device speed | phones that never report speed |
| `near` | stood >= `near_dwell_s` near the stop (existing rule for misplaced pins, e.g. MSA 174 m) **or** (new) a real stand within 2 R before rolling through the pin | real trip: bus waited 2-3 min 71-86 m before the pin |

Other changes:
* **Stale / stuck fix guard**: a fix with exactly the previous coordinates is a cached repeat. It adds no stand
  time and triggers nothing. When fresh fixes resume, the run is judged: little movement means the bus really
  stood (seen on real phones that repeat one position while parked), so the time is credited and the arrival
  decided at once, even if that fresh fix is already leaving, and also on a revisit. A jump means it was
  moving: logged as `stale_fix_ignored`.
* **Stops close together** (45 m): the pointer moves to the next stop only while the bus is moving; noise on a
  standing bus no longer closes stop 1 as "passed".
* **Confidence** `high | medium | low` on every arrival, finalised at departure (`stop_departed` payload):
  high = stood >= 4 x `min_stand_s` within R/2 of the pin; medium = stood / no-progress; low = near-pin or
  speedless dwell.
* **Readable reasons** in every decision: "arrived at X: stood still 12 s (medium confidence)", "passed ~14 m
  from X without stopping (fastest 29 km/h, stood 0 s)", "left X after 83 s (stood 77 s, high confidence)",
  "arrived near X: stood 180 s about 86 m from the pin, then drove past it (low confidence)".
* **Every threshold configurable** per org (`organizations.log_settings.stop_progress`), each clamped to safe
  bounds (`stop_progress.BOUNDS`, 17 keys), and sent to the app inside every progress summary (`progress.stop_config` on each ping upload and on `GET /trips/{id}/progress`); the app adopts it (`StopTracker.setStopConfig`), falling back to `arrive_radius_m` from older servers.
  The pass radius follows the arrive radius unless set explicitly. No admin UI for these yet (JSON only).
* Nothing removed: GPS-gap jump, lookahead, exit hysteresis, near-stop, revisit/upgrade, never-downgrade merge,
  depot-loop guard, School/University separation all kept and still covered by the original 18 vectors
  (regenerated: all 12 keep exactly the same stop statuses and decision sequence; the 6 gate vectors are identical).

## 4. Scenario results (before = rule on `main`, after = this branch)

V visited · P passed · S skipped; "S/P" = either is acceptable. "✗" = the old rule got it wrong.
Robust = runs that pass out of 25 extra noise seeds (statuses + how/confidence where the scenario checks them).

| ID | Scenario | Expected | Before (main) | After | Result | Robust after (25 seeds) | Robust before |
|---|---|---|---|---|---|---|---|
| A1 | Stops right at the pin, 45 s | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| A2 | Other side of a divided road (45 m across), waits 60 s | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| A3 | Stops 40 m BEFORE the pin, 40 s | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| A4 | Stops 40 m AFTER the pin, 40 s | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| A5 | Misplaced pin (MSA, 174 m off the road): bus waits 4 min beside it | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| A6 | Misplaced pin 174 m off the road: bus drives by without waiting | VS/PV | VSV | VSV | PASS | 25/25 | 25/25 |
| A7 | Quick pickup: stands still only ~10 s at the pin | VVV | VVV | VVV | PASS | 23/25 | 25/25 |
| B1 | Drives straight through stop 2 at 40 km/h | VPV | VPV | VPV | PASS | 25/25 | 25/25 |
| B2 | Skips stop 2 entirely (other street, never within 150 m) | VSV | VSV | VSV | PASS | 25/25 | 25/25 |
| B3 | Slow traffic: crawls past stop 2 at 5 km/h without stopping | VPV | VVV ✗ | VPV | PASS | 20/25 | 0/25 |
| B4 | Stop-and-go jam past stop 2 (brake every 40 m, one-fix halts) | VPV | VVV ✗ | VPV | PASS | 23/25 | 0/25 |
| B5 | Red light 100 m before stop 2 (outside the radius), 40 s, then drives through | VPV | VPV | VPV | PASS | 25/25 | 25/25 |
| B6 | Red light right at stop 2 (inside the radius), 25 s | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| B7 | Flyover directly above stop 2 at 60 km/h | VPV | VPV | VPV | PASS | 25/25 | 25/25 |
| B8 | Parallel road 80 m away; bus pauses 30 s there (not at the stop) | VPV | VPV | VPV | PASS | 25/25 | 25/25 |
| B9 | Speeding: 110 km/h through two city stops | VPPV | VPPV | VPPV | PASS | 25/25 | 25/25 |
| C1 | Detour around a block between stops | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| C2 | U-turn: passes stop 2, turns back 400 m later and stops at it | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| C3 | Different order: stop 3 first, then back to stop 2, then on | VVVV | VVVV | VVVV | PASS | 25/25 | 25/25 |
| C4 | Stops close together (45 m apart), bus stops at each | VVV | VVV | VVV | PASS | 24/25 | 25/25 |
| C5 | Loop route: last stop is back at the first stop's location | VVVVV | VVVVV | VVVVV | PASS | 25/25 | 25/25 |
| C6 | Wrong route: driver takes a road 1 km away from every stop | SSS | SSS | SSS | PASS | 25/25 | 25/25 |
| C7 | Doubling back: overshoots to near stop 3, comes back for stop 2 | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| D1 | Starts the trip 5 km before stop 1 | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| D2 | Starts the trip already past stop 1 | SVV | SVV | SVV | PASS | 25/25 | 25/25 |
| D3 | Parked at the depot 15 min (depot is not a stop), then drives the route | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| D4 | Depot IS stop 1: waits there 15 min with GPS drift | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| D5 | Ends the trip early, after stop 2 of 4 (unreached stops -> skipped at end) | VVSS | VVSS | VVSS | PASS | 25/25 | 25/25 |
| D6 | Forgets to end: parked at the last stop for an hour | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| E1 | Tunnel: no GPS for 3 min while passing stop 2, then back | VSV | VSV | VSV | PASS | 25/25 | 25/25 |
| E2 | GPS lost 10 min, reappears at stop 5 (jump) | VSSSVV | VSSSVV | VSSSVV | PASS | 25/25 | 25/25 |
| E3 | Drift while parked 5 min at stop 1 (sigma 25 m) | VV | VV | VV | PASS | 25/25 | 25/25 |
| E4 | Low-accuracy fixes (900 m) land on stop 2 — filtered out | VPV | VPV | VPV | PASS | 25/25 | 25/25 |
| E5 | Multipath spike 3 km away mid-leg — rejected, no false jump | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| E6 | Stuck/cached fix inside stop 2's radius while the bus keeps driving at 50 | VPV | VVV ✗ | VPV | PASS | 25/25 | 0/25 |
| E7 | Phone never reports speed: waits 40 s at each stop | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| E8 | Phone in a pocket: poor accuracy (30-60 m), sigma 25 m | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| F1 | Unplanned fuel stop 6 min between stops 1 and 2 | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| F2 | Breakdown 25 min 300 m before stop 2 (outside every radius) | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| F3 | Waits far too long at stop 2 (15 min) | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| F4 | Driver gets out at stop 2, phone walks around 15 m for 3 min | VVV | VVV | VVV | PASS | 25/25 | 25/25 |
| F5 | Phone reports a bogus ~1.5 m/s speed while parked 90 s at stop 2 | VVV | VVV | VVV | PASS | 25/25 | 25/25 |

**After: 42/42 PASS. Before: 39/42** (B3 crawl, B4 stop-and-go and E6 stuck fix were false visits, 0/25 on
every seed).

Honest trade-offs from the robustness column:
* **A7, a 10 s pickup**: 23/25 after vs 25/25 before. With one fix every ~5 s, a 10 s stand is 2 fixes; when
  speed noise lifts one above 0.8 m/s it is "passed". The old rule caught it only because it called *anything*
  slow a visit (which is also why B3/B4/E6 were 0/25).
* **B3 crawl at 5 km/h**: 20/25. The misses are two consecutive noisy speed dips (σ 0.4 m/s is pessimistic;
  real GNSS Doppler is ~0.1-0.2 m/s).
* **C4, stops 45 m apart**: 24/25. The simulator arrives at full speed with no braking, so the last driving
  fix can land nearer the next pin.
* Tests allow at most 1 miss in 10 seeds for these four (A7, B3, B4, C4) and none elsewhere.

### Device-level scenarios (tested on the real Redmi 12 in Parts 1-4, not in the harness)

| Scenario | Result | Where |
|---|---|---|
| Google Location Accuracy off (24 Nov root cause) | PASS — LocationManager stream | tracking-fix-progress.md |
| Screen locked / Doze (light) several minutes | PASS — 106 fixes, max gap 6 s | " |
| Internet off 3 min, then on | PASS — 39 buffered fixes, 0 out of order | " |
| Battery saver on | PASS | " |
| App swiped away | PASS | " |
| App hard-killed (kill -9) | PASS after the watchdog — restart 3 s, first fix 11 s | " |
| Back-to-back trips / forgetting to end | covered by D6 + lifecycle stale auto-close (Edit Logs trip_ended, 30 min) | |
| Battery dying / phone off | lifecycle end reason `device_power` / `uncertain` (existing) | trip_lifecycle.py |

## 5. Real past trips, replayed read-only

22 completed production trips (all orgs) that have a route and >= 20 fixes; `qa/out/replay.json` (gitignored).
**17 unchanged, 5 changed:**

| Trip | Stop | Before -> after | Why | Verdict |
|---|---|---|---|---|
| 70cbee2d (Jul 6) | محمود عباس علي | passed -> **visited** (near, low) | bus stood 180 s 86 m before the pin | improvement; matches what the phone stored (V) |
| 58897f6a (Jul 6) | محمود عباس علي | passed -> **visited** | stood still 5 s inside the radius | improvement; matches stored (V) |
| a06a935a, 63467f8a (qa_E2E) | qa_E2E Stop 2 | visited -> passed | synthetic E2E trace: constant 29 km/h speed, swinging 20-80 m around the pin for ~30 s | acceptable: nothing in the data says the bus stopped |
| dbbea2e8 (Jul 6) | شارع محمد عبد الحى توفيق | visited -> passed | one fix at speed 0, then the *same* position at 140 km/h, then 160 m in 5 s (old-build data) | ambiguous; the old rule visited on a single slow fix |

Two real-trip lessons were turned into rule changes (and scenarios) *before* this final replay:
* e839a593 (22 Nov): the phone repeated one position for 76-82 s while the bus was parked. The first version of
  the stale guard marked those stops "passed". Fixed: credit the run when fresh fixes resume (also on revisits).
  Now identical to before.
* ea835a73 (5 Sep): the bus waited 2 min ~71 m before Dar Al Safwa Hospital, then rolled through the pin.
  Added the "stood near, then drove past" verdict.

## 6. Logs and admin alerts

**Trip debug** (`/manager/trip-debug`, owner / manage_settings) now explains every decision in plain words:
* server decisions: arrival with how + confidence + seconds stood, passes with top speed and stand time,
  departures with dwell/stand/confidence, `stale_fix_ignored`, `gps_gap_jump`, near-pin waits;
* **every app event** (`app_event_text.py`), e.g. "GPS jump ignored: reaching it would need 420 km/h (600 m in
  5 s)", "Battery optimisation is ON for the app — the phone may stop tracking in the background", "App went to
  the background (tracking continues in the service)". The app's own message is kept after the sentence, and
  this works for app builds already installed (it is done on the server);
* anomaly lines `anomaly_gps_lost`, `anomaly_off_route`.

**Critical anomalies** (`anomalies.py`, run by the lifecycle sweeper every 30 s):

| Type | Fires when | Dedup (not spammy) | Default |
|---|---|---|---|
| `gps_lost` | live state `online_no_gps` (app alive) and no accepted fix for >= threshold | once per episode (keyed by the last fix time) | on, 3 min, notify |
| `trip_not_started` | today's assignment: start_time + threshold passed, no trip for it, before end_time (or start + 3 h) | once per assignment per day | on, 10 min, notify |
| `off_route` | existing detector (distance + duration) | notification max once per trip per 15 min | existing, notify on |

Each one writes an `alerts` row (Logs page and dashboard alert feed, **both modules**), English + Arabic text in
`meta`, a Trip debug line, and a **manager notification for School orgs only** (the existing notification system
is School-gated; University admins see the Logs page — separation kept). Per org in **Edit Logs**: enabled,
threshold, and a new **Notify admin** checkbox (dashboard page updated, `tsc` clean).
The two new alert types need **migration 050** (enum values, safe to run twice). Until it is applied the backend
still detects them and writes the Trip debug line, but stores no alert rows, so deploying the code first is safe.

## 7. Not done / limits

* No admin UI for the stop thresholds (`log_settings.stop_progress` JSON only; the API clamps them).
* Heading / route-line matching for stop decisions was **not** added. All 22 routes in production do have a
  `routes.geometry` line, so it is feasible, but every scenario that seemed to need it (other side of a divided
  road, flyover, parallel road, U-turn) is already decided correctly by the stand rule plus radius, and
  projecting stops onto the line would change the shared rule much more than this review should carry. It is the
  natural next step (it would let "passed" vs "skipped" use distance *along* the route). Off-route keeps using the
  route line (unchanged).
* A 10 s pickup at a 5 s fix cadence is at the resolution limit (A7 23/25). A shorter app interval near stops
  would fix it; not changed (battery).
* The legacy geofence `stop_events` detector (75 m) still runs separately for schedule adherence and short_stop.
* The parent-card wrong-bus issue (two assignments on one route) found in session 2 is not addressed here.

## 8. To merge and deploy (after review)

1. Fleet repo: merge `feat/smart-driver-algorithms` -> `main`; CI runs 90 backend tests + Dart parity (60 vectors).
2. Apply `fleet-management/migrations/050_alert_type_anomalies.sql` (enum values only; any order vs the code).
3. RouteMind-app: merge the same-named branch (vendored `lib/tracking_core/stop_progress.dart` + vectors +
   `stop_config`), bump the version, build the APK.
4. Old app builds keep working: the server makes its own stop decisions, and the never-downgrade merge keeps a
   phone's "visited" if an old build reports one.
