# dispatch_engine

Prepares a full day for every driver of an employee-transport company: which trips he drives, in which order and when,
what stays open and why, and how many outside vehicles the open trips need. Plain Python structures (or their JSON) in and
out. No database, no web framework.

```python
from dispatch_engine import plan_day, replan, candidates, check_plan, windows_for_day, InputError

day = {
    "sites": [{"id": "s1", "name": "Office park", "lat": 30.05, "lng": 31.05}],
    "zones": [{"id": "z1", "name": "Zone A", "lat": 30.10, "lng": 31.20}, {"id": "z2", "name": "Zone B", "lat": 29.95, "lng": 31.25, "far": True}],
    "buses": [{"id": "b1", "name": "11"}, {"id": "b2", "name": "12"}],
    "drivers": [
        {"id": "d1", "name": "Driver 1", "bus": "b1", "home": {"lat": 30.09, "lng": 31.19}, "windows": windows_for_day((480, 540), 1200)},
        {"id": "d2", "name": "Driver 2", "bus": "b2", "windows": windows_for_day(1140, 2040, place="s1")},      # 7 PM to 10 AM
    ],
    "trips": [
        {"id": "t1", "site": "s1", "direction": "in", "zones": ["z1"], "shift_min": 540, "riders": 5},
        {"id": "t2", "site": "s1", "direction": "out", "zones": ["z2"], "shift_min": 1380, "riders": 2},
    ],
}
plan = plan_day(day)                                                        # DayPlan; plan.to_json() to store it
who = candidates(day, plan, "t1")                                           # the best three, and why the others cannot
new = replan(day, plan, {"kind": "driver_absent", "driver": "d1"}, now_min=360)
new.moves, new.drivers                                                      # only what differs; keep new.day and new.plan for the next change
```

## Time

Every time is in minutes from 00:00 of the plan day, so 2 AM after it is 1560. `shift_min` is when the shift starts (`in`)
or ends (`out`); when the vehicle may start follows from the settings, or give `earliest_start` and `latest_start` yourself.

**A driver's hours are shift hours, not clock hours.** "From 8 to 8" means that his first trip is the arrival of the 8 o'clock
shift (he sets off long before 8) and his last one the departure of the 8 PM shift, or an arrival of the 9 PM shift
(`arrival_after_end_min`). "8 or 9" is a pair: the wider choice is allowed, the narrower preferred. `end_exact` closes the
extra hour at the end.

A day driver's first hour is his first arrival. The departure one hour before it belongs to him too: he brings the people of 8 o'clock, then
takes home those who finished at 7. So a morning departure with a `worth` below 1 (the last
hours of the sheet before) may be 60 minutes earlier than `from_shift`. These trips prefer whoever they fit: the night driver until he ends, and the day driver one hour before his usual first
arrival (`Weights.early_home`). They are not counted in the number of trips he usually has, so they cost him no later trip. The arrivals of
7 to 11 weigh a little more than other trips (`Weights.morning_arrival`), so that the dawn does not take a driver away from them.

A night driver has two duties in one plan day: the end of last night's and the start of tonight's. `windows_for_day` makes both.
The first carries `running`: where he will be, from when, and how long he has worked. `plan.handoff` holds exactly this for the
next day's input.

## Input

| part | fields |
|---|---|
| `sites` | id, name, lat, lng |
| `zones` | id, name, lat, lng, `far` (counts as two trips), `reserved` (its trips are left out and listed) |
| `buses` | id, name, `seats`, `out` = [[from, to], …], null = no limit on that side |
| `drivers` | id, name, `bus`, `car_only`, `home`, `absent`, `away` = [[from, to], …], `windows`, `last_duty_end`, `only_given` (keeps what a person gives him and gets nothing else) |
| `trips` | id, site, direction, zones, shift_min, riders, and optionally duration_min, earliest_start + latest_start, name, `other` (another site's trip that has a driver: it keeps him and his bus busy and is not counted), `worth` (1 = like any trip; less = rather left open than another) |
| `locks` | trip, driver (null = given to someone outside), start_min, `open` (nobody gets it, it waits), `hand` (a person decided it: a rule it breaks is named, not hidden) |
| `yesterday` | site, direction, zones, shift_min, driver |
| `areas` | driver, zone, `trips` (how often he was there), `share` (this part of all his trips, newer days counting a little more), `set` = `own` (a person says it is his) or `never` (he gets no trip there) |
| `history` | driver, points, days (used for a fair share when `usual` is not given) |
| `usual` | driver, first_min, last_min, points (his normal day), `sure_first`, `sure_last`, `sure_points` (0 to 1: how well the days known agree), `morning` = [[shift hour, share of his days], …], days |
| `travel` | from, to, minutes, km, by_time = [[from, to, minutes], …]; places are site ids, zone ids and `home:<driver id>` |
| `settings` | see `Settings` and `Weights` in `model.py` |

Wrong input raises `InputError` with `.errors`, one `{"where", "message"}` per mistake. Without a `travel` row the drive is estimated
from the straight line; a table can cover only some pairs.

## Output

`DayPlan` in `result.py`. `status` is

- `ok`: the independent checker found nothing
- `locks_break_rules`: a person locked trips that cannot be done as they are; they are kept, and `check.problems` says what is wrong
- `failed_check`: do not use the plan

Changes that `replan` takes: `driver_absent` (`from_min`, `to_min`), `bus_broken` (`from_min`), `driver_late` (`minutes`),
`trip_given` (`driver`, null = outside; `keep` = he runs late instead of others taking what clashes), `trip_open` (nobody) and
`trip_free` (the engine chooses again). A driver given a trip he cannot do by the rules keeps it: the plan says what breaks.
The outside vehicles are counted on from those of the plan before, so a correction takes seconds.

A driver's own areas are a preference: the clearer his habit, the more a trip far from his areas costs (`Weights.unfamiliar_area`), the
less the farther it is, and always less than an open trip. "The same driver as yesterday for the same trip" is counted inside it, so one
habit is not paid for twice. With nothing known about a driver it is zero. Only `never` is a rule.

One driver never gets two arrivals of the same shift start, or two departures of the same shift end, at one site: the second group would
wait for the first. An arrival and then a departure of the same hour is fine. A person may still give him such a pair by hand, and is told.

A driver with `car_only` takes up to `Settings.car_driver_max_riders` people; a bus-size trip costs him `Weights.car_large_trip`, so he
gets small ones first.

The number of outside vehicles is decided by the hour with the most open trips. So a trip at an hour with many more trips than drivers on
duty is worth up to `Weights.busiest_hour` more than one in a quiet hour. Busy means busy beside the four hours around it, so a full
morning counts whatever the evening is like.

A driver's day should look like the day he usually has. `usual` in the input says what that is, from the days that are known: the hour he
starts and ends at, how many trips he has, and which arrivals he brings in the morning, each with how sure it is (one day known counts a
little, days that agree count more). It is always a preference: his written hours are the only limit. Five weights use it:
`unusual_hour` (work before or after his usual day), `late_start` (a day that begins later than his usual one), `morning_hour` (his own
morning hours), `unusual_trip` (each trip above his usual number, the next one dearer) and `hour_apart` (two trips one hour apart; less
when the second starts near the end of the first). Without `usual` only the last one does anything.

A trip with `worth` below 1 (last night's late departures) counts as that much of a trip in a driver's day too.

A trip to a `far` zone counts as two when work is shared out, and leaving it open costs `Weights.far_trip` = 2.3 ordinary trips, because it
is twice the work. With the same cost as a near one, all of them stayed open.

An outside vehicle is one person's day: the checker works its chain out like a driver's (reach, start times, longest day, riders). When the day
changes afterwards, `external.refit` keeps every vehicle's trips and moves only what no longer fits.

Every sentence is a pair of `ar` and `en`. An open trip may carry a `suggestion`: the driver who could take it if some trips start
up to `slack_min` later. The engine never applies one by itself. A suggestion counts on the ones before it in the list.

## How it works

`board.py` turns the day into numbers, `solver.py` fills it (a first plan, then taking pieces out and putting them back),
`fit.py` and `words.py` explain, `external.py` counts outside vehicles (OR-Tools is used only there), `changes.py` mends a plan during the
day. `checker.py` imports none of them and works every rule out again from the raw input.

The solver does a fixed amount of work (`effort`, two to three minutes on an ordinary computer), so the same input gives the same plan. The
outside vehicles are counted with a fixed number of steps for the same reason. Trips are told apart by their place in the input and never by
their id: a sheet that is uploaded again gives new ids and still the same plan, as long as the trips come in the same order. Only when a
time limit ends the search first (`time_limit_s`, far more than it needs) does that no longer hold, and then `plan.solver["reproducible"]`
is false and the page says so.

## While it works

A job may carry `"progress": <file>`. The engine then writes to that file, every two seconds, the stage it is in and the best plan so far
(`progress.py` has the shape). It costs about a second in a whole plan and changes nothing in it. The module copies it to
`tr_dispatch.progress`, so `GET /plans/{id}` gives it as `progress` while the plan is queued or running, and it is erased at the end.

## In the transport module

`python -m dispatch_engine` runs one job in a process of its own (JSON in, JSON out, see `__main__.py`), so a minute of planning never
holds up the server. `transport_dispatch.py` turns a saved day into the input above and keeps every plan in `tr_dispatch`;
`routers/transport_dispatch.py` has the routes:

| route under `/transport/dispatch` | what it does |
|---|---|
| `POST /{day}/plan` `{keep, sites}` | asks for a plan and answers at once with its id. `sites` are the ones to share out, for this plan only; without it, those of the company's settings. `keep: "given"` leaves every trip that has a driver with him, `"locked"` only the locked ones |
| `GET /{day}` | the day's plans, newest first, without their contents |
| `GET /plans/{id}` | one plan: `status` (queued, running, done, failed, cancelled), the plan, `changes` (what it would write) and `usable` (is the day still what it was made from) |
| `POST /plans/{id}/cancel` | stops it |
| `POST /plans/{id}/apply` | writes drivers, buses, starts and lengths on the trips, all or nothing. Refused when the day has changed since. Nothing is published and nobody is told |
| `POST /plans/{id}/undo` | the day as it was before |
| `POST /plans/{id}/changes` `{changes, look}` | corrects a proposal that is not applied yet. `look` answers what it would give and stores nothing |
| `POST /plans/{id}/back` | takes back the last correction of a proposal |
| `GET /plans/{id}/candidates/{trip}` | who can take one trip of a proposal, and why the others cannot |
| `GET /{day}/live` | the day as it stands now, read as a plan: numbers, notes, what breaks a rule |
| `POST /{day}/changes` `{changes, look}` | a driver is off or late, a bus broke, a trip is given to somebody: the difference as a plan of its own, to apply or undo like any other. An empty list covers for whoever is written as off |
| `GET /{day}/candidates/{trip}` | the same as for a proposal, in the day |
| `GET /{day}/messages` | the list for the group (one sheet, one list) and each driver's message, ready to paste, and which were changed after they were copied (`transport_texts.py`) |
| `GET /{day}/hired/names` | names written on outside vehicles before, each with the areas it went to |
| `PUT /{day}/hired/{n}` `{name}` | who drives outside vehicle `n` of an applied day: the name goes on all of its trips in the group list. `null` takes it off (`transport_hired.py`) |
| `POST /{day}/messages/copied` | remembers that a text was copied. Nothing is ever sent |

What a person decided by hand is locked, and a new proposal starts from it: his trips, who is off, which bus is broken. The trips of a
site that is not shared out are not in the plan and not in its numbers; a driver who has one is busy then.

A trip that a person locked at a time that is too late, or outside the driver's hours, stays as it is: `plan.check.notes` says so and
`summary.locked_notes` counts them.

`{day}` is a date, `today` or `tomorrow`. What the engine cannot be given (no zone, no shift hour, no number of people) comes back in
`left_out` with the reason. A trip of a fixed line, or one in a reserved zone, that a person gave to a driver is not planned but keeps its
driver and bus busy. A driver whose hours are not written gets nothing. How long a day may be and what is kept free between trips are the
company's settings, group `dispatch`.
