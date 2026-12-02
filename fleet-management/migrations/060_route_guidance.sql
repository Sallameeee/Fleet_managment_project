-- 060: route guidance (driver navigation).
--
-- route_guidance — the turn-by-turn manoeuvres along each route's STORED line
-- (routes.geometry, which already follows the real roads through the admin's
-- stops and pass-through points). Built in the background by
-- route_guidance.py: Mapbox Map Matching run once on the line itself, so every
-- instruction describes exactly the planned path; where that fails, the turns
-- come from the line's own shape. Rebuilt when the line changes and every 60
-- days. The driver app reads it through GET /trips/route-guidance/{route_id}
-- and keeps a copy on the phone for the trip (works without signal).
--
-- Stop positions (where on the line, which side of the road) are NOT stored:
-- they are computed on request from route_stops, so moving a stop never needs
-- a rebuild.
--
-- Organisation-scoped like routes; shared by both modules. Safe to run twice.

create table if not exists public.route_guidance (
  route_id        uuid primary key references public.routes(id) on delete cascade,
  org_id          uuid not null references public.organizations(id) on delete cascade,
  status          text not null default 'pending',   -- ready | partial | shape | no_line | pending
  version         smallint not null default 1,       -- format version (a new one rebuilds every row)
  line_hash       text,                              -- md5 of the route line it was built for
  length_m        double precision,
  steps           jsonb not null default '[]'::jsonb,
  sources         jsonb not null default '{}'::jsonb,
  attempts        int  not null default 0,
  last_error      text,
  built_at        timestamptz,
  next_refresh_at timestamptz,
  updated_at      timestamptz not null default now()
);
create index if not exists route_guidance_org_idx on public.route_guidance (org_id);
create index if not exists route_guidance_due_idx on public.route_guidance (next_refresh_at);

alter table public.route_guidance enable row level security;
drop policy if exists route_guidance_read_org on public.route_guidance;
create policy route_guidance_read_org on public.route_guidance for select
  using (org_id = auth_org_id());
