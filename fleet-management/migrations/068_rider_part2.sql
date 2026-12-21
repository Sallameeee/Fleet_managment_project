-- 068 — Riders app, part 2.
--
-- * passengers.return_route_id / return_stop (SCHOOL): the bus and the stop
--   of the child's second trip of the day. A route's session comes from its
--   start time (before noon = morning, the same rule as attendance), so a
--   child rides route_id in that route's session and return_route_id in the
--   other one. Empty = one trip a day, exactly as before.
-- * rider_absences: "won't ride". A parent (for a child) or a student (for
--   themselves) says ahead of time that a trip will not be taken. The
--   supervisor's list, the driver's stops, the arrival times, the stop
--   alerts and the riders' notifications all take it into account.
-- * guardian_invites / guardian_links (SCHOOL): a parent shares a child with
--   a second parent or guardian: invite with a one-time code, accept, remove.
--
-- Safe and repeatable: only adds; never deletes or rewrites data.

alter table public.passengers add column if not exists return_route_id uuid references public.routes(id) on delete set null;
alter table public.passengers add column if not exists return_stop text;
create index if not exists passengers_return_route_idx on public.passengers (return_route_id) where return_route_id is not null;

create table if not exists public.rider_absences (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  student_id uuid not null references public.passengers(id) on delete cascade,
  trip_date date not null,
  session text not null check (session in ('morning', 'afternoon', 'all')),
  route_id uuid,
  stop_name text,
  reason text not null default 'other' check (reason in ('sick', 'family', 'travel', 'other')),
  note text,
  reported_by uuid,
  reporter_role text,
  reporter_name text,
  late boolean not null default false,
  status text not null default 'active' check (status in ('active', 'cancelled')),
  created_at timestamptz not null default now(),
  cancelled_at timestamptz,
  cancelled_by uuid
);
create unique index if not exists rider_absences_one_active_idx
  on public.rider_absences (student_id, trip_date, session) where status = 'active';
create index if not exists rider_absences_org_day_idx on public.rider_absences (org_id, trip_date);
alter table public.rider_absences enable row level security;

create table if not exists public.guardian_invites (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  invited_by uuid not null,
  student_ids uuid[] not null,
  name text,
  email text,
  relation text,
  permissions jsonb not null default '{}'::jsonb,
  code_hash text not null,
  status text not null default 'pending' check (status in ('pending', 'accepted', 'cancelled')),
  attempts int not null default 0,
  expires_at timestamptz not null,
  created_at timestamptz not null default now(),
  accepted_by uuid,
  accepted_at timestamptz
);
create unique index if not exists guardian_invites_code_idx on public.guardian_invites (code_hash);
create index if not exists guardian_invites_by_idx on public.guardian_invites (invited_by, created_at desc);
alter table public.guardian_invites enable row level security;

create table if not exists public.guardian_links (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  student_id uuid not null references public.passengers(id) on delete cascade,
  guardian_id uuid not null,
  invited_by uuid,
  invite_id uuid,
  relation text,
  permissions jsonb not null default '{}'::jsonb,
  status text not null default 'active' check (status in ('active', 'removed', 'left')),
  created_at timestamptz not null default now(),
  ended_at timestamptz,
  ended_by uuid
);
create unique index if not exists guardian_links_one_active_idx
  on public.guardian_links (student_id, guardian_id) where status = 'active';
create index if not exists guardian_links_guardian_idx on public.guardian_links (guardian_id) where status = 'active';
create index if not exists guardian_links_org_idx on public.guardian_links (org_id, status);
alter table public.guardian_links enable row level security;

-- PostgREST: see the new tables and columns at once.
notify pgrst, 'reload schema';
