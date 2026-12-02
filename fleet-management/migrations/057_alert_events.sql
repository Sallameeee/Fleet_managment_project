-- 057: the EVENT model (alerts Task 2) — event_engine.py.
--
-- One row per real-world occurrence on a trip, with a lifecycle (ongoing ->
-- ended), a severity (green / yellow / red) and a complete record: start, end,
-- duration, peak value and where/when it happened, the limit in force and its
-- source, the moments each level was reached, the escalations seen live, the
-- bilingual text, and a snapshot of the driven track.
--
-- The `alerts` table is NOT changed: it stays the raw log (Logs page, History,
-- passenger feeds, trip debug, driver evaluation). An event lists the raw rows
-- it covers in `alert_ids`. Historical alerts were converted into events by
-- event_convert.py; `alert_event_conversions` records every converted row
-- (the original rows are never deleted or rewritten).
--
-- `type` is text on purpose: later tasks add event types (early / late
-- arrival, ...) without an enum migration. Shared by both modules (org-scoped).
-- Safe to run twice.

create table if not exists public.alert_events (
  id              uuid primary key default gen_random_uuid(),
  org_id          uuid not null references public.organizations(id) on delete cascade,
  trip_id         uuid references public.trips(id) on delete cascade,
  driver_id       uuid references public.profiles(id) on delete cascade,
  vehicle_id      uuid,
  route_id        uuid,
  assignment_id   uuid,
  type            text not null,
  kind            text not null default 'episode' check (kind in ('episode', 'instant')),
  event_key       text not null,
  status          text not null default 'ended' check (status in ('ongoing', 'ended')),
  severity        text not null default 'green' check (severity in ('green', 'yellow', 'red')),
  started_at      timestamptz not null,
  ended_at        timestamptz,
  duration_s      double precision,
  last_seen_at    timestamptz,
  lat             double precision,
  lng             double precision,
  end_lat         double precision,
  end_lng         double precision,
  peak_value      double precision,
  peak_at         timestamptz,
  peak_lat        double precision,
  peak_lng        double precision,
  value_unit      text,
  limit_value     double precision,
  limit_source    text,
  metrics         jsonb not null default '{}'::jsonb,
  context         jsonb not null default '{}'::jsonb,
  levels          jsonb not null default '{}'::jsonb,
  escalations     jsonb not null default '[]'::jsonb,
  message_en      text,
  message_ar      text,
  track           jsonb,
  alert_ids       uuid[] not null default '{}',
  source          text not null default 'live' check (source in ('live', 'converted')),
  is_read         boolean not null default false,
  notified_at     timestamptz,
  notify_sound    boolean,
  notify_count    integer not null default 0,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  constraint alert_events_org_key unique (org_id, event_key)
);

create index if not exists alert_events_org_started_idx on public.alert_events (org_id, started_at desc);
create index if not exists alert_events_org_sev_idx on public.alert_events (org_id, severity, started_at desc);
create index if not exists alert_events_trip_idx on public.alert_events (trip_id, type, started_at);
create index if not exists alert_events_driver_idx on public.alert_events (org_id, driver_id, started_at desc);
create index if not exists alert_events_vehicle_idx on public.alert_events (org_id, vehicle_id, started_at desc);
create index if not exists alert_events_route_idx on public.alert_events (org_id, route_id, started_at desc);
create index if not exists alert_events_unread_idx on public.alert_events (org_id) where is_read = false;
create index if not exists alert_events_ongoing_idx on public.alert_events (status) where status = 'ongoing';
create index if not exists alert_events_notified_idx on public.alert_events (org_id, notified_at desc) where notified_at is not null;
create index if not exists alert_events_assignment_idx on public.alert_events (assignment_id, type) where assignment_id is not null;

alter table public.alert_events enable row level security;
drop policy if exists alert_events_read_org on public.alert_events;
create policy alert_events_read_org on public.alert_events for select using (org_id = auth_org_id());
drop policy if exists alert_events_update_org on public.alert_events;
create policy alert_events_update_org on public.alert_events for update using (org_id = auth_org_id());

-- Ledger of the historical conversion: one row per ORIGINAL alerts row, saying
-- which event now represents it and by which rule. Re-running the conversion
-- skips rows already here (idempotent); nothing in `alerts` is touched.
create table if not exists public.alert_event_conversions (
  alert_id      uuid primary key references public.alerts(id) on delete cascade,
  event_id      uuid references public.alert_events(id) on delete set null,
  org_id        uuid not null references public.organizations(id) on delete cascade,
  rule          text not null,
  run_id        text not null,
  note          text,
  converted_at  timestamptz not null default now()
);
create index if not exists alert_event_conversions_event_idx on public.alert_event_conversions (event_id);
alter table public.alert_event_conversions enable row level security;
drop policy if exists alert_event_conversions_read_org on public.alert_event_conversions;
create policy alert_event_conversions_read_org on public.alert_event_conversions for select using (org_id = auth_org_id());
