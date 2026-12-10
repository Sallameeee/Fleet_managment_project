-- 067: demo organisations + trip simulator (demo_sim.py, demo_phone.py, demo_runner.py).
--
-- A demo organisation is an ordinary organisation with is_demo = true. Everything
-- in it is produced by the ordinary endpoints and engines; the flag only
--   * lets the simulator run there (it refuses every other organisation), and
--   * keeps the organisation out of platform totals (finance, ETA accuracy ...).
-- Idempotent; nothing existing is changed or deleted.

alter table public.organizations add column if not exists is_demo boolean not null default false;

-- One simulated trip. The virtual phone is driven from `plan`; nothing here is
-- ever copied into trips / events / visits: the real engine makes those.
create table if not exists public.demo_runs (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  scenario text not null,
  source text not null default 'manual',          -- manual | fleet | schedule
  status text not null default 'queued',          -- queued | running | done | stopped | failed
  route_id uuid,
  driver_id uuid,
  vehicle_id uuid,
  assignment_id uuid,
  trip_id uuid,
  due_at timestamptz not null default now(),      -- when the virtual phone wakes up
  scheduled_start timestamptz,                    -- the trip's timetable start
  params jsonb not null default '{}'::jsonb,
  plan jsonb,                                     -- the drive (dropped after the run)
  progress jsonb not null default '{}'::jsonb,
  stop_requested boolean not null default false,
  started_at timestamptz,
  ended_at timestamptz,
  created_by text,
  leased_by text,
  lease_until timestamptz,
  error text,
  created_at timestamptz not null default now()
);
create index if not exists idx_demo_runs_open on public.demo_runs (due_at) where status in ('queued','running');
create index if not exists idx_demo_runs_org on public.demo_runs (org_id, created_at desc);

-- Per demo organisation: the daily schedule switch, retention and the facts the
-- simulator needs about each route (the detour road, the fast stretch ...).
create table if not exists public.demo_settings (
  org_id uuid primary key references public.organizations(id) on delete cascade,
  schedule_enabled boolean not null default true,
  schedule jsonb not null default '{}'::jsonb,
  routes jsonb not null default '{}'::jsonb,
  retention jsonb not null default '{}'::jsonb,
  planned_day date,                               -- last day the schedule was planned for
  updated_at timestamptz not null default now(),
  updated_by text
);

-- Secret behind the virtual drivers' passwords (never stored in plain text).
create table if not exists public.demo_keys (
  id int primary key default 1 check (id = 1),
  secret text not null default (replace(gen_random_uuid()::text,'-','') || replace(gen_random_uuid()::text,'-','')),
  created_at timestamptz not null default now()
);
insert into public.demo_keys (id) values (1) on conflict (id) do nothing;

alter table public.demo_runs enable row level security;
alter table public.demo_settings enable row level security;
alter table public.demo_keys enable row level security;

notify pgrst, 'reload schema';
