-- 064 — Trustworthy alerts and clean data (study items 1, 2, 3, 12).
--
-- * location_pings.speed_accuracy: the phone's own speed accuracy (m/s). The
--   app now sends null when it has no speed (never 0) plus this accuracy.
-- * trips.is_test_source / is_test_reasons: test trips found automatically
--   ('auto', with the reasons) vs an admin's decision ('admin', always final).
-- * alert_events.severity_original / severity_rules_v: when severity is
--   recomputed with the recalibrated rules, the level the event had before is
--   kept, so nothing is lost.
-- * alert_events_archive: an exact copy of any derived event row taken out of
--   view (a brief speed reading that does not count, an impossible off-route
--   distance). The raw `alerts` rows are never touched.
-- * report_deliveries: every scheduled report sent (or failed), with retries;
--   report_schedules gets its last delivery.
--
-- Safe and repeatable: only adds; never deletes or rewrites data.

alter table public.location_pings add column if not exists speed_accuracy real;

alter table public.trips add column if not exists is_test_source text;
alter table public.trips add column if not exists is_test_reasons jsonb;
update public.trips set is_test_source = 'admin'
 where is_test_source is null and is_test_set_by is not null;

alter table public.alert_events add column if not exists severity_original text;
alter table public.alert_events add column if not exists severity_rules_v smallint;

create table if not exists public.alert_events_archive (
  id uuid primary key default gen_random_uuid(),
  event_id uuid not null,
  org_id uuid,
  trip_id uuid,
  reason text not null,
  row_data jsonb not null,
  archived_at timestamptz not null default now()
);
create unique index if not exists alert_events_archive_event_idx on public.alert_events_archive (event_id);
create index if not exists alert_events_archive_org_idx on public.alert_events_archive (org_id, archived_at desc);
alter table public.alert_events_archive enable row level security;

alter table public.report_schedules add column if not exists last_sent_at timestamptz;
alter table public.report_schedules add column if not exists last_status text;
alter table public.report_schedules add column if not exists language text;

create table if not exists public.report_deliveries (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  schedule_id uuid references public.report_schedules(id) on delete set null,
  period_key text not null,
  period_start timestamptz,
  period_end timestamptz,
  recipients text,
  subject text,
  status text not null default 'pending',
  attempts integer not null default 0,
  provider text,
  provider_id text,
  error text,
  pdf_bytes integer,
  created_at timestamptz not null default now(),
  sent_at timestamptz,
  next_try_at timestamptz
);
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'report_deliveries_status_chk') then
    alter table public.report_deliveries
      add constraint report_deliveries_status_chk check (status in ('pending', 'sent', 'failed', 'skipped'));
  end if;
end $$;
create unique index if not exists report_deliveries_once_idx on public.report_deliveries (schedule_id, period_key);
create index if not exists report_deliveries_org_idx on public.report_deliveries (org_id, created_at desc);
alter table public.report_deliveries enable row level security;
