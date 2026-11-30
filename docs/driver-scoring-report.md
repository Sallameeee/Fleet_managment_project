# Driver evaluation — backtest and real-data report

Written 2026-11-30. Design: `docs/driver-scoring-design.md`. Reproduce:

```
cd fleet-management
venv/Scripts/python.exe tests/scoring_backtest.py --weeks 8 --json ../qa/out/scoring_backtest.json
venv/Scripts/python.exe ../qa/replay_scoring.py          # real trips, READ-ONLY
```

## In plain words

* **Every finished trip is checked automatically** and each driver gets a score out of 100 and one to five stars.
  It looks at starting on time, driving time between stops, stopping at every stop, speed, staying on the route,
  starting and ending the trip properly, and keeping the phone tracking.
* **Traffic is not the driver's fault.** Driving time is compared with what other drivers needed on the same road at
  the same time of day. In the simulation, on heavy-traffic days good drivers kept 96 points for driving time; judged
  without this comparison they would have dropped to 59.
* **Choices are never excused.** Speeding, skipping stops, leaving the route and ending trips early always count, even
  when everyone did it. On the simulated day when every driver sped on the ring road, all 6 trips were penalised.
* **Phones and coverage are judged fairly.** Signal losses in a place where other drivers also lose it, app faults
  and our own server outage never counted (100 losses excused); every deliberate "location off" counted (6 of 6).
* **The ranking recovered the true quality of the simulated drivers exactly** (excellent, good, good with one bad
  trip, average, careless, dangerous), from week 2 onwards almost every week, and every week from week 5.
* **Small samples are handled carefully.** A new driver with 3 trips stays "قيد التقييم"; one disastrous trip moved a
  good driver from 5 to 4.5 stars, not to the bottom; a problem that repeats (speeding on a third of the trips) shows
  clearly.
* **Real data today:** 44 finished trips in production. The evaluation reads them correctly (test, emulator and
  simulated trips are excluded; the November zero-fix trips are recognised as our app's fault), but there are not yet
  enough real trips in the last 8 weeks to rate anyone. Ratings will appear as real trips accumulate (5 trips on 2
  days per person).

## 1. The simulation

`tests/scoring_backtest.py` simulates a University organisation for 8 weeks and runs every trip through the **real
pipeline**: noisy GPS fixes (`tests/gps_sim.py`: 9 m position noise, speed noise, 5 s cadence) → GPS gate → the shared
stop rule with the route line → `driver_scoring.extract_measures` → `driver_scoring.evaluate` at the end of every week.

* 3 routes: A and B ordinary, **C harder** (longer stretches, slow roads all day, a recurring jam). Route A has a stop
  timetable for the morning shift.
* 6 regular drivers rotate over routes and shifts week by week; a **new driver** covers 3 trips in the last week.
* **Heavy-traffic days** (city-wide ×1.5, one a week), a **ring-road day** when every driver sped, a **coverage dead
  zone** on route B (every phone sends late there), **app faults** (watchdog restarts with 3-minute gaps on any phone,
  6 % of trips), a **server outage** morning, **test trips** every week (an emulator run with a qa_ account and a
  training run marked "رحلة تجريبية").

Driver profiles (truth): excellent; good; good with **one disastrous trip** in week 5 (28 min late, 2 stops skipped,
ended early, location off, severe speeding); average (speeding on ~30 % of trips, late starts, passes stops); careless
(late starts, slow, skipped stops, ends early, forgets to end, location off); dangerous (punctual, but speeding at
102–125 km/h on 75 % of trips, leaves timed stops early).

## 2. Results

Ranking at the end of each week (score, stars):

| Week | 1st | 2nd | 3rd | 4th | 5th | 6th | Spearman vs truth |
|---|---|---|---|---|---|---|---|
| 1 | excellent 93.6 (5) | good 88.1 (4.5) | average 84.4 (4) | good-one-bad 79.0 (3.5) | careless 76.8 (3.5) | dangerous 65 (2.5) | 0.94 |
| 2 | excellent 95.0 (5) | good 92.2 (5) | good-one-bad 91.3 (5) | average 81.2 (4) | careless 75.0 (3.5) | dangerous 65 (2.5) | 1.00 |
| 3 | excellent 95.8 | good 93.5 | good-one-bad 93.2 | average 84.0 | careless 74.0 | dangerous 65 | 1.00 |
| 4 | excellent 95.7 | good-one-bad 93.5 | good 91.1 | average 79.6 | careless 72.1 | dangerous 65 | 0.94 |
| 5 | excellent 96.1 | good 92.8 | good-one-bad 85.7 (4.5) | average 79.6 | careless 69.2 | dangerous 65 | 1.00 |
| 6 | excellent 96.5 | good 91.5 | good-one-bad 86.8 | average 80.5 | careless 71.6 | dangerous 65 | 1.00 |
| 7 | excellent 97.0 | good 90.8 | good-one-bad 87.6 | average 80.8 | careless 72.2 | dangerous 65 | 1.00 |
| 8 | excellent 97.2 (5) | good 90.4 (5) | good-one-bad 89.7 (4.5) | average 79.9 (3.5) | careless 70.5 (3) | dangerous 65 (2.5) | 1.00 |

Week 1 swaps are expected: only 5 trips each, all shrunk toward the neutral value. "dangerous" is held at 65 by the
severe-speeding cap from week 1.

Final week, per criterion (0–100):

| Driver | Start | Driving time | Early departures | Stops | Speed | Route | Discipline | Tracking | Consistency |
|---|---|---|---|---|---|---|---|---|---|
| excellent | 97.9 | 97.2 | 92.9 | 97.9 | 96.7 | 97.9 | 96.2 | 97.9 | 100 |
| good | 93.1 | 91.4 | 93.8 | 96.9 | 78.0 | 95.4 | 91.8 | 97.9 | 96.7 |
| good, one bad trip | 92.9 | 95.6 | 90.9 | 96.3 | 76.0 | 96.9 | 88.3 | 96.3 | 97.9 |
| average | 83.4 | 81.6 | 92.3 | 95.0 | 53.4 | 94.1 | 84.1 | 90.0 | 85.2 |
| careless | 36.6 | 28.0 | 93.1 | 85.3 | 75.5 | 89.7 | 60.7 | 93.6 | 82.8 |
| dangerous | 97.2 | 97.8 | 27.6 | 94.1 | 0.0 | 93.4 | 89.6 | 97.9 | 94.4 |

### The ten checks (all PASS)

| Check | Result |
|---|---|
| The ranking recovers the true quality order | PASS — exact order, Spearman 1.00 |
| The ranking is stable | PASS — Spearman 0.94–1.00 from week 4 |
| Traffic days do not punish | PASS — good drivers' driving time 96.1 on heavy days vs 98.1 on normal days; **without** the peer conditions factor it would be 59.1 vs 99.8 |
| The harder route does not punish | PASS — the same drivers score 95.6 on route C vs 98.7 on A/B |
| Dead zones and app faults are not counted; deliberate location-off is | PASS — 76 dead-zone losses and 24 app-fault / outage losses excused (23 faults planned); 6 of 6 deliberate switch-offs counted; no excellent/good trip lost tracking points |
| Speeding is never excused by peers | PASS — on the day every driver sped, 6 of 6 trips were penalised |
| A new driver stays "قيد التقييم" | PASS — 3 trips: "قيد التقييم: ٣ من ٥ رحلات" |
| Test trips are ignored | PASS — 32 of 32 excluded |
| One bad trip does not destroy a good driver | PASS — the disaster trip scored 40, the driver stays 4.5 stars, rank 3, 10 points above "average" |
| A consistent problem shows | PASS — "average" (speeding on ~30 % of trips) gets speeding as the top negative; "dangerous" is capped and explained: "تجاوز السرعة المسموح بها ٦ مرات خلال آخر ٧ أيام (أعلى سرعة ١٣٦ كم/س)" |

These checks run in CI: `tests/test_driver_scoring.py::Backtest`.

## 3. Real trips, replayed read-only

`qa/replay_scoring.py` measured all 44 finished production trips through the same code (only SELECTs; raw positions
are never printed). The replay uses a 30-week window to see every real trip; the live evaluation uses 8 weeks.

| Organisation | Module | Trips | Excluded (why) | Scored | People |
|---|---|---|---|---|---|
| acme-bus-co | University | 16 | 1 (constant speed: simulated) | 15 | 1 rated (12 trips, 84.3, 4 stars), 3 under evaluation |
| engy | University | 7 | 3 (emulator location) | 4 | 1 under evaluation (4 trips) |
| qa-longrun-uni | University | 5 | 5 (qa_ account, emulator, constant speed) | 0 | none |
| school-test | School | 16 | 4 (emulator, constant speed) | 12 | supervisor rated (12 trips, 86.5, 4.5 stars); 1 bus driver and 1 supervisor under evaluation |

What the real data showed, and what changed because of it:

* **Speeding must be confirmed by positions.** Old real trips contain single phone speed readings of 150–396 km/h.
  Requiring the phone's speed **and** the distance between positions to agree, on 2 fixes or 8 s, removes them. On
  the acme July trips the positions themselves move at 120–150 km/h (an early pre-release build without accuracy
  readings, possibly a route-playback test), so those are reported, with an admin able to exclude them; they are 5
  months old and outside the live 8-week window.
* **One fast stretch counted several times.** A stretch hovering around the limit split into several episodes every
  time a reading dipped just below it. A dip shorter than 20 s now keeps the episode together (acme: 20 → 17 episodes;
  in the simulation the "good" driver's speed score rose from 70 to 78).
* **Our own fault is recognised.** The 24 Nov trips with zero fixes (the old app's bug, `docs/tracking-fix-progress.md`)
  are excused as "before the tracking fixes"; 28 such losses in total.
* **Schedules in test organisations are often not the trip's real time** (9 + 4 trips more than 3 hours from their
  assignment's start): the start is not judged then, rather than calling the driver hours late.
* **Missed trips**: 1 (acme) and 2 (school-test) assignments in the past with no trip at all.
* With the live 8-week window nobody is rated in production yet: the only real trips since October are 3 (22 and 24
  November). Ratings will appear as trips on 1.5.0+ builds accumulate.

## 4. Where it appears

* Dashboard → **تقييم السائقين / Driver evaluation** (`/manager/evaluation`, permission view_reports): the ranking with
  stars, score, trend arrow and one sentence per person; "قيد التقييم" with progress; School: tabs Bus drivers /
  Supervisors / Trip log (the former Performance page, its data kept).
* Person page: what goes well, what to improve, the tips the driver sees, score over the weeks, the breakdown by
  criterion (each opens the trips behind it), best trips and trips with most remarks, every trip with its facts and the
  evaluation's decisions, audited **exclude from the evaluation** with a reason (restorable).
* **Weekly report** (`/manager/evaluation/report`): one printable A4 page, print or save as PDF from the browser.
* **Evaluation settings**: three presets, three visibility switches, main limits; advanced weights and thresholds,
  every value clamped by the server.
* **How the evaluation works**: seven short paragraphs for admins and for a driver who disagrees.
* **Today** and **Overview**: best of the week and who needs attention; Overview's "top driver" shows the score.
* **Trip debug**: how the trip affected the evaluation.
* Driver app 1.6.0: Profile → **تقييمي**.

Screenshots: `C:\Users\ibrah\RouteMind_DEMO\screens_scoring\` (dashboard `dash_*`, app `app_*`, the report as
`weekly_report_ar.pdf` / `weekly_report_en.pdf`), from `qa/scoring_demo_server.py` (the backtest's simulated weeks on
an in-memory database; no production data).

## 5. Limits and next steps

* Harsh braking is not scored: fixes every 5–10 s cannot tell a firm stop from a harsh one. Next: 1 Hz bursts while
  moving, or the accelerometer.
* When only one driver ever drove a route, driving time is not judged (a driver is never compared with himself).
  The more drivers share routes, the more this criterion says.
* Dwell length, long unplanned stops and parent reports are shown but not scored (ambiguous evidence).
* No email: the platform has no email sender (report schedules are stored but never sent). The report is printed or
  saved as PDF from the dashboard.
* Attendance taking could join the supervisor's discipline in Schools.
