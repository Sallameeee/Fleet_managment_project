-- 063 — Alerts Task 5: close the loop on every alert.
--
-- * alert_events gets its outcome: handled / false alarm / test, by whom, when,
--   with a short note. Distinct from is_read (seen). A false alarm or a test
--   is left out of driver scores and reports.
-- * alert_event_actions: the audit log of everything done to an alert
--   (handled, reopened, false alarm, test, note, called the driver, riders
--   notified, "this kind of alert isn't useful").
-- * rider_notices: a short delay notice for the riders of a route (University
--   riders read it in the app; School parents get the existing notification).
--
-- Safe and repeatable: only adds; never deletes or rewrites data.

alter table public.alert_events add column if not exists resolution text;
alter table public.alert_events add column if not exists resolved_at timestamptz;
alter table public.alert_events add column if not exists resolved_by uuid;
alter table public.alert_events add column if not exists resolved_by_name text;
alter table public.alert_events add column if not exists resolution_note text;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'alert_events_resolution_chk') then
    alter table public.alert_events
      add constraint alert_events_resolution_chk check (resolution is null or resolution in ('handled', 'false_alarm', 'test'));
  end if;
end $$;

create index if not exists alert_events_org_resolution_idx on public.alert_events (org_id, resolution, started_at desc);
create index if not exists alert_events_org_updated_idx on public.alert_events (org_id, updated_at desc);
create index if not exists alert_events_org_type_idx on public.alert_events (org_id, type, started_at desc);

create table if not exists public.alert_event_actions (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  event_id uuid not null references public.alert_events(id) on delete cascade,
  kind text not null,
  note text,
  actor_id uuid,
  actor_name text,
  meta jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists alert_event_actions_event_idx on public.alert_event_actions (event_id, created_at);
create index if not exists alert_event_actions_org_idx on public.alert_event_actions (org_id, kind, created_at desc);
alter table public.alert_event_actions enable row level security;
drop policy if exists alert_event_actions_read_org on public.alert_event_actions;
create policy alert_event_actions_read_org on public.alert_event_actions for select using (org_id = auth_org_id());

create table if not exists public.rider_notices (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  route_id uuid,
  trip_id uuid,
  event_id uuid,
  message_en text not null,
  message_ar text not null,
  created_by uuid,
  created_by_name text,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);
create index if not exists rider_notices_route_idx on public.rider_notices (org_id, route_id, expires_at desc);
alter table public.rider_notices enable row level security;
drop policy if exists rider_notices_read_org on public.rider_notices;
create policy rider_notices_read_org on public.rider_notices for select using (org_id = auth_org_id());
