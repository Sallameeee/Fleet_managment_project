# Transport module: progress file

Work order: 1 plan, 2 data model + roles + login, 3 setup + import, 4 daily plan, 5 driver app, 6 live + trip details + covering,
7 demo company + simulator, 8 rating + reports, 9 GPS devices + WhatsApp, 10 self-review, then release, screenshots, report.
Commit and push (`main`, then fast-forward `CI`) after each stage.

## Status

| Stage | State |
|---|---|
| 1 Sync, reading, plan | done 2026-12-23 |
| 2 Data model, separation, roles, login | done (migrations 069, 070 applied) |
| 3 Setup, driver management, Excel import | done |
| 4 Daily plan, fast board, publishing, confirmation | done |
| 5 Driver app (company driver) | done, app repo `9fbf071`, 1.8.0+11, published as a normal update 2026-12-24 |
| 6 Live map, trip page, covering a line | done |
| 7 Demo company + simulated day | done (`nawras-demo`, history 25 Nov to 23 Dec 2026) |
| 8 Rating, reports, owner's view | done |
| 9 GPS devices endpoint, WhatsApp channel | done, both inactive until a provider / Meta credentials exist |
| 10 Review as owner, dispatcher, driver | done on this machine against the live database; hosted backend is stopped |
| Report, screenshots | written 2026-12-24, kept on this machine only (`docs/transport-module-report.md`, `docs/transport-screens/`), because this repository is public |
| Isolation, University and School | done 2026-12-24 (90 addresses refused, second company could read or change nothing, 15 + 15 pages load) |

**Blocked from outside:** the hosted backend stopped on 2026-12-23 15:06 UTC because Railway's trial ended ("Please select a plan").
Only the account's owner can choose a plan. After that: Redeploy, check `GET /` shows the commit, then try the demo day once on the live site.
Until then everything is checked with the same code on this machine (`qa/local_demo.bat`). Never run that while the hosted server runs.

## The plan

**Module key** `transport` (organizations.module). Dashboard under `/transport/*` with its own shell and menu; API under `/transport/*`,
refused (403) for any other module. Tables are all prefixed `tr_`. University and School code paths are not edited except where a
list of modules had to learn the third value.

**Screens**: Today, Tomorrow's plan (any date), Live map, Lines and clients, Drivers and buses, Trips (+ trip page), Reports (+ ratings),
Settings (team, rules, shifts, holidays, GPS devices, WhatsApp).

**The chain**: line + runs (`tr_lines`, `tr_runs`) → a day's rows (`tr_days`, `tr_trips`) → publish makes ordinary `assignments` →
`trips` → the existing alert engine, trip page, navigation and stop logic. So tracking, alerts, speed limits and the trip page are reused.

**One atomic write**: every plan edit goes through SQL `tr_plan_apply` (field-level "was" check, one revision per batch, change log).
Undo = revert a batch. Two dispatchers can edit different things at once; the same field at once = the second one is told.

**Positions**: `transport_engine.py` is the one door for GPS devices (primary). The driver's phone is the fallback through the existing
endpoints. A device trip has `trips.tracking_source='device'` and a packed track in `tr_tracks` instead of `location_pings`.

**Scenarios covered**: absent driver, driver problem, not confirmed near departure, bus in maintenance, expired licence, bus too small,
overlap / too tight / short rest, client holiday, client cancels a day, extra trip, temporary time, heavy-change day (paste, distribute,
copy, template, bulk, swap, drag), changes after publishing, two dispatchers, no internet in the bus, no GPS, no live positions.

## Additions received 2026-12-23 (part of the scope)

1. **Cover from a nearby line**: rank free drivers and nearby buses together; per option extra time and km, new time at every stop on both
   lines, whether either line becomes late, seats (capacity − expected passengers; "unknown" when not entered); split between two buses;
   mixing clients is a per-client setting, off by default; one tap applies (route, navigation, notices, timeline, client report), undo until
   the bus reaches an added stop. Expected passengers is a line field, editable and importable.
2. **WhatsApp on publish**: org setting, ON by default, option "only unconfirmed"; inactive until Meta credentials exist; never shown as
   sent when it was not; exact preview in the dashboard.
3. **Trip page**: speed against the road limit for the whole trip linked to the map; every stop planned / actual / early-late / standing
   time; unplanned stops with place and duration; total time, distance, top speed. Live and after.
4. **Demo day**: one line where a nearby line is best, one where a free driver is best, one rich finished trip.

## How the plan is made (user's decision 2026-12-23, replaces "Distribute automatically" as the main way)

The dispatcher knows things the system never will, so the decision stays with them. The system makes it fast and prevents mistakes.
1. Tomorrow starts from the **latest published plan of a comparable working day**, adjusted for leave, maintenance, days of operation and
   holidays. Never from an assignment the system invented: a line whose driver is off is left empty.
2. Main way to change: tap a line → who is free first → pick. Picking someone already assigned offers an instant swap. Drag does the same.
3. Heavy days: a **fast board**, lines on one side, unassigned drivers and buses on the other, shrinking as they are placed. Clear all or a
   selected group, with undo. Comfortable for 200 lines with the mouse alone.
4. Warnings never block a deliberate decision (they can be accepted), except what is truly impossible (one driver in two places).
5. Suggestions only for uncovered lines or when asked, always with the reason, never applied without approval.
6. Notes and preferences (preferred / better not / not allowed, driver on client or line) used in warnings and suggestions.
7. Automatic distribution, Excel and pasted lists are optional tools under "More tools": out of the main flow, demo script and video.

A change carries into the next plans by itself (they start from the last published one). "This day only" and covers for an absence do not:
the row keeps what the next plan should take (`tr_trips.keep`).

## Decisions

- A plan row = one trip of a line (to work / back). The screen groups a line's trips in one row, so 200 lines stay 200 rows.
- Days of operation: 0 = Sunday .. 6 = Saturday. Times are minutes after midnight; up to 05:59 of the next day belongs to the evening before.
- Driver sign-in: phone + 6-digit code issued by the office. The code is stored only as a salted slow hash.
- Rating for transport is its own light calculation (`transport_rating.py`) with the same rules of fairness, stars and shrinkage as
  `driver_scoring.py`, because it needs plan facts (confirmation, cover, absence) and 120 buses a day.

- The live engine keeps running trips in memory (one server instance), writes tracks packed (`tr_tracks`) and what it learned to
  `tr_trips.facts`; reports and ratings read only those facts.
- A trip's id is its plan row's id, so a phone without internet can start the trip and the server recognises it later.
- The driver app sends a position only during a trip and at the moment the driver answers the office. Never in the background otherwise.
- The trips history shows what has left or was due; trips still to come only when asked for.
- The simulated day can start at any hour: the morning wave is moved so that the story happens now. A driver whose app was opened in the
  last 24 hours is left to the real person holding the phone.

## Follow-up task (started 2026-12-24, after the module and its report)

A product video for this module. **It was to start only after everything above is finished, deployed, verified and the report is written; then at once, without asking.** Project folder: `G:\toolbox\RouteMind_VIDEO` (Windows allows new folders at the root of G: only to administrators; never committed). Screens come from the local copy of the system while the hosted server is off.
The full brief (rules, 19-scene script word for word, craft, review, deliverables) is in the local file `docs/transport-video-brief.local.md` (gitignored: this repository is public).
In short: real screens of the demo organisation in Arabic with the simulated day running; Egyptian male voice from free tools; about 2 minutes at 1920x1080, plus a 40-second version under 16 MB (scenes 1, 2, 6, 9 to 13, 19) and three voice samples; project folder `G:\toolbox\RouteMind_VIDEO`, outside the repositories, never committed. A scene whose feature does not work is removed and reported, never faked.
What the module must therefore have working and good-looking in Arabic: plan already filled, tap a line and pick a free driver, the fast board, the double-assignment warning, publish, driver app and exact WhatsApp text, confirmation appearing live, a line turning red, free replacements on the map, a nearby line covering the stops, one-tap cover, live map, speed chart, stops, unplanned stop, ratings, monthly client report.

**State (2026-12-24, evening): the video is finished with a new voice.** The first voice (edge-tts Shakir) was rejected: it read Egyptian text as formal Arabic. The approved voice is Gemini `ar-eg-commercial-1`. Full film (96 seconds) and 40-second version are in the project folder; report in the local file `docs/transport-video-report.local.md`. Scene 7 says "with one press" instead of "automatically" until the WhatsApp credentials exist. To rebuild: set `VOICE_DIR` to `voice/egfull/` or `voice/egshort/`, then `tools/audio.py` (sound), `tools/film.py render` (full), `tools/short.py video` (short, with `SHORT=1`).

**Still open:** the hosted backend needs a Railway plan; then redeploy, confirm the commit and repeat the main checks on the live site.

## Calmer dashboard and first-day guide (2026-12-30)

Every transport screen was reduced: main facts first, the rest one tap away. Nothing was removed. The rules are in `docs/design-system.md`
("Transport: a calmer register"). New files: `components/transport/pace.ts` (the one rule for on time / late / no signal), `filters.tsx` (one filter
button), `setup.tsx` (the four-step guide of a new company; never shown to a demo company). Plan logic is untouched on purpose: a new planning
feature replaces its core next.

Building on a small machine: `next dev` runs out of memory. Use a production build into `.next-local` (stop the local backend and the page server
first), then `next start -p 3000`. A build that stops halfway still leaves `BUILD_ID`, so check that `prerender-manifest.json` exists too.

## Lines, confirmation and ready messages for a company that works from sheets (2027-01-01)

No migration. Everything is kept in tables that already exist.

- **Who is busy and who is free**: a third tab beside the drivers' days (`components/transport/free.tsx`). It reads the plan only. The empty road to
  a trip counts as busy, and a pause under half an hour is not called free.
- **Lines and stations** (`transport_stations.py`, `/transport/stations`, `components/transport/site-lines.tsx` and `stations.tsx`): a line is the
  zones and the ordered stations of one work site, one row of `tr_said` (kind `place`, site `line:<site>`). By hand on the Lines page or from an
  Excel file with the columns الخط، المناطق، الترتيب، المحطة، أسماء أخرى، الموقع، الحالة، ملاحظة. Only a station whose الحالة says مؤكد is certain; the others are
  marked for review, and one without a place is listed as missing. A line that is already saved is never overwritten by a file.
- **Times at the stations** come from the same travel estimate the plan uses (`transport_rules.drive_min`) plus the stop time of the settings, counted
  back from the arrival (to work) or forward from the departure (to home). They are marked as estimated. A station without a place has no time. When the
  stations need longer than the trip was given, the screen says so and offers the earlier departure; nothing changes until the office presses it, and
  until then the driver's message carries no station times.
- **Confirm, then send** (`transport_texts.py`, `components/transport/messages.tsx`): nothing can be copied or opened in WhatsApp before the office
  confirms the day, and the server refuses it too. States: waiting, ready, sent, changed. "Sent" is only what the office marks. If a confirmed text
  changes, that driver must be confirmed and told again. All steps are rows of `tr_messages`. The system itself sends nothing.
- The group list keeps its format: the same text as before on every real day that was compared.

## The night as a whole: dawn list, stand-ins, real hours (2027-01-02)
- A sheet's departures of 3 to 8 AM happen the next morning, so they get their names with the next day's plan. After that plan is made there
  are two group lists: the day's own, and the departures of the sheet before (`transport_texts.lists`, key `dawn:<site id>` in `tr_messages`).
  One confirmation covers both. When the sheet before is missing, one line says so and there is no second list.
- Somebody in place of a driver, for one day: `tr_stand_ins` (migration 076), `PUT /transport/stand-ins`. The driver's id stays on the trips, and
  only the name shown that day changes (`Refs.name_on`; on the pages `NamesOn` and `OwnNames`). There is no phone for him, so his message is
  copied, never opened in WhatsApp. That day is not learned as the driver's own.
- Written hours far from the real ones (two hours or more) are shown in the driver's page and before the plan is made. A person takes the real
  ones or leaves them; `tr_drivers.hours_left` remembers that they were left.
- A plan whose trips no longer exist says that its sheet was removed. Trips whose time has passed are counted before a plan is made.
