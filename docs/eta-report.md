# Learning ETA — backtest report

Written 2026-11-30. Code: `feat/route-eta` (both repos). Reproduce with
`cd fleet-management && venv/Scripts/python.exe tests/eta_backtest.py --weeks 8`.

## In plain words

* **The arrival time a passenger sees is now one prediction made on the server.** It is a blend of three
  estimates: the bus's current position on the route and its speed, Mapbox live traffic, and what this
  route's real past trips took on each stretch and at each stop (by time of day; Friday and Saturday are
  the weekend).
* **The blend is decided by measured accuracy, not a fixed rule.** Every arrival is compared with what
  was predicted 30, 15, 10 and 5 minutes earlier. A source that has been more accurate on that route, and
  at that stop and time of day, counts for more. Each source's own systematic bias is also corrected.
* **The backtest shows it learns.** On a simulated route with rush hours, a recurring 4-minute delay at a
  university gate, a stop with long boarding, random traffic jams and test trips mixed in:
  * week 1, with Mapbox alone in practice: **75 %** of arrivals within ±2 minutes;
  * week 8: **91 %** (average error 59 s, down from 88 s);
  * the system's own learning overtakes Mapbox from **week 2–3** and stays ahead (week 8: 91 % against
    82 %).
* **Test and simulated trips do not teach the system.** All 22 test trips were excluded automatically
  (emulator, qa_ account) or by the admin flag "رحلة تجريبية". Had they been used, the learned time for
  the university-gate stretch on working days would have dropped from 293 s to 168 s, which is wrong.
* **A live jam moves the ETA within about 3 minutes.** Before that nothing can know how long the jam will
  last (see the incident trace below).
* **Real data so far:** 6 of the 44 trips in production qualify as real evidence. The others are
  emulator, qa_ or poor-GPS trips, or reached fewer than two stops. That is not enough to trust any
  stretch yet: a stretch needs 5 samples. Until then the ETA runs on live position + Mapbox, and it
  starts learning from the first real trips that run on version 1.5.0.

## 1. Data cleaning — which trips may teach (eta_learn.assess_trip)

A finished trip teaches the model only if none of these apply. Each exclusion is stored with its reason
(`eta_trip_log`), shown to the platform team on the ETA accuracy page and per trip in Trip debug.

| Code | Rule | Plain text shown |
|---|---|---|
| marked_test | admin set "رحلة تجريبية" (History or Trip debug) | Marked as a test trip by an admin. |
| qa_account | org slug `qa-…`, or driver / route / bus name or email starting `qa_` | Test (qa_) account, route or bus. |
| not_completed | cancelled or not finished | The trip did not finish normally. |
| mock_location | ≥ 10 % of fixes flagged by the phone as mock location (`location_pings.mocked`, app ≥ 1.5.0) | The phone used a mock location. |
| emulator_location | any accepted fix within 5 km of a known emulator default location (Mountain View, Los Angeles, San Francisco) | Positions from an emulator default location. |
| far_from_route | median distance of the fixes to the route's stops > 50 km | Positions far from the route. |
| constant_speed | ≥ 20 moving fixes and speed variation < 2 %, or one exact speed value on ≥ 50 % of them | Unnaturally constant speed (simulated). |
| constant_accuracy | the same reported accuracy on ≥ 90 % of ≥ 20 fixes | Identical GPS accuracy on almost every fix (simulated). |
| poor_gps | < 20 accepted fixes, median accuracy > 50 m, > 30 % fixes rejected, or gaps > 2 min covering > 40 % of the trip | Poor GPS data. |
| too_few_stops | fewer than two stops reached with times | Fewer than two stops reached with times. |
| outlier_trip | ≥ 50 % of its stretch / stop times are statistical outliers | Most of its times are far from normal. |

Individual times are also cleaned. A sample is an outlier when it is implausible (> 100 km/h, < 2 km/h
over > 200 m, a stretch > 3 h, a dwell > 20 min) or its robust z-score exceeds 3.5. The z-score is
0.6745·|log x − median| / MAD within its stretch or stop (≥ 5 samples). Outliers stay stored and
flagged, but never enter the statistics.

## 2. Learning (eta_learn)

* Samples: travel time of every stretch between consecutive reached stops, and the dwell at each
  intermediate stop where the bus really stopped. They are extracted by replaying the trip's accepted
  fixes through the **same shared stop rule** (with the route line) that decides stops live.
* Buckets: time of day in Cairo (night, early, am_peak 07:00–09:30, midday, pm_peak 13:30–17:00,
  evening) × type of day (working day / weekend: Friday + Saturday).
* Statistics: recency-weighted quantiles (half-life 4 weeks): median, p25, p75, p90. Never a plain
  average.
* Trust: a bucket is used only with ≥ 5 samples (≥ 3 effective after recency weighting). Otherwise the
  lookup falls back to the type of day, then to all days, and never to another route. Routes belong to
  one org, so University and School data never mix.

## 3. Prediction (eta_predict) — layered and self-weighting

For every stop ahead: **live** (remaining distance along the route at the current speed), **Mapbox**
(driving-traffic legs, cached: the current leg every 3 min, stop-to-stop legs every 20 min, max 30
requests per bus per hour, 50 000 per month) and **history** (learned stretch + dwell medians).

* Calibration: each source's measured bias for this route → stop → stop at this time of day is removed,
  each level shrunk toward the one above while it has few measurements.
* Weights ∝ σ⁻⁴, where σ is the source's measured error after bias removal on this route, stop and time
  of day. A source more than twice as wrong as the best one is left out of the blend for that stop, but
  is still recorded and measured, so it can come back.
* Unusual delay: when the bus is behind its usual progress on a stretch by ≥ max(2 min, half the usual
  stretch time) and slower than half the usual speed, the expected extra delay is added at once. That
  extra equals the time already lost (capped at twice the usual stretch). Later stretches get up to +25 %.
* Passengers see one clear time; "حوالي" / "about" when the spread is > 2 min, > 25 % of the time left,
  or when only the live estimate is available.

## 4. Backtest results (8 simulated weeks, 96 real + 22 test trips, the real pipeline)

Share of arrivals predicted within ±2 minutes (average absolute error in seconds), all four horizons
(30 / 15 / 10 / 5 min before arrival):

| Week | Mapbox | Our learning (history) | **Shown to users (blended)** | Live speed only | Blended if test trips had been learned |
|---|---|---|---|---|---|
| 1 | 74.0 % (88) | 52.9 % (172) | **74.9 % (88)** | 58.6 % (172) | 73.5 % (100) |
| 2 | 78.2 % (95) | 76.4 % (102) | **79.2 % (93)** | 57.9 % (160) | 80.6 % (86) |
| 3 | 85.8 % (54) | 91.9 % (51) | **90.0 % (48)** | 69.7 % (132) | 88.6 % (55) |
| 4 | 82.5 % (68) | 93.5 % (45) | **89.9 % (51)** | 66.4 % (146) | 93.1 % (50) |
| 5 | 73.6 % (86) | 86.1 % (63) | **80.6 % (68)** | 65.7 % (145) | 84.7 % (63) |
| 6 | 77.0 % (87) | 90.1 % (59) | **88.3 % (64)** | 59.2 % (163) | 90.6 % (60) |
| 7 | 76.7 % (95) | 86.5 % (71) | **85.6 % (74)** | 63.7 % (170) | 86.5 % (73) |
| 8 | 81.8 % (82) | 91.1 % (58) | **90.7 % (59)** | 60.7 % (154) | 89.3 % (61) |

10 minutes before arrival (the horizon shown on the Reports page): blended 69 % → 95 %, Mapbox 69–85 %,
learning 41 % (week 1) → 97 % (week 8).

**Learning curve.** History starts poor (week 1: few trusted stretches) and overtakes Mapbox in week 3.
It wins because it learns the recurring patterns Mapbox cannot know: the gate (learned 293 s on working
days vs 110 s at weekends) and the long-boarding stop (228 s on working days). The blend follows the
better source automatically: week 1 it is at Mapbox's level, from week 3 it is close to the learning.
Weeks 5 and 7 dip for every source: those weeks had more random jams.

**Pollution.** 22 test trips (11 emulator runs at a constant 90 km/h and 11 driver-training runs with
10-minute stops), 6 of them in the first week when real data is scarcest:

* all excluded by the cleaning rules (emulator: qa_account + constant_speed + constant_accuracy;
  training: marked_test);
* had they been learned, the gate stretch on working days would read **168 s instead of 293 s**. The
  emulator's fast runs fill the non-rush buckets and drag the median down. With plain averages instead of
  medians, the dwell at stop 2 would read 128 s instead of 61 s, and at the long-boarding stop 276 s
  instead of 229 s;
* the blended accuracy changed little (± 1–3 points) because the medians and the per-time buckets are
  robust. The cleaning keeps the learned numbers themselves right, and those are what the dashboard shows
  and what later routes reuse.

**Live incident** (Thursday 07:00 trip, a 7.7-minute jam starting 07:37:58 on stretch 7 → 8). Error of
the ETA shown for stop 8, minus = predicted too early:

| Time | ETA error | |
|---|---|---|
| 07:37:43 | −7.6 min | the jam has not started |
| 07:38:47 | −6.7 min | jam 1 min old: looks like a red light |
| 07:39:51 | −5.8 min | |
| 07:40:52 | −1.9 min | **delay detected** (2.9 min in), ETA moved 4 min later at once |
| 07:41:53 | +0.3 min | |
| 07:44:57 | +6.6 min | the jam lasts as long as it already has: the estimate overshoots near its end |
| 07:46:01 | +0.2 min | moving again: back to normal |

Limit: the length of a jam cannot be known from the bus alone. Mapbox's live traffic helps more in
reality than in this simulation, which only shows Mapbox 60 % of a jam, 4 minutes late.

## 5. Real past trips (production, read-only)

Backfill on 2026-11-30 (`python -m eta_learning --backfill`, writes only to the new ETA tables; the
fingerprints of trips, pings, stop visits, profiles, organizations, alerts, assignments, routes and stops
were identical before and after):

| Org | Module | Trips | Learned | Samples |
|---|---|---|---|---|
| acme-bus-co | University | 16 | 5 | 24 |
| engy | University | 7 | 1 | 1 |
| qa-longrun-uni | University | 5 | 0 (qa_) | 0 |
| school-test | School | 16 | 0 | 0 |

Exclusion reasons (a trip can have several): poor_gps 23, too_few_stops 13, far_from_route 7,
emulator_location 7, constant_speed 5, qa_account 5. No stretch has 5 samples yet, so the history layer
is not trusted for any real route today. It starts with the first real 1.5.0 trips and the accuracy page
will show the real learning curve.

## 6. Where the numbers appear

* Super admins: **Dashboard → ETA accuracy** (`/dashboard/eta-accuracy`). It shows the headline share
  within ±2 min, ours vs Mapbox vs blended, the weekly trend, the horizons, routes with learning progress
  and per-stop accuracy, and the trips left out with their reasons.
* Org admins: **Reports** shows one line, "دقة مواعيد الوصول المتوقعة: 87 %" with a trend arrow. It shows
  "جارٍ جمع البيانات" until 30 arrivals have been measured.
* **Trip debug**: per stop, predicted vs actual in plain words, plus whether the trip teaches the model.
  The "رحلة تجريبية" switch is here and in History.
