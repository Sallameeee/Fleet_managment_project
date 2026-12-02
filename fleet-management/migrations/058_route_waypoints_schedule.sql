-- 058: pass-through points (waypoints), in-place route saves, history that
-- survives route edits, and the per-trip stop schedule (alerts Task 3).
--
-- 1. route_waypoints — a point that only makes the route line pass along a
--    road. It is NOT a stop: it has no dwell, no schedule, no arrival events,
--    and it lives in its OWN table, so every reader of route_stops (driver app
--    incl. already-installed APKs, parent / student apps, attendance, ETA,
--    stop progress, reports) keeps seeing real stops only. When a stop becomes
--    a waypoint its row moves here with the SAME id and its stop-only data
--    (dwell, scheduled time) is set aside in stop_* columns, so switching back
--    restores it exactly and its history (stop_visits.stop_id) relinks.
-- 2. route_save_points() — saves a route's stops + waypoints in ONE
--    transaction, updating stops IN PLACE (ids kept). The old save deleted and
--    re-inserted every stop with new ids on every edit; through
--    ON DELETE CASCADE that erased the stop_visits / stop_events of every past
--    trip of the route and reset the learned travel times (keyed by stop id).
-- 3. stop_visits / stop_events keep their stop id as plain history (no FK
--    cascade) + stop_visits.stop_name, so removing a stop never deletes history.
-- 4. trips.schedule — the planned time of every stop for THIS trip (the route
--    template shifted to the trip's own start), frozen when the trip starts.
-- 5. route_point_changes — who switched which point between stop and waypoint.
--
-- Shared by both modules (org-scoped through routes). Safe to run twice.

-- 1 ── waypoints ─────────────────────────────────────────────────────────────
create table if not exists public.route_waypoints (
  id                  uuid primary key default gen_random_uuid(),
  route_id            uuid not null references public.routes(id) on delete cascade,
  after_stop_order    int  not null,            -- the stop it follows (1 = after the first stop)
  seq                 int  not null default 1,  -- order inside that stretch
  lat                 double precision not null,
  lng                 double precision not null,
  name                text,                     -- place name (admin only)
  stop_dwell_minutes  int,                      -- set aside when a stop became a waypoint
  stop_arrival_time   time,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);
create index if not exists route_waypoints_route_idx on public.route_waypoints (route_id, after_stop_order, seq);

alter table public.route_waypoints enable row level security;
drop policy if exists waypoints_read_org on public.route_waypoints;
create policy waypoints_read_org on public.route_waypoints for select
  using (exists (select 1 from public.routes r where r.id = route_waypoints.route_id and r.org_id = auth_org_id()));
drop policy if exists waypoints_write_org on public.route_waypoints;
create policy waypoints_write_org on public.route_waypoints for all
  using (exists (select 1 from public.routes r where r.id = route_waypoints.route_id and r.org_id = auth_org_id()
                 and has_permission('edit'::text)));

-- 3 ── history survives route edits ──────────────────────────────────────────
alter table public.stop_visits drop constraint if exists stop_visits_stop_id_fkey;
alter table public.stop_events drop constraint if exists stop_events_stop_id_fkey;
alter table public.stop_visits add column if not exists stop_name text;
update public.stop_visits v set stop_name = s.name
  from public.route_stops s where s.id = v.stop_id and v.stop_name is null;

-- 4 ── per-trip schedule ─────────────────────────────────────────────────────
alter table public.trips add column if not exists schedule jsonb;

-- 5 ── change log ────────────────────────────────────────────────────────────
create table if not exists public.route_point_changes (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizations(id) on delete cascade,
  route_id    uuid not null references public.routes(id) on delete cascade,
  point_id    uuid not null,
  change      text not null check (change in ('stop_to_waypoint', 'waypoint_to_stop')),
  name        text,
  changed_by  uuid,
  changed_at  timestamptz not null default now(),
  detail      jsonb not null default '{}'::jsonb
);
create index if not exists route_point_changes_route_idx on public.route_point_changes (route_id, changed_at desc);
alter table public.route_point_changes enable row level security;
drop policy if exists route_point_changes_read_org on public.route_point_changes;
create policy route_point_changes_read_org on public.route_point_changes for select using (org_id = auth_org_id());

-- 2 ── atomic in-place save ──────────────────────────────────────────────────
-- p_stops:     [{id?, name, lat, lng, stop_order, dwell_minutes, arrival_time}]
-- p_waypoints: [{id?, after_stop_order, seq, lat, lng, name, stop_dwell_minutes, stop_arrival_time}]
-- An id is reused only when it already belongs to THIS route (as a stop or a
-- waypoint); anything else gets a new id. Returns the ids that were switched.
create or replace function public.route_save_points(p_route_id uuid, p_stops jsonb, p_waypoints jsonb)
returns jsonb
language plpgsql
security invoker
set search_path = public, extensions
as $$
declare
  known_stops uuid[];
  known_wps   uuid[];
  e           jsonb;
  sid         uuid;
  to_wp       uuid[] := '{}';
  to_stop     uuid[] := '{}';
  kept        uuid[] := '{}';
begin
  select coalesce(array_agg(id), '{}') into known_stops from route_stops where route_id = p_route_id;
  select coalesce(array_agg(id), '{}') into known_wps from route_waypoints where route_id = p_route_id;

  -- ids the stops will keep
  for e in select * from jsonb_array_elements(coalesce(p_stops, '[]'::jsonb)) loop
    sid := nullif(e->>'id', '')::uuid;
    if sid is not null and (sid = any(known_stops) or sid = any(known_wps)) then
      kept := kept || sid;
      if sid = any(known_wps) then to_stop := to_stop || sid; end if;
    end if;
  end loop;

  delete from route_waypoints where route_id = p_route_id;
  delete from route_stops where route_id = p_route_id and not (id = any(kept));
  update route_stops set stop_order = -1000 - stop_order where route_id = p_route_id;

  for e in select * from jsonb_array_elements(coalesce(p_stops, '[]'::jsonb)) loop
    sid := nullif(e->>'id', '')::uuid;
    if sid is null or not (sid = any(kept)) then sid := gen_random_uuid(); end if;
    insert into route_stops (id, route_id, name, stop_order, lat, lng, dwell_minutes, arrival_time)
    values (sid, p_route_id, e->>'name', (e->>'stop_order')::int, (e->>'lat')::float8, (e->>'lng')::float8,
            coalesce((e->>'dwell_minutes')::int, 0), nullif(e->>'arrival_time', '')::time)
    on conflict (id) do update set
      name = excluded.name, stop_order = excluded.stop_order, lat = excluded.lat, lng = excluded.lng,
      dwell_minutes = excluded.dwell_minutes, arrival_time = excluded.arrival_time;
  end loop;

  for e in select * from jsonb_array_elements(coalesce(p_waypoints, '[]'::jsonb)) loop
    sid := nullif(e->>'id', '')::uuid;
    if sid is null or not (sid = any(known_stops) or sid = any(known_wps)) or sid = any(kept) then
      sid := gen_random_uuid();
    elsif sid = any(known_stops) then
      to_wp := to_wp || sid;
    end if;
    insert into route_waypoints (id, route_id, after_stop_order, seq, lat, lng, name, stop_dwell_minutes, stop_arrival_time)
    values (sid, p_route_id, (e->>'after_stop_order')::int, coalesce((e->>'seq')::int, 1),
            (e->>'lat')::float8, (e->>'lng')::float8, e->>'name',
            nullif(e->>'stop_dwell_minutes', '')::int, nullif(e->>'stop_arrival_time', '')::time);
  end loop;

  return jsonb_build_object('stop_to_waypoint', to_jsonb(to_wp), 'waypoint_to_stop', to_jsonb(to_stop));
end;
$$;

revoke all on function public.route_save_points(uuid, jsonb, jsonb) from public;
revoke all on function public.route_save_points(uuid, jsonb, jsonb) from anon, authenticated;
grant execute on function public.route_save_points(uuid, jsonb, jsonb) to service_role;
