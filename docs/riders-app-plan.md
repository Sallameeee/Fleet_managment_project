# Riders app — audit, study, decisions and plan

Date: 2026-12-10. Scope: the parents (School) and students (University) side of the RouteMind app
(`G:\RouteMind-app`, one Flutter app that also holds the driver / supervisor app), and the backend and
dashboard parts it needs. The two modules stay strictly separate: separate endpoints, separate settings
defaults, separate wording, and every rider query is pinned to the rider's own organisation and identity.

---

## 1. Audit of the app as it stands (from the code)

One APK, one sign-in screen with a "user type" picker. A passenger account is routed by the organisation's
module: School → `ParentShell` (5 tabs), University → `StudentHomeScreen` → `StudentShell` (4 tabs). They share
a small design system (`lib/parent/parent_ui.dart`: palette, light/dark, cards, pill nav) and both read the same
"track" payload from `/passenger/children/{id}/track` (parent) or `/passenger/me/track` (student).

| Screen | What it shows today | Weak / broken / missing |
|---|---|---|
| Sign-in (shared with drivers) | User type (Passenger / Driver / Supervisor), email + password, AR/EN switch | Starts in Arabic whatever the phone language is. Default type is Driver, so a parent's first act is to find the right chip. Plain look, old colours. |
| Parent · Home | Greeting, child carousel, mini map with a status pill (Live / Not started / Bus offline), two cards (ETA, Next stop), supervisor card with Call | The one question — "where is the bus and when does it reach my stop" — is split across a pill, two small cards and a map. No "passed your stop", no "late", no "no signal since…", no "finished", no scheduled time before the trip. With several children you only see one at a time; nothing tells you another child's bus is moving. The ETA falls back to a straight-line guess at 22 km/h with no warning beyond "about". |
| Parent · Map | Full map, child dropdown, satellite toggle, recentre, legend, bottom card (ETA, distance, Call) | The bus slides in a straight line between polls every 10 s and cuts corners. Every stop of the route is drawn with its name and number — in a school those are other families' homes. The last position stays on the map after the trip ended (the feed keeps a 24 h "last known"). |
| Parent · Requests | List of absence / stop-change / early-leave requests, filters, "new request" form | Works. Wording and layout are fine but dense; errors come back in English and are mapped by a lookup table. |
| Parent · Help | Report an issue, quick contacts, 3 FAQ lines | Thin. No explanation of what the parent can and cannot see (privacy), nothing about notifications. |
| Parent · Profile | Dark mode, language, sound, my children, personal info, change password, sign out | No notification settings at all: the parent cannot choose what they are told. |
| Parent · Notifications | In-app list from `/notifications` (School only), polled every 15 s | Server texts are English only ("Bus started", "Omar's bus has started."). Only two trip events exist (started, arrived). Nothing reaches a closed app. |
| Student · Home | Green gradient card (route, bus, "Live / Not running now", chips for stop, ETA, distance, next stop), mini map, driver card with phone, "report" shortcut | The gradient "hero" card is the most templated-looking part of the app. "Notifications" are produced on the phone from the polled position (started / within 800 m / within 120 m) and live in memory only: closed app = nothing, reopened app = empty list, and they re-fire on every app start. The driver's personal phone number is shown to every student. |
| Student · Map | Reuses the parent map through an adapter (`ParentData` with one fake child "me") | Same weaknesses as the parent map. |
| Student · Report / Profile | Send a report; dark mode, language, sound, password, sign out | No way to see or choose the stop or the route. No notification settings. |
| Dead code | `student_map_screen.dart`, `student_mini_map.dart`, `student_report_screen.dart`, `notifications_screen.dart`, `coming_soon_screen.dart` are no longer referenced | Left alone (not part of this work), listed for a later clean-up. |

Server side, the facts that matter:

- **Bus location is not limited to an active trip.** `/passenger/*/track` reads the dashboard's live feed, which keeps the
  last known position for 24 hours. A parent can see where the bus stood after the trip, i.e. usually where it is parked.
- **Contact data is unconditional.** Supervisor and bus-driver name + personal phone are always returned.
- **All stops with names** are returned to every rider of the route.
- **No push.** The server already has `/devices/register`, `send_mobile` and `rider_profiles` (alerts-delivery, section 6) but the
  app has no Firebase and never registers a device.
- **Language is the phone's guess.** Server-made texts for parents are English only; there is no organisation language setting.
- What is good and is reused as is: the per-trip schedule (`trips.schedule`), the learned + Mapbox ETA (`eta_live`), the stop
  progression (arrived / departed / passed), the event engine (`running_late`), `rider_notices`, trip numbers, the road-following
  route geometry.

---

## 2. What the best rider apps do (with sources)

| App | What it shows first | Bus + ETA | Notifications | Privacy / control | Several children |
|---|---|---|---|---|---|
| **Zum** (parents) | The child's ride with its stage | Live vehicle, ETA; after pickup the screen switches to the drop-off ETA with the actual pickup time | Driver on the way, arriving, picked up, dropped off — on by default; SMS optional. App in 10 languages | Driver profile is a photo + vehicle, not a phone number; the district decides what is on | Each ride per child |
| **Edulog Parent Portal** | Map with the bus and the stop | Bus position only when it is near its route | "Notification zones": a radius the parent draws around the stop (0–2 miles) | "For safety, the bus is only visible when it is in close proximity of the route"; not shown nights / weekends | One account, several students |
| **Here Comes the Bus** | Bus + stop on a map | Bus location; push when within a radius or ~5 minutes | Radius chosen by the parent inside limits set by the district; scan on / scan off when ridership is used; per-student switches and "Disable all" (holidays). EN / ES / FR | District sets the limits | "Children on different buses in one account" |
| **Stopfinder** (Transfinder) | Stop assignments and schedule | Real-time location is optional per district — one district turns the map off "for safety" and keeps alerts only | GeoAlerts (arrive / depart zones), ETA alerts, bus substitution and driver change notices, history of arrivals | Access only with the transport office's permission | Yes |
| **Tyler My Ride K-12** | Stop, route, scheduled pickup time | ETA from GPS | "Bus is running late" push — a district says the pushes are what make parents use the app | "Availability of features is managed by the district" | Yes |
| **Moovit / Google Maps transit** | The next arrival time, big | Live times in **green**, scheduled times in **black**; Moovit grades each arrival (accurate / fairly accurate / may be inaccurate); Google: on time / early / delayed / "not updating in real time" | — | — | — |
| **Uber / Careem / Swvl** (from daily use, not a cited page) | One sentence with a time ("Arriving in 4 min") over a map | Car glides along the road; the time is the headline, the map is the proof | Few, timed, actionable (arriving, arrived) | The driver is a first name and a plate; calls go through the app | — |

What makes people trust them, in one list: one clear sentence before any map; the time is honest about being live or scheduled;
few notifications, each one at a moment when the parent would otherwise have opened the app; the school decides what is visible;
no phone numbers of drivers; and the product is sold as "fewer phone calls to the office", not as tracking.

Sources:
[Zum – how it works](https://www.ridezum.com/parents/how-zum-works/) ·
[Zum parent FAQ](https://www.ridezum.com/faqs/parents/) ·
[Zum – 10 languages](https://www.ridezum.com/blog/parent-app-supports-10-languages/) ·
[Edulog Parent Portal FAQ (Knox County)](https://help.knoxschools.org/edulog-parent-portal-faq) ·
[Edulog Parent Portal (App Store)](https://apps.apple.com/us/app/-/id1371235256) ·
[Edulog Parent Portal Lite FAQ](https://www.birdvilleschools.net/cms/lib/TX01000797/Centricity/Domain/4341//EdulogParentPortal/ParentPortalLite_FAQv4_ADA.pdf) ·
[Here Comes the Bus – notification radius](https://help.herecomesthebus.com/en/support/solutions/articles/22000236432-customizing-your-notification-radius) ·
[Here Comes the Bus – turning notifications on and off](https://help.herecomesthebus.com/en/support/solutions/articles/22000294045-turning-off-and-on-specific-push-and-email-notifications-in-the-new-app) ·
[Here Comes the Bus (App Store)](https://apps.apple.com/us/app/id981902595) ·
[Stopfinder](https://www.transfinder.com/solutions/stopfinder) ·
[Stopfinder at ASD (no live map, alerts only)](https://www.asdk12.org/departments/support-services/bus-services/transportation/stopfinder) ·
[Tyler My Ride K-12](https://www.tylertech.com/products/student-transportation/my-ride-k-12) ·
[Tyler – adoption tips](https://www.tylertech.com/resources/blog-articles/tips-to-boost-adoption-parent-communication-apps) ·
[School Bus Fleet – parent routing apps](https://www.schoolbusfleet.com/10245378/inside-parent-routing-apps-how-digital-tools-are-transforming-school-transportat) ·
[Google Maps – transit departures colours](https://support.google.com/maps/answer/6142130) ·
[Moovit – live vehicle tracking (TechCrunch)](https://techcrunch.com/2022/11/29/moovit-users-can-now-track-transit-vehicles-on-map-in-real-time/amp/).
Not verified: the internal screens of Uber, Careem and Swvl are described from general knowledge of the apps, not from a page opened today.

---

## 3. Decisions

### 3.1 Visibility — which buses a rider sees

A per-organisation setting, enforced by the server (the app only draws what it is given).

| Value | Meaning | School | University |
|---|---|---|---|
| `own` | Only the bus of my route (a parent: the bus of each of their children) | **Default** | available |
| `nearby` | My bus, plus the organisation's running buses within 3 km of **my stop** | available | available |
| `all` | My bus, plus every running bus of the organisation | available, with a warning in the dashboard | **Default** |

Reasons. A school bus carries children, and a map of every school bus is information a school should have to choose
to publish — no school product publishes it by default (Edulog and Stopfinder restrict even the own bus). University
riders are adults who often can take more than one line; campus-shuttle habits (and Swvl) are "show me the lines".
"Nearby" is measured from the rider's **stop**, not the phone, so the app never needs the rider's location.
Another bus is always anonymous: bus number, route name, position, direction. Never a driver, never a rider, never —
in a school — its stops.

### 3.2 Privacy

| Rule | School | University | Why |
|---|---|---|---|
| Bus location only while a trip is running on the rider's route | always | always | The parked bus / the driver's home is nobody's business. Before: the scheduled time. After: "finished at 2:10". Not a setting. |
| Other stops of my route | **hidden by default** (only my child's stop and the school end are named; the rest are a count: "3 stops before yours") — admin can show them | shown (public pick-up points) — admin can hide | In a school, stops are homes. |
| Other riders' names | never | never | Not a setting. |
| Supervisor (school staff on the bus) | name + call button **on** by default | — | It is the supervisor's job, and it removes calls to the office. |
| Driver | first name only, **no phone** by default | first name only, **no phone** by default; "Call the transport office" instead | Personal number of an employee; Zum / Uber show a name and a vehicle. Admin can turn the phone on. |
| Plate number | not sent | not sent | The bus number is enough to recognise the bus. |
| What the parent sees before the trip | Scheduled start and scheduled time at the stop, bus number, supervisor | same, without supervisor | Enough to plan the morning. |
| After the trip | "Finished 2:10 PM", when the bus was at my stop, attendance result (school) | "Finished", when it was at my stop | A record, not a location. |
| Rider location | never collected | never collected | Nothing in the app asks for location permission. |

The same rules are applied to the old `/passenger/*` endpoints so an old APK cannot see more than a new one.

### 3.3 ETA honesty

One time, from the server (`eta_live`: live position + Mapbox + learned history), with rules for how it is said:

| Situation | What the rider reads |
|---|---|
| Trip not started | "Scheduled at your stop 7:25 AM" (grey "Scheduled" tag — never dressed up as live) |
| Start time passed, no trip | "Has not started yet — it was due at 7:00" |
| On the way, ETA uncertain (far, or sources disagree) | A **range**: "12–16 min · around 7:40" |
| On the way, ETA firm | "8 min · 7:36 AM" with a green "Live" tag |
| Within the rider's "approaching" lead time | "Approaching — 4 min" |
| ≤ 1 minute | "Arriving now" |
| At the stop | "At your stop" |
| Left / passed the stop | "The bus has passed your stop" + the time it was there. Never a new ETA. |
| Position older than 90 s | The time stays but is marked "Last update 2 min ago"; the bus on the map turns amber |
| Position older than 5 min | "No live signal" — the countdown is removed and the scheduled time is shown instead, labelled as scheduled |
| Behind schedule by more than the organisation's late window | "About 9 min late" beside the time |
| Trip finished / cancelled | "Finished 8:05 AM" / "Today's trip was cancelled" |

The range comes from the predictor's own spread (`spread_s`), not from a fixed percentage. Before ±1 minute precision the
minutes are rounded up, never down: a bus that arrives "early" costs a missed bus; one that arrives a minute "late" costs nothing.
The phone never invents a time: the old straight-line fallback (22 km/h) is removed.

### 3.4 Notifications

Sent by the server (so they also work with the app closed once Firebase is configured), stored in a rider inbox (so they
work in-app today), written in both languages, one per kind per trip.

| Notification | When | School | University | Rider can turn off |
|---|---|---|---|---|
| Bus started | Trip start. Names today's bus number if it is not the usual one ("bus changed") | on | on | yes |
| Approaching my stop | ETA at my stop ≤ the rider's lead time: **5 / 10 / 15 min** (default 10) or **1 / 2 / 3 stops before** | on | on | yes + lead time |
| At my stop | The bus arrived at my stop | on | on | yes |
| Running late | The event engine's `running_late` (yellow or red), or lateness at my stop above the org's late window; once per trip, with the minutes | on | on | yes |
| Boarded / did not board | Supervisor marks attendance (boarded or absent; on the afternoon trip the planned drop-off stop is named) | on | — (no attendance) | yes |
| Did not board | Supervisor marks "absent" on a morning trip | on | — | yes |
| Trip cancelled | The office cancels the running trip | on | on | no (rare and important) |
| Office message | The office's "tell the riders" action (already exists) | on | on | no |
| Request answered (existing) | Change / profile request decided | on | — | no |

No-spam rules: one message per kind, per trip, per rider (a parent with two children on one bus gets one message naming both);
"approaching" is skipped if the bus is already at the stop; nothing is sent for a trip flagged as a test; nothing for a signal
loss (the home screen says it; a push would only alarm); organisation-level switches let the admin turn a kind off for everyone.
Quiet hours are not needed: all triggers are tied to a running trip.

### 3.5 Language

- English and Arabic are both source languages. English copy is written directly (not translated from the Arabic), Arabic is
  simple formal Arabic, RTL, Arabic text uses Arabic-Indic digits (١٢٣), the same as the rest of the app and the dashboard; phone numbers stay in Western digits so they can be dialled and copied.
- Order: the rider's own choice → the organisation's default (if the admin set Arabic or English) → the phone's language
  (Arabic phone → Arabic, anything else → English).
- Organisation setting `default_lang`: `auto` (follow the phone — the default), `ar`, `en`.
- The rider's language is saved on the server with the device and the preferences, so pushes and inbox messages arrive in it.
- The driver / supervisor app keeps its own rule (Arabic unless chosen) — untouched.

### 3.6 Other decisions

- **University route and stop.** A student sees their route and picks **their stop** on it (default). The admin can also
  allow choosing the **route** (`student_choice`: `none` / `stop` / `route_and_stop`). School children's routes and stops stay
  with the school (change requests already exist).
- **One "ride" object from the server** with a single `state`, so home, map, notifications and both languages can never disagree.
- **Smooth bus.** The app projects each fix on the route line and animates the distance along the line, so the bus follows the
  road; off the line it falls back to a straight glide. It never extrapolates past the last fix.
- **Polling**: 5 s while a trip is running and the app is open, 30 s otherwise, paused in the background.
- **Design.** Calm, flat surfaces, hairline borders, one accent (brand green #3AA76D; sage #62C492 for dark mode and tints), no
  gradients, no glows, no emoji, Material rounded icons only. A status is always a word plus a colour, never a colour alone.

---

## 4. Plan — now

Each item is a complete increment behind a flag that is ON by default.

| # | Increment | Flag |
|---|---|---|
| 1 | **Backend: rider API.** `rider_settings` per organisation (visibility, stops, contacts, language, student choice, notification switches); `/rider/*` endpoints (config, home for both modules, other buses, university route/stop choice, preferences, inbox); the ride state machine and honest ETA; privacy rules applied to the old `/passenger/*` endpoints too. Migration 066. | `RIDER_APP`, `RIDER_PRIVACY` |
| 2 | **Dashboard: "Riders app" settings** (Settings → Riders app): visibility, privacy, language, student choice, notification switches; module-specific defaults and wording. | `NEXT_PUBLIC_RIDER_SETTINGS` |
| 3 | **Backend: rider notifications engine** on the existing progress tick, trip start/cancel, attendance and the office notice; inbox + `send_mobile`. | `RIDER_NOTIFY` |
| 4 | **App: new rider experience** — design system, bilingual copy, first-run, home ("one glance"), live map with the road-following bus, several children, university route/stop, notifications inbox + settings, profile, requests, help, sign-in. | `RIDER_V2` (dart-define, default on) |
| 5 | **App: push** — Firebase integrated but dormant until the files exist; in-app + local notifications meanwhile. | `RIDER_PUSH` |

## 5. Plan — later (one Claude Code session each, in priority order)

1. **Field check with a real morning and afternoon run** on two phones (parent + supervisor), then tune the "approaching" lead
   time and the range width from `eta_accuracy`. Not a coding session first; a coding session after.
2. **Morning / afternoon meaning for schools**: "pickup at home → school" vs "school → home", with the school end named, and
   "arrived at school" as its own message. Needs a `session` on the assignment rather than the "before noon" guess.
3. **Share my child's ride** with a second guardian (invite by phone / email, per child, revocable) — Stopfinder's most used extra.
4. **Absence in one tap from the home screen** ("Omar is not riding today / tomorrow") straight into the supervisor's roster.
5. **Live Activity / ongoing notification** ("Bus · 6 min") on the lock screen while the bus is on its way.
6. **Brand typeface** bundled (e.g. IBM Plex Sans Arabic, one family for both scripts) — needs your OK to add the font files.
7. **Ride history** for parents: last 30 days, time at the stop each day, on time / late.
8. **Two-way message with the office** per ride (today: one-way report form).
9. **Seat / capacity and "which bus can I take now"** for universities with several lines (uses visibility `all`).
10. **Clean-up**: remove the five dead screens and the old `/passenger/*` endpoints once every phone runs the new app.
