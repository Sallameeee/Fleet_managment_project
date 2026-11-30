# Driver evaluation (تقييم السائقين) — design

Written 2026-11-30, before any code. Branch `feat/driver-scoring` in both repos. Progress log:
`docs/driver-scoring-progress.md`. Backtest and real-data results: `docs/driver-scoring-report.md`.

## 0. Principles

1. **Judge a person only on what that person controls.** Every criterion states who controls it and what is
   outside their control. What is outside their control is neutralised before scoring, never after.
2. **Relative where conditions decide, absolute where the driver decides.** Running time between stops depends on
   traffic, so it is compared with what other drivers needed on the same stretch at the same time. Speed, skipped
   stops, leaving the route, ending a trip early and switching the location off are the driver's own choices and are
   never excused because others did the same.
3. **The guiding question for every signal: did everyone do this under the same conditions, or only him?**
   A connection loss at a place where other drivers also lose it is a coverage dead zone. A loss that only his phone
   has, and only after he turned the location off, is his.
4. **Never punish a driver for our faults or for missing data.** Trips the ETA cleaning rules reject as simulated or
   test trips are not scored at all. Trips with poor GPS are not used for GPS-based criteria. Known app faults and
   server outages are excused. A criterion without enough evidence is "not measured yet", not zero.
5. **Small samples say little.** Nobody gets stars before a minimum number of trips; every criterion starts at a
   neutral value and moves to the driver's real record as trips accumulate (Bayesian shrinkage).
6. **One bad trip does not destroy a good driver; a consistent problem shows.** Per-trip criterion scores are
   bounded to 0–100 and averaged over many trips, so one disaster costs a few points, while the same problem on a
   third of the trips costs many.
7. **Every number explains itself** in one plain sentence, with the real events behind it, down to the single trip.
8. **Organisations never mix.** Every comparison (peers, norms, dead zones, ranking) uses only trips of the same
   organisation. A School is never compared with a University. The only cross-organisation check is whether our own
   server was down for everybody at once, which compares our system, not drivers.

## 1. Who is evaluated

| Module | Who runs the trip in the app | Who drives the bus | Evaluated |
|---|---|---|---|
| University | the driver (`trips.driver_id`) | the same person | **the driver**, on every criterion |
| School | the bus supervisor (`trips.driver_id`, a "supervisor" account) | a bus driver record (`assignments.bus_driver_id`, no app account) | **the bus driver** on the driving criteria (punctuality, stop service, safety, route adherence) and **the supervisor** on the trip-handling criteria (trip discipline, phone and tracking reliability) |

Why the split in Schools: the supervisor holds the phone, starts and ends the trip; the bus driver holds the wheel.
Rating a supervisor for the bus driver's speed, or a bus driver for a supervisor's phone, would be unfair and would
not help either of them improve. The same engine computes both; each criterion has an owner per module. A School
trip whose assignment has no bus driver does not rate anyone on the driving criteria (the report counts these trips
so the school can fill in the missing bus driver).

## 2. Criteria catalog

Data available today (all stored by the existing system): accepted GPS fixes with device speed and accuracy (one
every 5–10 s on real phones; median gap 5–10 s in production), the shared stop rule's verdicts (visited / passed /
skipped with times, closest approach, confidence), the route line, the learned ETA statistics per stretch and time
of day, assignments with a scheduled start, stop timetables (`route_stops.arrival_time`, where entered), alerts
(speeding, off_route, wrong_way, connection_lost, gps_lost, trip_not_started incl. "moved without starting"),
the trip end reason (normal, auto_completed, uncertain, app_closed, device_power), the app's event log
(readiness checks, "location turned off during the trip", "started anyway", watchdog restarts, GPS restarts,
upload errors, app build), heartbeats with network state, and the upload delay of each fix
(`created_at − recorded_at`).

Trip-level measurements are extracted once, when the trip has finished, and stored permanently
(`driver_trip_scores.measures`), because the app's event log is purged after 30 days. Scores are computed from the
stored measurements, so any week can be recomputed exactly.

### 2.1 Punctuality — 25 % (owner: driver; School: bus driver)

**a. Starting on time** (absolute, 10 %). Departure from the first stop compared with the assignment's scheduled
start. If the bus never stood at stop 1 (started past it), the trip start is used.
* Late: within the grace (default 5 min) scores 100, then falls linearly to 0 at 30 min late.
* Early: leaving stop 1 more than 3 min before the scheduled time also loses points (passengers who come on time
  miss the bus): −10 points per minute beyond the grace.
* Neutralised: a delay inherited from the same person's previous trip (it ended later than 10 min before this
  start) is excused for the inherited part. A trip without a scheduled start is not measured.
* Why absolute: leaving the depot early enough is the driver's decision. A city-wide jam before the first stop is
  not excused automatically, because the driver plans the start; the admin can exclude such a day (audited).

**b. Running time between stops** (relative, 10 %). For every stretch between two consecutive reached stops:
`expected = normal × conditions`.
* *normal*: the recency-weighted median of the same stretch driven by **other drivers** in clean trips, in the same
  time-of-day and day-type bucket (the buckets of the learning ETA: night, early, am_peak, midday, pm_peak,
  evening × working day / weekend), falling back to the day type, then all days; at least 3 samples. A route
  driven by one driver only has no peer normal: then the stop timetable is used (both stops timed), corrected by
  the route's own bias against its timetable (an unrealistic timetable is the planner's fault, not the driver's),
  at half confidence. Otherwise the stretch is not measured. **A driver is never compared with himself.**
* *conditions*: how much slower or faster than their own normal the **other drivers of the same organisation**
  were within ±90 minutes of this stretch on the same day (same-route peers count three times), a shrunk
  geometric mean bounded to 0.75–2.0. A day when everyone was 40 % slower makes the expectation 40 % longer.
* Score: only time **beyond** the expectation plus a 15 % tolerance counts; 60 % excess gives 0. Being faster than
  expected earns no extra points (speed is judged separately).
* The positive fact "التزام ممتاز بالمواعيد رغم الزحام" is shown when the conditions factor was ≥ 1.2 and the driver
  stayed within the expectation.

**c. Not leaving timed stops early** (absolute, 5 %). At every stop with a timetable, leaving more than 2 min before
its scheduled time leaves passengers behind. −25 points per stop. Only stops with a timetable are measured.

### 2.2 Stop service — 18 % (owner: driver; School: bus driver)

Share of the route's stops the bus really served, from the shared stop rule (stood still at the stop, with the
route line; the same decisions the live system makes).
* visited = served; **skipped** (never came near) = missed; **passed** (drove by without stopping) = missed by
  default in Schools (every stop has registered students) and half missed at Universities (a university bus may
  drive past an empty stop). Configurable.
* Neutralised: a stop "skipped" while the phone had no GPS (a gap of more than 90 s between the previous and the next
  decided stop) is **unverifiable** and not counted. Stops after an early end are counted under trip discipline,
  not twice. Low-confidence stops are counted as visited (the rule already decided).
* Why absolute: serving the stops is the job; whether others also skipped a stop does not excuse it.
* Dwell length is **not scored**: a long wait is often a late passenger, a short one often an empty stop, and the
  data cannot tell which. It stays visible in Trip debug.

### 2.3 Safety: speeding — 25 % (owner: driver; School: bus driver)

Absolute. Limit = the organisation's speeding threshold from Edit Logs when set, otherwise the evaluation default
(80 km/h; bounds 40–140).
* An **episode** counts only when the speed is confirmed: the phone's speed reading is above the limit **and** the
  speed implied by the positions over the same interval agrees (≥ 90 % of the limit), on at least 2 consecutive fixes
  or for at least 8 s. Production data shows why: real trips contain single readings of 150–396 km/h from old
  builds; counting those would punish drivers for a phone glitch.
* Severity by the highest confirmed speed: up to +10 km/h minor (1 point), +10 to +25 serious (3), above +25
  severe (6); +1 point per extra minute above the limit. Trip score = 100 − 12 × points (0 floor).
* **Never excused by peers**: 120 km/h is dangerous even if others drove 130.
* Severe repeat cap: two or more severe episodes within 14 days cap the rating at 3 stars, whatever the rest
  (configurable). One severe episode alone does not cap; it shows clearly in the explanation.
* Harsh braking / acceleration: **not scored**. At one fix every 5–10 s a firm normal stop (50 → 0 km/h in 5 s,
  2.8 m/s²) and a harsh one (in 2.5 s) look the same; Doppler speed noise adds to it. It needs 1 Hz fixes or the
  accelerometer — listed as a next step.

### 2.4 Route adherence — 10 % (owner: driver; School: bus driver)

Off-route episodes (the existing detector: farther than the org's distance from the route line for longer than its
duration) and wrong-way episodes (≥ 80 m backwards along the route line).
* −25 per unexcused off-route episode, −15 per wrong-way episode, −2 per minute off the route beyond 2 minutes.
* Neutralised: a deviation at a place where **another driver of the same organisation** also deviated on the same
  day (within 300 m) is a road closure or diversion and is excused. A trip without a usable route line is not
  measured (the detector falls back to stop distances, which is too noisy to judge people).

### 2.5 Trip discipline — 12 % (owner: driver; School: supervisor)

Per trip, 100 minus deductions:
* **Ended early** (−60): the driver pressed End Trip with route stops still ahead (not reached, not passed).
* **Forgot to end** (−40): the trip was closed by the system after silence (`uncertain`, `app_closed`);
  the phone ran out of power (`device_power`) −20.
* **Automatic end** (−5 by default, 0–20): the system ended the trip at the last stop. This is a designed feature,
  so the deduction is small; it exists because ending the trip yourself confirms that every passenger is off. A
  tip appears when most trips end automatically.
* **Started without the readiness check passing**: "Start anyway" with must-fix items (−30); warnings left (−10).
  Only measured for app builds that run the check (1.3.0 and later).
* **Moved without starting the trip** (−30): the app saw the bus leave stop 1 without a trip (existing log point).
* **Missed trip**: an assignment whose time passed with no trip at all counts as one trip with discipline 0 and
  start 0 — unless the admin excludes it (audited) or the trip was cancelled by staff.
* Automatic start is a feature and never costs anything.

### 2.6 Phone and tracking reliability — 6 % (owner: driver; School: supervisor)

Two kinds of loss are measured per trip: **no position recorded** (gaps > 2 min between accepted fixes) and
**positions sent late** (fixes that reached the server > 60 s late, i.e. the bus looked offline to parents).
Each loss episode is attributed, in this order:

| Attribution | Evidence | Counted |
|---|---|---|
| deliberate | the app reported "location turned OFF" or "location access removed" during the trip; the driver closed the app; the phone reported a mock location | −40 per episode (power saving turned on: −15) |
| our fault | an app build with a known tracking fault (builds 1–3: the November zero-fix bug and the debug-signed build); a watchdog restart or a GPS-stream restart by the app; upload errors from our server (HTTP 5xx); a time when most running trips of all organisations went silent together (server outage) | never |
| coverage dead zone | at least two episodes of the same kind by **other drivers** of the same organisation within 500 m, or the same place on three different trips with no deliberate signal (a place where his phone always loses signal is a place) | never |
| unexplained | none of the above | relative: his share of trip time lost compared with the organisation's typical share; only the part above 1.5 × the typical share counts, at most −30 |

So a dead zone or an app fault costs nothing, a deliberate switch-off always costs, and a phone that keeps losing
the signal everywhere costs a little, only when it is clearly worse than everybody else's.

### 2.7 Consistency — 4 % (owner: both)

Spread of the person's per-trip total scores over the window (recency-weighted median absolute deviation × 1.48):
100 − 2 × spread (0 floor). A reliable driver is predictable. Needs at least 5 scored trips.

### 2.8 Considered and not scored (and why)

| Idea | Decision |
|---|---|
| Harsh braking / acceleration | Not reliable at 5–10 s fixes (see 2.3). Next step: 1 Hz bursts while moving, or the accelerometer. |
| Dwell length | Ambiguous (late passenger vs empty stop). Shown, not scored. |
| Idling with the engine on | No engine data. |
| Phone use while driving | No sensor data; would also be intrusive. |
| Attendance taking (School) | It is the supervisor's administrative task, already tracked on the Attendance page. Next step: include it in the supervisor's discipline. |
| Passenger complaints (Parent reports) | Unverified and could be abused; shown to the admin, not scored. |
| Long unplanned stops | A jam and an errand look the same from GPS. Shown in Logs, not scored. |

## 3. Fairness

* **Which trips count.** Excluded entirely (not scored for anyone): marked "رحلة تجريبية", qa_ accounts, cancelled
  trips, simulated trips (emulator location, constant speed, constant accuracy) — the ETA cleaning rules
  (`eta_learn.assess_trip`), reused, not copied. Excluded by an admin for scoring (with a reason, audited).
* **Poor data**: trips with `poor_gps` or `far_from_route` are not used for the GPS-based criteria (running time,
  stops, speeding, route) — not enough evidence to judge. Discipline and tracking still count, so turning the
  location off can never hide a trip from the evaluation.
* **Mock location on a real account** (≥ 10 % mocked fixes, not simulated otherwise): GPS-based criteria are not
  used (positions cannot be trusted) and tracking reliability scores 0 for that trip.
* **Peers**: same organisation only; same route first (weight 3), then any route at the same time of the same day.
  Fallbacks are stated in the explanation ("compared with the timetable", "not measured yet").
* **Harder routes**: the normal for a stretch comes from that stretch, so a long, congested route has a long normal.
  Absolute criteria do not depend on the route.
* **Minimum data**: at least 5 scored trips on at least 2 different days in the window (configurable 3–30); until
  then the person is "قيد التقييم" with progress ("٣ من ٥ رحلات").
* **Shrinkage**: each criterion score = (n × own average + 3 × 85) / (n + 3), where n is the recency-weighted number
  of trips that measured it. A new driver starts at a neutral 85 in every criterion; after 3 trips he is halfway to
  his own record, after 12 trips at 80 %.
* **Recency**: trips in an 8-week window (4–12), weight halving every 3 weeks (1–8).
* **Admin exclusion**: any trip or missed assignment can be excluded from the evaluation with a reason. The row keeps
  who, when and why; restoring keeps the history (never deleted). The driver detail lists excluded trips.

## 4. The score

* Per trip and criterion: a score 0–100 or "not measured".
* Per person and criterion: recency-weighted average over the window, shrunk toward 85.
* Total (0–100) = weighted average of the criteria that have evidence; weights of unmeasured criteria are shared
  among the others, and the explanation says which were not measured.
* Stars (half stars): 90+ → 5, 85+ → 4.5, 80+ → 4, 74+ → 3.5, 67+ → 3, 60+ → 2.5, 52+ → 2, 44+ → 1.5, below → 1.
  The severe-speeding cap (2.3) applies after.
* Ranking: rated people of the same organisation (and, in Schools, the same role), by score; ties by more trips.
* Trend: this week's score minus the score two weeks earlier (both rated): ≥ +2 up, ≤ −2 down, otherwise steady.
* History: a row per person per week (Saturday to Friday, the Egyptian week) and per day with trips. Past weeks are
  stored with the settings fingerprint and rule version they were computed with, so a past week can be recomputed
  exactly from the stored trip measurements.

### Configuration (`organizations.log_settings.driver_scoring`, every value clamped to safe bounds)

* Presets: **balanced** (default), **safety first** (speeding 35, route 12, stops 18, punctuality 18 …),
  **punctuality first** (punctuality 38, stops 22, speeding 20 …). Advanced: every weight 0–50 (total normalised),
  speed limit 40–140, start grace 0–20 min, late-to-zero 10–90 min, stop-pass weight 0–1, minimum trips 3–30,
  window 4–12 weeks, half-life 1–8 weeks, shrinkage 1–10 trips, automatic-end deduction 0–20, severe cap on/off.
* Driver visibility: see own score (default on), see own rank (default off), leaderboard of the top 3 (default off).

## 5. Explainability

* Each trip stores **facts**: `{code, criterion, impact, params, at}` (e.g. `speeding_episode` with max 98 km/h,
  limit 80, 40 s; `stop_skipped` with the stop name; `late_start` 12 min; `delay_excused_traffic` with the
  conditions factor), and **decisions**: plain sentences of what the scoring did with the trip ("Running time not
  measured: no other driver has driven this route yet", "Gap of 4 min near X excused: coverage dead zone (3 other
  drivers)").
* Per person: impact of each criterion = weight × (score − 85). The top positive and top negative criteria become
  sentences from the facts of the window: "تجاوز السرعة المسموح بها ٣ مرات هذا الأسبوع (أعلى سرعة ٩٨ كم/س)",
  "التزام ممتاز بالمواعيد رغم الزحام", "خدم جميع المحطات في ١٢ رحلة". One headline sentence per person for the
  ranking; the full breakdown, the trips behind every number and the excluded trips behind a click.
* Trip debug shows, per trip, how it affected each criterion and every scoring decision.
* All text in simplified formal Arabic and formal English, Arabic numerals in Arabic, correct agreement
  ("مرة واحدة / مرتين / ٣ مرات / ١١ مرة").

## 6. Motivation and privacy

* Drivers see their own stars, score, trend, up to three strengths and one to three concrete tips (for example
  "حافظ على سرعة لا تتجاوز ٨٠ كم/س"), and which trips helped or hurt. Wording is respectful: tips, never blame; no
  red verdicts on the driver's own screen.
* No rank and no leaderboard by default: a bottom rank published to colleagues humiliates and does not improve
  driving. An organisation can switch on "show my rank" and/or a leaderboard that lists **only the top 3** and the
  driver's own position — never the bottom of the list.
* "قيد التقييم" explains how many trips are still needed.
* Admin-only: the full ranking, the people needing attention, exclusions. In Schools, supervisors see their own
  (trip-handling) evaluation; bus drivers have no app account.

## 7. Where it runs (no new pipeline, no new service)

* Backend only: `driver_scoring.py` (pure rules, tested), `driver_scoring_runtime.py` (database), the existing
  30 s lifecycle sweeper calls `driver_scoring_runtime.sweep()` after the ETA learner (throttled: measures a few
  finished trips per minute, then recomputes the affected organisations' current week).
* Migration 055: `driver_trip_scores`, `driver_scores`, `driver_score_exclusions` (additive, RLS on, service role
  only, safe to run twice). Settings need no column.
* API `routers/scoring.py`; dashboard page "تقييم السائقين" (replaces the School-only Performance page and keeps its
  per-trip data), Overview highlight, printable weekly report, Settings section; driver app screen "تقييمي".
* Email: the platform has no email sender (report schedules are stored but never sent). The weekly report is a
  printable page with "save as PDF"; no new email service is added.

## 8. Changes made while building (kept up to date)

* **Repeated problems weigh more (STRICTNESS = 2).** A plain average of per-trip scores put everyone between 85 and
  100: a driver late on 40 % of trips still had 4.5 stars. A criterion's score now falls two points for every point
  its (shrunk) trip average loses; the neutral prior stays 85 in the final scale. One bad trip in twenty still costs
  little (a 0 among nineteen 100s: 95 → 90).
* **The severe-speeding cap limits the score (65), not only the stars**, so it also moves the ranking (a driver at
  120 km/h must not rank above a careless one), and it counts **trips** with severe speeding, not episodes: one
  disastrous trip with two severe episodes no longer caps a good driver (found by the backtest).
* **Speeding episodes merge across dips shorter than 20 s.** A stretch hovering around the limit split into several
  episodes (found on real and simulated trips).
* **Running time is judged only against other drivers.** The timetable fallback (with the route's own bias) reduces to
  comparing a lone driver with himself, so it was dropped: with no peer on the route, running time is "not measured".
* **A missed trip counts only for discipline** (we cannot know whether the bus ran without the app), for the person
  holding the phone (the supervisor in Schools).
* "Unexplained extra time between stops" is reported from one full minute; trips with "most remarks" are those under
  95.
* Sentences say "in the last 7 days" (what the count really covers), not "this week".
