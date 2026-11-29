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
