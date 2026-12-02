-- 059: road speed limits (alerts Task 4).
--
-- 1. routes.speed_limit_kmh — an admin's limit for one route (a cap: the
--    strictest of fleet maximum / route / bus / driver applies).
-- 2. route_speed_profiles — the road limit along each route line, built in the
--    background from OpenStreetMap + Mapbox + Egyptian law (speed_profile.py):
--    segments by chainage with the source and confidence of every limit,
--    coverage, the corridor roads around the line (for a bus off the line),
--    provider results. Rebuilt when the line changes and every 30 days. The ping
--    path only reads it (cached in memory).
-- 3. speed_zones — a stretch of road the admin picked on the map with its own
--    limit (a school zone, or a correction of wrong map data). route_id NULL =
--    it applies to every route of the organisation that runs along it.
--
-- Organisation-scoped like routes; shared by both modules. Safe to run twice.

-- 1 ── per-route limit ───────────────────────────────────────────────────────
alter table public.routes add column if not exists speed_limit_kmh smallint;
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'routes_speed_limit_kmh_chk') then
    alter table public.routes add constraint routes_speed_limit_kmh_chk
      check (speed_limit_kmh is null or speed_limit_kmh between 10 and 160);
  end if;
end $$;

-- 2 ── profiles ──────────────────────────────────────────────────────────────
create table if not exists public.route_speed_profiles (
  route_id        uuid primary key references public.routes(id) on delete cascade,
  org_id          uuid not null references public.organizations(id) on delete cascade,
  status          text not null default 'pending',   -- ready | partial | failed | no_line | pending
  line_hash       text,                              -- md5 of the route line it was built for
  segments        jsonb not null default '[]'::jsonb,
  corridor        jsonb not null default '[]'::jsonb,
  coverage        jsonb not null default '{}'::jsonb,
  sources         jsonb not null default '{}'::jsonb,
  attempts        int  not null default 0,
  last_error      text,
  built_at        timestamptz,
  next_refresh_at timestamptz,
  updated_at      timestamptz not null default now()
);
create index if not exists route_speed_profiles_org_idx on public.route_speed_profiles (org_id);
create index if not exists route_speed_profiles_due_idx on public.route_speed_profiles (next_refresh_at);

alter table public.route_speed_profiles enable row level security;
drop policy if exists speed_profiles_read_org on public.route_speed_profiles;
create policy speed_profiles_read_org on public.route_speed_profiles for select
  using (org_id = auth_org_id());

-- 3 ── admin stretches ───────────────────────────────────────────────────────
create table if not exists public.speed_zones (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizations(id) on delete cascade,
  route_id    uuid references public.routes(id) on delete cascade,  -- NULL = all routes
  name        text,
  limit_kmh   smallint not null,
  coords      jsonb not null,                -- [[lng, lat], ...] along the road
  from_m      double precision,              -- where it was drawn on route_id's line
  to_m        double precision,
  length_m    double precision,
  map_kmh     smallint,                      -- what the map data said there when it was set
  note        text,
  is_active   boolean not null default true,
  created_by  uuid,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'speed_zones_limit_chk') then
    alter table public.speed_zones add constraint speed_zones_limit_chk check (limit_kmh between 10 and 160);
  end if;
end $$;
create index if not exists speed_zones_org_idx on public.speed_zones (org_id);
create index if not exists speed_zones_route_idx on public.speed_zones (route_id);

alter table public.speed_zones enable row level security;
drop policy if exists speed_zones_read_org on public.speed_zones;
create policy speed_zones_read_org on public.speed_zones for select
  using (org_id = auth_org_id());
drop policy if exists speed_zones_write_org on public.speed_zones;
create policy speed_zones_write_org on public.speed_zones for all
  using (org_id = auth_org_id() and has_permission('edit'::text));
