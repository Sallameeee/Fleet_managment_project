-- 055: driver evaluation (docs/driver-scoring-design.md).
--
-- Additive only: three NEW tables, no existing table or row changes.
-- Safe to run twice. RLS on, no policy: only the backend (service role) reads
-- and writes them; the API applies its own org checks. Settings need no column
-- (organizations.log_settings.driver_scoring, jsonb from 043).
--
--   driver_trip_scores       one row per finished trip: what happened (measures,
--                            extracted once and kept, because the app event log
--                            is purged after 30 days) and how the evaluation
--                            judged it (criteria, facts, decisions, totals)
--   driver_scores            the evaluation history: one row per person per week
--                            (Saturday to Friday) and per day with trips, with the
--                            settings fingerprint and rule version used
--   driver_score_exclusions  an admin's "exclude from the evaluation" with the
--                            reason; restoring keeps the row (audit trail)

create table if not exists public.driver_trip_scores (
  trip_id         uuid primary key references public.trips(id) on delete cascade,
  org_id          uuid not null references public.organizations(id) on delete cascade,
  driver_id       uuid,
  bus_driver_id   uuid,
  route_id        uuid,
  trip_date       date,
  started_at      timestamptz,
  rules_version   integer not null default 1,
  measures        jsonb not null default '{}'::jsonb,
  status          text not null default 'measured' check (status in ('measured', 'scored', 'excluded')),
  excluded_reasons text[] not null default '{}',
  criteria        jsonb not null default '{}'::jsonb,
  facts           jsonb not null default '[]'::jsonb,
  decisions       jsonb not null default '[]'::jsonb,
  totals          jsonb not null default '{}'::jsonb,
  measured_at     timestamptz not null default now(),
  scored_at       timestamptz
);
create index if not exists driver_trip_scores_org_idx on public.driver_trip_scores (org_id, started_at desc);
create index if not exists driver_trip_scores_driver_idx on public.driver_trip_scores (driver_id, started_at desc);
create index if not exists driver_trip_scores_bus_driver_idx on public.driver_trip_scores (bus_driver_id, started_at desc);

create table if not exists public.driver_scores (
  id            bigserial primary key,
  org_id        uuid not null references public.organizations(id) on delete cascade,
  subject_kind  text not null check (subject_kind in ('driver', 'bus_driver', 'supervisor')),
  subject_id    uuid not null,
  period        text not null check (period in ('week', 'day')),
  period_start  date not null,
  status        text not null check (status in ('rated', 'pending')),
  score         numeric,
  stars         numeric,
  rank          integer,
  rank_of       integer,
  trend         text check (trend is null or trend in ('up', 'down', 'steady')),
  trend_delta   numeric,
  trips         integer not null default 0,
  days          integer not null default 0,
  criteria      jsonb not null default '{}'::jsonb,
  factors       jsonb not null default '{}'::jsonb,
  config_fp     text,
  rules_version integer,
  computed_at   timestamptz not null default now(),
  unique (org_id, subject_kind, subject_id, period, period_start)
);
create index if not exists driver_scores_org_period_idx on public.driver_scores (org_id, period, period_start desc);
create index if not exists driver_scores_subject_idx on public.driver_scores (subject_id, period, period_start desc);

create table if not exists public.driver_score_exclusions (
  id            uuid primary key default gen_random_uuid(),
  org_id        uuid not null references public.organizations(id) on delete cascade,
  trip_id       uuid references public.trips(id) on delete cascade,
  assignment_id uuid references public.assignments(id) on delete cascade,
  reason        text not null check (char_length(reason) between 3 and 500),
  created_by    uuid,
  created_at    timestamptz not null default now(),
  restored_by   uuid,
  restored_at   timestamptz,
  restore_note  text check (restore_note is null or char_length(restore_note) <= 500),
  check (trip_id is not null or assignment_id is not null)
);
create index if not exists driver_score_exclusions_org_idx on public.driver_score_exclusions (org_id, created_at desc);
create index if not exists driver_score_exclusions_trip_idx on public.driver_score_exclusions (trip_id);
create index if not exists driver_score_exclusions_asg_idx on public.driver_score_exclusions (assignment_id);

alter table public.driver_trip_scores enable row level security;
alter table public.driver_scores enable row level security;
alter table public.driver_score_exclusions enable row level security;
