-- 054: learning ETA + its measurement (docs/route-eta-progress.md, Parts B-C).
--
-- Additive only: new nullable / defaulted columns and new tables. No existing
-- row changes value (trips.is_test defaults to false for every trip).
-- Safe to run twice. Every new table: RLS on, no policy (service role only; the
-- API reads them for org admins / super admins with its own checks).
--
--   trips.is_test             admin flag "رحلة تجريبية": never teaches the ETA,
--                             never counts in accuracy
--   location_pings.mocked     the phone said the fix came from a mock provider
--   eta_trip_log              one row per finished trip the learner looked at:
--                             eligible or not, and why (data-cleaning rules)
--   eta_samples               stretch travel times / stop dwell times from
--                             eligible trips (plus excluded outliers, flagged)
--   eta_models                learned robust statistics per route (one row)
--   eta_live                  the current prediction of a running trip (one row)
--   eta_snapshots             what each source predicted, about once a minute
--   eta_accuracy              predicted vs actual arrival at 30/15/10/5 minutes
--   eta_mapbox_usage          Directions API calls per month (free-tier guard)

alter table public.trips add column if not exists is_test boolean not null default false;
alter table public.trips add column if not exists is_test_set_by uuid;
alter table public.trips add column if not exists is_test_set_at timestamptz;
alter table public.location_pings add column if not exists mocked boolean;

create table if not exists public.eta_trip_log (
  trip_id     uuid primary key references public.trips(id) on delete cascade,
  org_id      uuid not null references public.organizations(id) on delete cascade,
  route_id    uuid references public.routes(id) on delete set null,
  eligible    boolean not null,
  reasons     text[] not null default '{}',
  samples     integer not null default 0,
  details     jsonb not null default '{}'::jsonb,
  learned_at  timestamptz not null default now()
);
create index if not exists eta_trip_log_route_idx on public.eta_trip_log (route_id, eligible);
create index if not exists eta_trip_log_org_idx on public.eta_trip_log (org_id);

create table if not exists public.eta_samples (
  id            bigserial primary key,
  trip_id       uuid not null references public.trips(id) on delete cascade,
  org_id        uuid not null references public.organizations(id) on delete cascade,
  route_id      uuid not null references public.routes(id) on delete cascade,
  kind          text not null check (kind in ('travel', 'dwell')),
  from_stop_id  uuid not null,
  to_stop_id    uuid not null,
  started_at    timestamptz not null,
  day_type      text not null check (day_type in ('work', 'weekend')),
  tod           text not null,
  duration_s    real not null,
  distance_m    real,
  outlier       boolean not null default false,
  created_at    timestamptz not null default now(),
  unique (trip_id, kind, from_stop_id, to_stop_id)
);
create index if not exists eta_samples_route_idx on public.eta_samples (route_id, kind, from_stop_id, to_stop_id);
create index if not exists eta_samples_org_idx on public.eta_samples (org_id);

create table if not exists public.eta_models (
  route_id      uuid primary key references public.routes(id) on delete cascade,
  org_id        uuid not null references public.organizations(id) on delete cascade,
  model         jsonb not null default '{}'::jsonb,
  trips_learned integer not null default 0,
  samples       integer not null default 0,
  computed_at   timestamptz not null default now()
);
create index if not exists eta_models_org_idx on public.eta_models (org_id);

create table if not exists public.eta_live (
  trip_id      uuid primary key references public.trips(id) on delete cascade,
  org_id       uuid not null references public.organizations(id) on delete cascade,
  route_id     uuid,
  computed_at  timestamptz not null default now(),
  payload      jsonb not null default '{}'::jsonb,
  mapbox       jsonb not null default '{}'::jsonb,
  snap_at      timestamptz
);
create index if not exists eta_live_org_idx on public.eta_live (org_id);

create table if not exists public.eta_snapshots (
  id          bigserial primary key,
  trip_id     uuid not null references public.trips(id) on delete cascade,
  org_id      uuid not null references public.organizations(id) on delete cascade,
  route_id    uuid,
  stop_id     uuid not null,
  made_at     timestamptz not null,
  mapbox_s    real,
  history_s   real,
  live_s      real,
  blended_s   real not null
);
create index if not exists eta_snapshots_trip_idx on public.eta_snapshots (trip_id, stop_id, made_at);

create table if not exists public.eta_accuracy (
  id           bigserial primary key,
  trip_id      uuid not null references public.trips(id) on delete cascade,
  org_id       uuid not null references public.organizations(id) on delete cascade,
  route_id     uuid,
  stop_id      uuid not null,
  horizon_min  smallint not null,
  source       text not null check (source in ('mapbox', 'history', 'live', 'blended')),
  made_at      timestamptz not null,
  predicted_at timestamptz not null,
  actual_at    timestamptz not null,
  error_s      real not null,
  day_type     text,
  tod          text,
  counted      boolean not null default true,
  created_at   timestamptz not null default now(),
  unique (trip_id, stop_id, horizon_min, source)
);
create index if not exists eta_accuracy_route_idx on public.eta_accuracy (route_id, actual_at);
create index if not exists eta_accuracy_org_idx on public.eta_accuracy (org_id, actual_at);

create table if not exists public.eta_mapbox_usage (
  month   text primary key,
  calls   integer not null default 0,
  updated_at timestamptz not null default now()
);

alter table public.eta_trip_log enable row level security;
alter table public.eta_samples enable row level security;
alter table public.eta_models enable row level security;
alter table public.eta_live enable row level security;
alter table public.eta_snapshots enable row level security;
alter table public.eta_accuracy enable row level security;
alter table public.eta_mapbox_usage enable row level security;

-- Atomic monthly counter for the Mapbox free-tier guard.
create or replace function public.eta_mapbox_count(p_month text, p_add integer)
returns integer language sql security definer set search_path = public as $$
  insert into public.eta_mapbox_usage (month, calls, updated_at) values (p_month, p_add, now())
  on conflict (month) do update set calls = public.eta_mapbox_usage.calls + excluded.calls, updated_at = now()
  returning calls;
$$;
revoke all on function public.eta_mapbox_count(text, integer) from public, anon, authenticated;
grant execute on function public.eta_mapbox_count(text, integer) to service_role;
