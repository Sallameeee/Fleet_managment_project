# RouteMind Fleet architecture

How the dashboard, mobile app and backend work together, from trip planning and GPS tracking to reporting and deployment. Select a diagram to open it at full size.

[System map](#runtime-services-and-callers) · [UML use cases](#uml-use-cases) · [Sequence diagrams](#sequence-diagrams) · [Trip tracking](#from-assignment-to-completed-trip) · [Rider and school workflows](#rider-and-school-workflows) · [Alerts and operations](#alerts-reports-analytics-and-releases) · [Background jobs](#workers-inside-the-api-process) · [Build and deployment](#how-changes-reach-the-services) · [API inventory](#all-application-http-routes)

## Runtime services and callers

[![Dashboard, public map, driver, supervisor and rider screens call FastAPI. FastAPI uses Supabase database, authentication and storage, maps providers and notification channels. Users also access signed APK files directly in storage.](architecture/system-map.png)](architecture/system-map.png)

FastAPI is the main entry point for product data. The browser also calls map providers directly, and the admin browser and mobile app transfer APK files directly with signed Supabase Storage URLs.

[main](../fleet-management/main.py) · [database](../fleet-management/database.py) · [tracking-fix-progress](../docs/tracking-fix-progress.md)

- **Sign-in and session renewal.** Manager, driver, supervisor, rider and platform admin sign in through FastAPI. The backend resolves the relevant account, obtains tokens from Supabase Auth, and loads the user’s profile or platform role. Clients send a Bearer token with subsequent calls. The backend applies organization, role, permission and feature checks. [auth](../fleet-management/routers/auth.py) · [auth](../fleet-management/auth.py) · [features](../fleet-management/features.py)
- **Organization and fleet setup.** Platform admin creates and manages organizations, accounts, modules, feature access, branding and impersonation. Managers maintain their own staff, drivers, driver groups, vehicles, centers, route geometry and stops. The API writes the organization’s records in Supabase. [organizations](../fleet-management/routers/organizations.py) · [users](../fleet-management/routers/users.py) · [routes](../fleet-management/routers/routes.py) · [branding](../fleet-management/routers/branding.py)
- **Planning and assignments.** Manager assigns routes, drivers and vehicles. The driver app requests its assignments and schedule. The Today dashboard combines planned work with runs, live status and exceptions. [assignments](../fleet-management/routers/assignments.py) · [trips](../fleet-management/routers/trips.py) · [today](../fleet-management/routers/today.py)
- **Browser maps and address search.** The dashboard uses Mapbox for geocoding and route geometry, and includes a Google Places lookup path. These browser integrations are distinct from the backend’s traffic ETA and navigation requests. [mapbox](../fleet-dashboard/lib/mapbox.ts) · [google](../fleet-dashboard/lib/google.ts) · [mapbox eta](../fleet-management/mapbox_eta.py)
- **Shared links.** The dashboard shares a public vehicle map URL. The web page calls `GET /track/{share_token}` for the token’s permitted live tracking view. [track](../fleet-dashboard/views/track.tsx) · [tracking](../fleet-management/routers/tracking.py)

## UML use cases

Each stick figure is a person’s role. An oval is a goal they can accomplish in RouteMind. A solid line connects a role to a goal. The dashed **«include»** arrow points to a required part of another use case.

### Trip operations

[![Organization manager can Plan and assign trips, Monitor the live fleet, Review completed trips, Cancel a trip. Driver can Start an assigned trip, Send GPS and trip status, Follow route guidance, End the trip. School supervisor can Open the school roster, Record attendance, Flag unexpected boarding.](architecture/use-cases-trip-operations.png)](architecture/use-cases-trip-operations.png)

Managers need the relevant fleet permissions. A driver starts their own assignment. School roster and attendance actions require an active trip owned by the signed-in driver or supervisor account, with attendance enabled for that school.

[Assignments](../fleet-management/routers/assignments.py) · [Trip and attendance permissions](../fleet-management/routers/trips.py) · [Live fleet](../fleet-management/routers/live.py) · [Trip records](../fleet-management/routers/trip_records.py)

### Rider and public access

[![School parent can Track a child's ride, Ask to change a ride, Request a profile change, Send a school report. University student can Track the assigned bus, Browse available lines, Choose a stop if enabled, Read the rider inbox. Public viewer can View a bus through a share link.](architecture/use-cases-rider-access.png)](architecture/use-cases-rider-access.png)

School parents see linked children’s rides. University students see lines and stop choices allowed by their organization. Both can use the rider inbox. A public viewer uses a valid vehicle share token and sees the public tracking view during configured tracking hours.

[Rider home, visibility and preferences](../fleet-management/routers/rider.py) · [Ride changes](../fleet-management/routers/change_requests.py) · [Profile changes](../fleet-management/routers/profile_requests.py) · [School reports](../fleet-management/routers/parent_reports.py) · [Public tracking](../fleet-management/routers/tracking.py)

### Organization and platform administration

[![Organization manager can Manage fleet and people, Review school requests, Investigate and resolve alerts, Schedule reports. Platform admin can Manage organizations, Manage platform accounts, View platform finance. Authorized release admin can Manage release settings, Publish the driver APK. Publish the driver APK includes Inspect the staged APK.](architecture/use-cases-administration.png)](architecture/use-cases-administration.png)

Organization managers act inside their own organization. Publishing is a platform action gated by `manage_app_releases`. Before publishing, the backend inspects the staged APK and issues the token that the publish request must present.

[Authorization](../fleet-management/auth.py) · [Organizations](../fleet-management/routers/organizations.py) · [Alert review](../fleet-management/routers/events.py) · [Report schedules](../fleet-management/routers/report_schedules.py) · [Release inspection and publish](../fleet-management/routers/app_updates.py)

### Use cases and their outcomes

| Goal | Entry point and guard | What changes |
| --- | --- | --- |
| Start an assigned trip | `POST /trips/start`. The assignment must belong to the driver and their organization. School time gates and automatic-start rules apply where relevant. | The API records the active run. The phone can begin syncing GPS to the returned trip. |
| Record school attendance | `POST /trips/{id}/attendance`. Requires the school attendance feature, the caller’s active trip and a student in that organization. | The API saves the mark for the trip and student. It can trigger a rider notice if the relevant settings allow it. |
| Request a temporary ride change | `POST /change-requests` by a school parent. An authorized manager reviews it through `POST /change-requests/{id}/decision`. | An approved change is considered when calculating the effective roster for the affected day. |
| Publish a driver update | `POST /admin/app-releases/inspect`, then `POST /admin/app-releases`. Requires release permission, a valid inspection token and a valid APK build. | The API saves release metadata. Eligible phones check `GET /app/update` and receive signed download URLs when an update is available. |

## Sequence diagrams

Read these diagrams from top to bottom. Solid arrows are calls and dashed arrows are responses.

### A GPS batch reaches the live map

[![The phone sends a queued batch. FastAPI verifies trip ownership, filters fixes, stores new points and updates stop progress. The dashboard or rider app separately requests the latest state.](architecture/sequence-gps-upload.png)](architecture/sequence-gps-upload.png)

The GPS upload returns a verdict for the phone. The manager dashboard and rider app make their own read requests. The dashboard reads `/live/positions`. A rider reads their school or university home endpoint.

[Phone buffering contract](../docs/driver-app-tracking-contract.md) · [GPS upload handler](../fleet-management/routers/trips.py) · [Progress runtime](../fleet-management/progress_runtime.py) · [Live positions](../fleet-management/routers/live.py) · [Rider feed](../fleet-management/routers/rider.py)

- **Phone goes offline.** The phone retains raw fixes in its local queue and uploads them oldest first when connectivity returns. A successful response clears the acknowledged rows.
- **Duplicate, outlier or late point.** Duplicates are skipped. The API can keep outliers for diagnosis while excluding them from stop progression. When a fresh usable fix arrives out of order, the progression runtime can replay stored fixes in recorded order.
- **Trip has already ended.** The API can accept backlog recorded during the trip. Newer fixes after an inferred closure may reopen the run if the backend can reopen it. Fixes beyond the allowed window of a normally completed trip are refused.

### A tracking event becomes an alert

[![Trip logic records the event. The delivery worker selects eligible recipients and sends through a configured provider. A manager can independently open and resolve the event.](architecture/sequence-alert-delivery.png)](architecture/sequence-alert-delivery.png)

The worker sends only eligible events under the organization’s delivery rules. A manager can retrieve and resolve an event independently of a push or email delivery.

[Event API](../fleet-management/routers/events.py) · [Delivery worker](../fleet-management/alert_delivery.py) · [Push and email channels](../fleet-management/notify_channels.py)

## From assignment to completed trip

### Driver trip and live position

> **Manager saves an assignment** → **Driver starts the trip** → **Phone buffers and uploads GPS** → **API checks fixes and updates progress** → **Dashboard and riders request the latest state**

The driver app uses its local Dart rules for tracking on the phone. Accepted, newly recorded fixes advance server progress. The API keeps outliers with rejection information where supported and skips duplicate points.

[assignments](../fleet-management/routers/assignments.py) · [driver-app-tracking-contract](../docs/driver-app-tracking-contract.md) · [trips](../fleet-management/routers/trips.py) · [progress runtime](../fleet-management/progress_runtime.py) · [live](../fleet-management/routers/live.py) · [rider](../fleet-management/routers/rider.py)

- **Start and route load.** The app loads assignments, route stops, a route version and optional guidance. Trips can start manually or from an enabled automatic departure watch. A reminder and `POST /trips/departure-notice` support the planned departure flow. [trips](../fleet-management/routers/trips.py) · [today-and-autotrip-progress](../docs/today-and-autotrip-progress.md) · [route guidance](../fleet-management/route_guidance.py)
- **GPS capture and offline sync.** The phone queues raw GPS points locally and sends them in batches through `POST /trips/{trip_id}/pings`. The API validates timestamps and GPS plausibility, stores points and records decisions. Its response includes accepted and rejected results, trip state, and progress when available. [driver-app-tracking-contract](../docs/driver-app-tracking-contract.md) · [trips](../fleet-management/routers/trips.py) · [gps filter](../fleet-management/gps_filter.py)
- **Stop visits, route matching and ETA.** Usable points feed route matching and stop progression. The backend records arrivals, departures and skipped stops. ETA combines route progress, live movement, historical timings and Mapbox traffic when available, then stores predictions and accuracy data. [progress runtime](../fleet-management/progress_runtime.py) · [route match](../fleet-management/route_match.py) · [stop progress](../fleet-management/stop_progress.py) · [eta runtime](../fleet-management/eta_runtime.py) · [mapbox eta](../fleet-management/mapbox_eta.py)
- **Navigation and speed limits.** The app requests route guidance and can ask the API for a rejoin route. Background jobs build guidance and road speed profiles from the route, Mapbox and OpenStreetMap through Overpass. Route, zone and fleet settings feed speed evaluation. [trips](../fleet-management/routers/trips.py) · [route guidance](../fleet-management/route_guidance.py) · [speed profile](../fleet-management/speed_profile.py) · [speed limits](../fleet-management/routers/speed_limits.py)
- **Heartbeats and connection state.** The app sends heartbeats, foreground/background state, and diagnostic events. The API tracks the last signal alongside the last usable location. The sweeper logs a missing connection and closes stale trips under the configured rules. [trips](../fleet-management/routers/trips.py) · [trip lifecycle](../fleet-management/trip_lifecycle.py) · [trip debug](../fleet-management/routers/trip_debug.py)
- **Trip finish and cancellation.** The driver app can end its run. Managers with trip permissions can cancel a run. Server rules can also complete a trip at the last stop or close a stale one. Completion finalizes outstanding stops, records the end reason and supplies data for trip summaries, ETA learning and evaluation. [trips](../fleet-management/routers/trips.py) · [auto trip](../fleet-management/auto_trip.py) · [trip lifecycle](../fleet-management/trip_lifecycle.py) · [trip summary](../fleet-management/trip_summary.py) · [eta learning](../fleet-management/eta_learning.py)
- **Operations and replay.** Managers request the live map, trip list, historical positions, replay, comparison, notes, exports and diagnostics. The backend serves operational snapshots, stored track data and trip summaries from Supabase. [live](../fleet-management/routers/live.py) · [trip records](../fleet-management/routers/trip_records.py) · [history](../fleet-management/routers/history.py) · [trip debug](../fleet-management/routers/trip_debug.py)

## Rider and school workflows

### School and university rider views

> **Driver uploads trip data** → **Backend stores vehicle and stop progress** → **Parent or student requests their ride** → **API applies rider visibility rules** → **App displays bus, next stop and ETA**

School parents see their children’s rides. University students can browse permitted lines and choose a stop. Both use the same trip engine.

[rider](../fleet-management/routers/rider.py) · [rider runtime](../fleet-management/rider_runtime.py) · [riders-app-report](../docs/riders-app-report.md)

- **School attendance.** Driver or supervisor opens the trip roster, records attendance or a boarding flag, and saves it through the trip API. The school dashboard reads attendance and exports it. Eligible attendance events can notify parents. [trips](../fleet-management/routers/trips.py) · [attendance](../fleet-management/routers/attendance.py) · [rider notify](../fleet-management/rider_notify.py)
- **School changes and requests.** Parents can send trip-change requests, profile-change requests and reports. The office reviews and decides in the dashboard. Approved trip changes can affect rosters and capacity. Parent tracking and inbox views reflect the resulting data. [change requests](../fleet-management/routers/change_requests.py) · [profile requests](../fleet-management/routers/profile_requests.py) · [parent reports](../fleet-management/routers/parent_reports.py) · [capacity logic](../fleet-management/capacity_logic.py)
- **School operations.** Managers view today’s buses, routes, rosters, directory, performance and capacity. The API combines assignments, actual trips, enrolled riders and approved changes. [school](../fleet-management/routers/school.py) · [capacity](../fleet-management/routers/capacity.py) · [passengers](../fleet-management/routers/passengers.py) · [bus drivers](../fleet-management/routers/bus_drivers.py)
- **Rider inbox and preferences.** The rider app loads its inbox, marks messages read and updates its notification preferences. The backend builds rider notices from trip starts, stop progress or ETA, attendance, cancellations, and office notices, scoped to eligible riders. [rider](../fleet-management/routers/rider.py) · [notifications](../fleet-management/routers/notifications.py) · [rider notify](../fleet-management/rider_notify.py)

## Alerts, reports, analytics and releases

### From a trip event to an alert

> **Tracking detects an issue** → **Backend stores the event** → **Delivery worker applies office rules** → **Push or email provider sends it** → **Manager reviews or acknowledges**

The dashboard also reads events directly. Delivery can use browser push, mobile FCM or email when configured. Receipts, retries, escalation and digests use stored delivery state.

[events](../fleet-management/routers/events.py) · [alert delivery](../fleet-management/alert_delivery.py) · [notify channels](../fleet-management/notify_channels.py) · [notify](../fleet-management/routers/notify.py)

### How an APK reaches a phone

> **Admin requests signed upload links** → **Browser uploads APK parts to Storage** → **API inspects and publishes release** → **Phone checks for updates** → **Phone downloads from Storage**

The API controls release eligibility and signs the storage URLs. The browser and phone transfer the APK data directly with Supabase Storage.

[app updates](../fleet-management/routers/app_updates.py) · [page](../fleet-dashboard/app/dashboard/app-releases/page.tsx)

- **Alert detection and review.** Trip ingestion and lifecycle logic detect events including speeding, off-route movement, long stops and connectivity gaps. Managers configure rules and severity, examine context, add notes, mark as seen, resolve or send rider notices. [trips](../fleet-management/routers/trips.py) · [trip lifecycle](../fleet-management/trip_lifecycle.py) · [alert rules](../fleet-management/routers/alert_rules.py) · [events](../fleet-management/routers/events.py) · [log settings](../fleet-management/routers/log_settings.py)
- **Push registration and delivery.** The browser registers a service worker and a Web Push subscription. Mobile clients can register a device with the API for FCM. The backend dispatches through provider endpoints and records delivery outcomes and supported receipts. [push](../fleet-dashboard/lib/push.ts) · [devices](../fleet-management/routers/devices.py) · [notify](../fleet-management/routers/notify.py) · [notify channels](../fleet-management/notify_channels.py)
- **Reports and scheduled delivery.** Managers request reports, PDF or applicable exports, and create email schedules. The report worker finds due schedules, generates and sends PDFs through Brevo or Resend when configured, then records attempts and retries. A send-now endpoint can trigger a delivery. [reports](../fleet-management/routers/reports.py) · [report schedules](../fleet-management/routers/report_schedules.py) · [report mailer](../fleet-management/report_mailer.py)
- **Performance and analytics.** Managers request driver evaluation, trip and school performance, and ETA quality. Inputs include trip summaries, stop events, alert episodes and ETA observations. The scoring API supports settings, review exclusions and recomputation. Platform administrators can view finance and fleet totals. [scoring](../fleet-management/routers/scoring.py) · [eta](../fleet-management/routers/eta.py) · [school](../fleet-management/routers/school.py) · [finance](../fleet-management/routers/finance.py) · [dashboard](../fleet-management/routers/dashboard.py)
- **App releases and phone readiness.** Admin requests signed upload links, uploads APK parts directly to the private Supabase Storage bucket, then asks the API to inspect and publish the release. The phone checks `GET /app/update` and uses signed URLs to download it. Phones report update and readiness events for managers to review. [app updates](../fleet-management/routers/app_updates.py) · [page](../fleet-dashboard/app/dashboard/app-releases/page.tsx) · [publish release](../qa/publish_release.py)
- **Branding and logo delivery.** The branding API stores organization logo assets in Supabase Storage and returns logo URLs. The web and mobile clients can display those URLs, and the backend fetches the logo for branded PDF reports. [branding](../fleet-management/routers/branding.py) · [branding](../fleet-management/branding.py)

## Workers inside the API process

### What starts the workers

> **FastAPI starts** → **Startup hooks launch enabled jobs** → **Jobs read and update Supabase** → **Relevant jobs call external providers**

Worker availability depends on configuration and required migrations. The health endpoint reports the lifecycle sweeper’s state.

[main](../fleet-management/main.py)

- **Trip lifecycle sweeper.** Checks active trips for missing signals and stale runs. Updates connection and trip state, and can trigger automatic completion. [trip lifecycle](../fleet-management/trip_lifecycle.py)
- **Trip summary maintenance.** Processes completed trips to calculate distance, speed, moving time and gaps for list and reporting views. [trip summary](../fleet-management/trip_summary.py)
- **Scheduled report mailer.** Reads due report schedules, generates PDF attachments, sends mail and records delivery attempts. [report mailer](../fleet-management/report_mailer.py)
- **Road speed-profile maintenance.** Refreshes missing, edited or due profiles using Overpass and optional Mapbox matching. [speed profile](../fleet-management/speed_profile.py)
- **Route guidance maintenance.** Builds or refreshes driver guidance for eligible routes and stores the result for the app. [route guidance](../fleet-management/route_guidance.py)
- **Alert delivery worker.** Plans notification delivery, sends and retries, escalates, and schedules digests. [alert delivery](../fleet-management/alert_delivery.py)
- **Demo simulator.** Uses virtual drivers and ordinary trip handlers for organizations marked as demo. Run state is stored in Supabase. [demo runner](../fleet-management/demo_runner.py)

## How changes reach the services

### Backend image pipeline in GitHub

> **Backend changes on main** → **GitHub builds Docker image** → **CI tests image and health** → **CI publishes to Docker Hub** → **Railway workflow requests redeploy**

The workflow tests pull requests too. Image publishing is limited to eligible main runs. The redeploy workflow listens for a successful eligible build and can also be run manually.

[backend-container](../.github/workflows/backend-container.yml) · [deploy-railway](../.github/workflows/deploy-railway.yml)

### Tracking parity in GitHub

> **Matching push, pull request or manual run** → **Python runs vector freshness checks** → **Dart analyzes the shared package** → **Dart replays the same GPS scenarios**

The parity job checks GPS filtering, stop progression and route matching using shared test vectors. Its current path filters omit `fleet-management/route_match.py` as a standalone trigger.

[shared-tracking-rules](../.github/workflows/shared-tracking-rules.yml) · [test vectors fresh](../fleet-management/tests/test_vectors_fresh.py) · [vectors test](../shared/dart/test/vectors_test.dart)

- **Dashboard publication.** Project records document Next.js dashboard deployment from main to Vercel. The dashboard serves manager, platform admin, and public map pages and calls the configured FastAPI URL. [tracking-fix-progress](../docs/tracking-fix-progress.md) · [manager](../fleet-dashboard/lib/manager.ts)
- **Railway deployment paths.** The checked-in GitHub workflow describes a Docker Hub redeploy. Project records also document Railway’s native GitHub trigger on main after CI checks. The active Railway source and trigger were not verified for this diagram. [deploy-railway](../.github/workflows/deploy-railway.yml) · [tracking-fix-progress](../docs/tracking-fix-progress.md)
- **Flutter builds and distribution.** The Flutter app is maintained in the separate RouteMind-app repository. Android releases are built there and can be distributed using the signed APK flow documented above. [driver-app-tracking-contract](../docs/driver-app-tracking-contract.md) · [app updates](../fleet-management/routers/app_updates.py)
- **Database migrations and environment.** SQL migrations live under `fleet-management/migrations/`. The reviewed GitHub workflows build, test and deploy the API. Migration scripts are applied to the target Supabase database as a separate operation in the project records. [backend-container](../.github/workflows/backend-container.yml) · [deploy-railway](../.github/workflows/deploy-railway.yml) · [riders-app-report](../docs/riders-app-report.md)
- **AWS infrastructure definition.** The Terraform directory provisions an EC2 instance, with options to create or reuse an AWS VPC and subnet. EC2 initialization enables Docker. This is a separate infrastructure definition in the repo. The application hosting documented above is Railway and Vercel. [main](../Infrastructure/main.tf) · [user-data](../Infrastructure/modules/ec2/user-data.sh)

## All application HTTP routes

267 application endpoints across 46 router modules and the health endpoint. Open any group below for every declared HTTP call. `GET /` reports API health, build and sweeper status.

### Accounts, fleet configuration and admin

<details>
<summary>auth 7 routes</summary>

- `POST /auth/login`
- `GET /auth/me`
- `POST /auth/passenger/login`
- `POST /auth/refresh`
- `POST /auth/change-password`
- `POST /auth/super-admin/login`
- `GET /auth/super-admin/me`

[auth](../fleet-management/routers/auth.py)

</details>

<details>
<summary>accounts 4 routes</summary>

- `GET /accounts/{account_id}/sign-in`
- `POST /accounts/{account_id}/reset-password`
- `GET /admin/accounts/{account_id}/sign-in`
- `POST /admin/accounts/{account_id}/reset-password`

[accounts](../fleet-management/routers/accounts.py)

</details>

<details>
<summary>organizations 10 routes</summary>

- `GET /organizations/tracking-hours`
- `PATCH /organizations/tracking-hours`
- `GET /organizations`
- `POST /organizations`
- `GET /organizations/feature-catalog/{module}`
- `GET /organizations/{org_id}`
- `PATCH /organizations/{org_id}`
- `PATCH /organizations/{org_id}/status`
- `DELETE /organizations/{org_id}`
- `POST /organizations/{org_id}/impersonate`

[organizations](../fleet-management/routers/organizations.py)

</details>

<details>
<summary>admin 6 routes</summary>

- `GET /admin/vehicles`
- `GET /admin/drivers`
- `GET /admin/users`
- `POST /admin/users`
- `PATCH /admin/users/{user_id}`
- `DELETE /admin/users/{user_id}`

[admin](../fleet-management/routers/admin.py)

</details>

<details>
<summary>branding 6 routes</summary>

- `GET /branding/me`
- `PUT /branding/logo`
- `DELETE /branding/logo`
- `PUT /branding/orgs/{org_id}/logo`
- `DELETE /branding/orgs/{org_id}/logo`
- `GET /branding/orgs/{org_id}`

[branding](../fleet-management/routers/branding.py)

</details>

<details>
<summary>users 3 routes</summary>

- `POST /users`
- `GET /users`
- `PATCH /users/{user_id}`

[users](../fleet-management/routers/users.py)

</details>

<details>
<summary>drivers 5 routes</summary>

- `POST /drivers`
- `POST /drivers/bulk`
- `GET /drivers`
- `PATCH /drivers/{driver_id}`
- `DELETE /drivers/{driver_id}`

[drivers](../fleet-management/routers/drivers.py)

</details>

<details>
<summary>driver groups 6 routes</summary>

- `GET /driver-groups`
- `POST /driver-groups`
- `PATCH /driver-groups/{group_id}`
- `DELETE /driver-groups/{group_id}`
- `POST /driver-groups/{group_id}/members`
- `DELETE /driver-groups/{group_id}/members/{driver_id}`

[driver groups](../fleet-management/routers/driver_groups.py)

</details>

<details>
<summary>bus drivers 5 routes</summary>

- `GET /bus-drivers`
- `POST /bus-drivers`
- `PATCH /bus-drivers/{bus_driver_id}`
- `DELETE /bus-drivers/{bus_driver_id}`
- `POST /bus-drivers/bulk`

[bus drivers](../fleet-management/routers/bus_drivers.py)

</details>

<details>
<summary>vehicles 5 routes</summary>

- `POST /vehicles`
- `POST /vehicles/bulk`
- `GET /vehicles`
- `PATCH /vehicles/{vehicle_id}`
- `DELETE /vehicles/{vehicle_id}`

[vehicles](../fleet-management/routers/vehicles.py)

</details>

<details>
<summary>centers 4 routes</summary>

- `GET /centers`
- `POST /centers`
- `PATCH /centers/{center_id}`
- `DELETE /centers/{center_id}`

[centers](../fleet-management/routers/centers.py)

</details>

<details>
<summary>routes 6 routes</summary>

- `POST /routes`
- `GET /routes`
- `PATCH /routes/{route_id}`
- `GET /routes/{route_id}/learned-times`
- `GET /routes/{route_id}/on-time`
- `DELETE /routes/{route_id}`

[routes](../fleet-management/routers/routes.py)

</details>

<details>
<summary>assignments 4 routes</summary>

- `POST /assignments`
- `PATCH /assignments/{assignment_id}`
- `DELETE /assignments/{assignment_id}`
- `GET /assignments`

[assignments](../fleet-management/routers/assignments.py)

</details>

### Trips, tracking and live operations

<details>
<summary>trips 25 routes</summary>

- `GET /trips/my-assignments`
- `POST /trips/start`
- `POST /trips/departure-notice`
- `POST /trips/{trip_id}/end`
- `POST /trips/{trip_id}/cancel`
- `GET /trips/{trip_id}/status`
- `POST /trips/{trip_id}/pings`
- `POST /trips/{trip_id}/heartbeat`
- `POST /trips/{trip_id}/app-state`
- `POST /trips/{trip_id}/events`
- `GET /trips/{trip_id}/progress`
- `GET /trips/{trip_id}/route-stops`
- `GET /trips/my-schedule`
- `GET /trips/route-map/{route_id}`
- `GET /trips/route-version/{route_id}`
- `GET /trips/route-guidance/{route_id}`
- `POST /trips/route-guidance/{route_id}/rejoin`
- `GET /trips/{trip_id}/students`
- `POST /trips/{trip_id}/attendance`
- `POST /trips/{trip_id}/boarding-flag`
- `POST /trips/{trip_id}/stop-visits`
- `GET /trips/{trip_id}/stop-visits`
- `GET /trips/{trip_id}/pings`
- `GET /trips/{trip_id}/stop-events`
- `GET /trips`

[trips](../fleet-management/routers/trips.py)

</details>

<details>
<summary>trip records 11 routes</summary>

- `GET /trip-records`
- `GET /trip-records/export`
- `GET /trip-records/find`
- `GET /trip-records/compare`
- `GET /trip-records/{ref}`
- `GET /trip-records/{trip_id}/track`
- `GET /trip-records/{trip_id}/logs/{kind}`
- `GET /trip-records/{trip_id}/logs/{kind}/export`
- `POST /trip-records/{ref}/notes`
- `DELETE /trip-records/notes/{note_id}`
- `POST /trip-records/{trip_id}/review`

[trip records](../fleet-management/routers/trip_records.py)

</details>

<details>
<summary>trip debug 3 routes</summary>

- `GET /trip-debug/trips`
- `GET /trip-debug/{trip_id}`
- `GET /trip-debug/{trip_id}/export`

[trip debug](../fleet-management/routers/trip_debug.py)

</details>

<details>
<summary>dashboard 1 routes</summary>

- `GET /dashboard/summary`

[dashboard](../fleet-management/routers/dashboard.py)

</details>

<details>
<summary>today 1 routes</summary>

- `GET /today`

[today](../fleet-management/routers/today.py)

</details>

<details>
<summary>live 2 routes</summary>

- `GET /live/positions`
- `GET /live/drivers`

[live](../fleet-management/routers/live.py)

</details>

<details>
<summary>history 1 routes</summary>

- `GET /history`

[history](../fleet-management/routers/history.py)

</details>

<details>
<summary>tracking 1 routes</summary>

- `GET /track/{share_token}`

[tracking](../fleet-management/routers/tracking.py)

</details>

<details>
<summary>logs 3 routes</summary>

- `GET /logs/today`
- `GET /logs/all`
- `GET /logs/driver/{driver_id}`

[logs](../fleet-management/routers/logs.py)

</details>

<details>
<summary>log settings 6 routes</summary>

- `GET /log-settings`
- `PATCH /log-settings`
- `GET /log-settings/auto-trip`
- `PATCH /log-settings/auto-trip`
- `GET /log-settings/severity`
- `PATCH /log-settings/severity`

[log settings](../fleet-management/routers/log_settings.py)

</details>

<details>
<summary>speed limits 11 routes</summary>

- `GET /speed-limits/settings`
- `PATCH /speed-limits/settings`
- `GET /speed-limits/routes`
- `GET /speed-limits/routes/{route_id}`
- `PATCH /speed-limits/routes/{route_id}`
- `POST /speed-limits/routes/{route_id}/rebuild`
- `GET /speed-limits/zones`
- `POST /speed-limits/zones`
- `PATCH /speed-limits/zones/{zone_id}`
- `DELETE /speed-limits/zones/{zone_id}`
- `GET /speed-limits/trips/{trip_id}`

[speed limits](../fleet-management/routers/speed_limits.py)

</details>

<details>
<summary>eta 4 routes</summary>

- `GET /eta/accuracy`
- `GET /eta/accuracy/org`
- `PATCH /eta/trips/{trip_id}/test`
- `GET /eta/routes/{route_id}/quality`

[eta](../fleet-management/routers/eta.py)

</details>

<details>
<summary>demo 5 routes</summary>

- `GET /demo`
- `POST /demo/runs`
- `POST /demo/fleet`
- `POST /demo/runs/{run_id}/stop`
- `PUT /demo/schedule`

[demo](../fleet-management/routers/demo.py)

</details>

### Rider and school workflows

<details>
<summary>rider 13 routes</summary>

- `GET /rider/config`
- `GET /rider/school/home`
- `GET /rider/university/home`
- `GET /rider/university/lines`
- `GET /rider/university/lines/{route_id}`
- `PUT /rider/university/stop`
- `GET /rider/buses`
- `GET /rider/prefs`
- `PUT /rider/prefs`
- `GET /rider/inbox`
- `POST /rider/inbox/read`
- `GET /rider/admin/settings`
- `PUT /rider/admin/settings`

[rider](../fleet-management/routers/rider.py)

</details>

<details>
<summary>passenger 6 routes</summary>

- `GET /passenger/my-children`
- `GET /passenger/change-options`
- `GET /passenger/change-requests`
- `GET /passenger/children/{student_id}/track`
- `GET /passenger/me/track`
- `GET /passenger/live`

[passenger](../fleet-management/routers/passenger.py)

</details>

<details>
<summary>passengers 7 routes</summary>

- `POST /passengers`
- `GET /passengers`
- `GET /passengers/parents`
- `PATCH /passengers/{passenger_id}`
- `DELETE /passengers/{passenger_id}`
- `POST /passengers/bulk`
- `POST /passengers/bulk-students`

[passengers](../fleet-management/routers/passengers.py)

</details>

<details>
<summary>school 6 routes</summary>

- `GET /school/settings`
- `PUT /school/settings`
- `GET /school/buses-live`
- `GET /school/directory`
- `GET /school/buses-today`
- `GET /school/performance`

[school](../fleet-management/routers/school.py)

</details>

<details>
<summary>attendance 2 routes</summary>

- `GET /attendance/export`
- `GET /attendance/columns`

[attendance](../fleet-management/routers/attendance.py)

</details>

<details>
<summary>capacity 2 routes</summary>

- `GET /capacity/routes`
- `GET /capacity/routes/{route_id}`

[capacity](../fleet-management/routers/capacity.py)

</details>

<details>
<summary>change requests 3 routes</summary>

- `POST /change-requests`
- `GET /change-requests`
- `POST /change-requests/{req_id}/decision`

[change requests](../fleet-management/routers/change_requests.py)

</details>

<details>
<summary>profile requests 4 routes</summary>

- `GET /profile-requests/me`
- `POST /profile-requests`
- `GET /profile-requests`
- `POST /profile-requests/{req_id}/decision`

[profile requests](../fleet-management/routers/profile_requests.py)

</details>

<details>
<summary>parent reports 4 routes</summary>

- `POST /parent-reports`
- `GET /parent-reports/mine`
- `GET /parent-reports`
- `POST /parent-reports/{report_id}/resolve`

[parent reports](../fleet-management/routers/parent_reports.py)

</details>

<details>
<summary>notifications 4 routes</summary>

- `GET /notifications`
- `GET /notifications/unread-count`
- `POST /notifications/{notification_id}/read`
- `POST /notifications/read-all`

[notifications](../fleet-management/routers/notifications.py)

</details>

### Alerts, reports, releases and analytics

<details>
<summary>events 16 routes</summary>

- `GET /events`
- `GET /events/pulse`
- `POST /events/{event_id}/resolve`
- `POST /events/bulk`
- `POST /events/{event_id}/note`
- `POST /events/{event_id}/feedback`
- `POST /events/{event_id}/called`
- `POST /events/{event_id}/notify-riders`
- `GET /events/{event_id}/context`
- `GET /events/digest`
- `GET /events/tuning`
- `POST /events/tuning/apply`
- `GET /events/export`
- `POST /events/mark-all-read`
- `PATCH /events/{event_id}`
- `GET /events/{event_id}`

[events](../fleet-management/routers/events.py)

</details>

<details>
<summary>alert rules 4 routes</summary>

- `POST /alert-rules`
- `GET /alert-rules`
- `PATCH /alert-rules/{rule_id}`
- `DELETE /alert-rules/{rule_id}`

[alert rules](../fleet-management/routers/alert_rules.py)

</details>

<details>
<summary>alerts 3 routes</summary>

- `GET /alerts`
- `POST /alerts/mark-all-read`
- `PATCH /alerts/{alert_id}`

[alerts](../fleet-management/routers/alerts.py)

</details>

<details>
<summary>notify 12 routes</summary>

- `GET /notify/me`
- `PUT /notify/me/prefs`
- `POST /notify/push/subscribe`
- `POST /notify/push/unsubscribe`
- `POST /notify/push/renew`
- `POST /notify/receipt`
- `POST /notify/test`
- `GET /notify/deliveries`
- `POST /notify/seen/{event_id}`
- `GET /notify/org`
- `PUT /notify/org`
- `GET /notify/log`

[notify](../fleet-management/routers/notify.py)

</details>

<details>
<summary>devices 5 routes</summary>

- `POST /devices/register`
- `POST /devices/unregister`
- `GET /devices/mine`
- `POST /devices/test`
- `GET /devices/status`

[devices](../fleet-management/routers/devices.py)

</details>

<details>
<summary>report schedules 5 routes</summary>

- `GET /report-schedules`
- `GET /report-schedules/deliveries`
- `POST /report-schedules/{schedule_id}/send-now`
- `POST /report-schedules`
- `DELETE /report-schedules/{schedule_id}`

[report schedules](../fleet-management/routers/report_schedules.py)

</details>

<details>
<summary>reports 2 routes</summary>

- `GET /reports`
- `GET /reports/pdf`

[reports](../fleet-management/routers/reports.py)

</details>

<details>
<summary>app updates 11 routes</summary>

- `POST /admin/app-releases/upload-urls`
- `POST /admin/app-releases/inspect`
- `POST /admin/app-releases`
- `DELETE /admin/app-releases/uploads/{upload_id}`
- `PATCH /admin/app-releases/{release_id}`
- `DELETE /admin/app-releases/{release_id}`
- `GET /admin/app-releases`
- `GET /app/update`
- `POST /app/update-events`
- `POST /drivers/me/readiness`
- `GET /drivers/{driver_id}/readiness`

[app updates](../fleet-management/routers/app_updates.py)

</details>

<details>
<summary>scoring 11 routes</summary>

- `GET /scoring/overview`
- `GET /scoring/subjects/{kind}/{subject_id}`
- `GET /scoring/trips/{trip_id}`
- `POST /scoring/exclusions`
- `POST /scoring/exclusions/{exclusion_id}/restore`
- `GET /scoring/report`
- `GET /scoring/highlight`
- `GET /scoring/settings`
- `PUT /scoring/settings`
- `POST /scoring/recompute`
- `GET /scoring/me`

[scoring](../fleet-management/routers/scoring.py)

</details>

<details>
<summary>finance 1 routes</summary>

- `GET /finance`

[finance](../fleet-management/routers/finance.py)

</details>

The system map follows this repository. Mobile behavior follows the documented contracts and reports for the separate RouteMind-app repository.
