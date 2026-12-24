-- 069: the TRANSPORT module (employee-transport companies). Additive only.
-- University and School rows, tables and rules are untouched: the two module
-- CHECKs are widened by one value, every new table is prefixed tr_ and belongs
-- to one organisation (org_id), and nothing existing is renamed or rewritten.

-- 1. the module value ---------------------------------------------------------
alter table public.organizations drop constraint if exists organizations_module_check;
alter table public.organizations add constraint organizations_module_check
  check (module in ('university', 'school', 'transport'));
alter table public.trip_events drop constraint if exists trip_events_module_check;
alter table public.trip_events add constraint trip_events_module_check
  check (module in ('university', 'school', 'transport'));

-- Where a trip's position comes from: null / 'phone' = the driver's phone (all
-- existing trips), 'device' = the GPS device in the bus (transport_engine.py).
alter table public.trips add column if not exists tracking_source text;

-- 2. settings -----------------------------------------------------------------
create table if not exists public.tr_settings (
  org_id uuid primary key references public.organizations(id) on delete cascade,
  settings jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  updated_by uuid
);

-- 3. clients, shifts, lines, runs --------------------------------------------
create table if not exists public.tr_clients (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  name text not null,
  contact_name text,
  contact_phone text,
  allow_mixing boolean not null default false,   -- may its employees share a bus with another client's
  notes text,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  created_by uuid,
  archived_at timestamptz
);
create index if not exists tr_clients_org_idx on public.tr_clients (org_id);

create table if not exists public.tr_shifts (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  name text not null,
  start_min int,          -- shift starts (minutes after midnight)
  end_min int,
  active boolean not null default true,
  created_at timestamptz not null default now()
);
create index if not exists tr_shifts_org_idx on public.tr_shifts (org_id);

create table if not exists public.tr_lines (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  client_id uuid references public.tr_clients(id) on delete set null,
  code text not null,
  name text not null,
  days int[] not null default '{0,1,2,3,4}',     -- 0 = Sunday .. 6 = Saturday
  min_seats int,                                  -- the bus size the line needs
  expected int,                                   -- expected passengers (null = not known)
  price numeric,                                  -- price per trip (owner / manager only)
  shift_id uuid references public.tr_shifts(id) on delete set null,
  default_driver_id uuid references public.profiles(id) on delete set null,
  default_vehicle_id uuid references public.vehicles(id) on delete set null,
  notes text,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  created_by uuid,
  updated_at timestamptz not null default now(),
  archived_at timestamptz
);
create unique index if not exists tr_lines_code_idx on public.tr_lines (org_id, lower(code)) where archived_at is null;
create index if not exists tr_lines_org_idx on public.tr_lines (org_id);
create index if not exists tr_lines_client_idx on public.tr_lines (client_id);

create table if not exists public.tr_runs (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  line_id uuid not null references public.tr_lines(id) on delete cascade,
  direction text not null check (direction in ('in', 'out')),   -- in = to work, out = back home
  route_id uuid references public.routes(id) on delete set null,
  depart_min int not null check (depart_min between 0 and 1799),
  duration_min int not null default 60 check (duration_min between 5 and 480),
  default_driver_id uuid references public.profiles(id) on delete set null,   -- null = the line's
  default_vehicle_id uuid references public.vehicles(id) on delete set null,
  expected int,
  active boolean not null default true,
  created_at timestamptz not null default now()
);
create index if not exists tr_runs_line_idx on public.tr_runs (line_id);
create index if not exists tr_runs_org_idx on public.tr_runs (org_id);

-- a change that lasts until a date (driver / bus / time), respected when days are generated
create table if not exists public.tr_overrides (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  run_id uuid not null references public.tr_runs(id) on delete cascade,
  from_date date not null,
  to_date date not null,
  set_fields jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  created_by uuid,
  cancelled_at timestamptz
);
create index if not exists tr_overrides_org_idx on public.tr_overrides (org_id, to_date);

create table if not exists public.tr_holidays (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  day date not null,
  name text not null,
  client_id uuid references public.tr_clients(id) on delete cascade,   -- null = every client
  created_at timestamptz not null default now(),
  created_by uuid
);
create index if not exists tr_holidays_org_idx on public.tr_holidays (org_id, day);

-- 4. drivers and buses (beside profiles / vehicles, never instead of them) ----
create table if not exists public.tr_drivers (
  profile_id uuid primary key references public.profiles(id) on delete cascade,
  org_id uuid not null references public.organizations(id) on delete cascade,
  phone_norm text,
  employment text not null default 'employee' check (employment in ('employee', 'subcontractor')),
  contractor text,                  -- the subcontractor's name
  licence_type text,                -- first | second | third | private
  licence_expiry date,
  status text not null default 'active' check (status in ('active', 'suspended', 'removed')),
  status_note text,
  status_at timestamptz,
  usual_vehicle_id uuid references public.vehicles(id) on delete set null,
  home_lat double precision,
  home_lng double precision,
  home_name text,
  code_hash text,
  code_salt text,
  code_set_at timestamptz,
  code_version int not null default 0,
  last_login_at timestamptz,
  last_lat double precision,        -- last place the driver's phone or bus was seen
  last_lng double precision,
  last_seen_at timestamptz,
  notes text,
  created_at timestamptz not null default now()
);
create unique index if not exists tr_drivers_phone_idx on public.tr_drivers (org_id, phone_norm) where phone_norm is not null and status <> 'removed';
create index if not exists tr_drivers_phone_any_idx on public.tr_drivers (phone_norm);
create index if not exists tr_drivers_org_idx on public.tr_drivers (org_id);

create table if not exists public.tr_vehicles (
  vehicle_id uuid primary key references public.vehicles(id) on delete cascade,
  org_id uuid not null references public.organizations(id) on delete cascade,
  plate_norm text,
  model text,
  ownership text not null default 'owned' check (ownership in ('owned', 'subcontractor')),
  contractor text,
  status text not null default 'active' check (status in ('active', 'maintenance', 'out', 'removed')),
  status_note text,
  status_at timestamptz,
  licence_expiry date,
  notes text,
  created_at timestamptz not null default now()
);
create index if not exists tr_vehicles_org_idx on public.tr_vehicles (org_id);

-- leave (driver) and maintenance (bus) periods
create table if not exists public.tr_absences (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  kind text not null check (kind in ('driver', 'vehicle')),
  subject_id uuid not null,
  from_date date not null,
  to_date date,                     -- null = until further notice
  reason text,
  note text,
  created_at timestamptz not null default now(),
  created_by uuid,
  cancelled_at timestamptz
);
create index if not exists tr_absences_org_idx on public.tr_absences (org_id, kind, from_date);

-- 5. the daily plan -----------------------------------------------------------
create table if not exists public.tr_days (
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  revision bigint not null default 0,
  generated_at timestamptz,
  published_at timestamptz,
  published_by uuid,
  note text,
  sim boolean not null default false,
  primary key (org_id, plan_date)
);

create table if not exists public.tr_trips (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  line_id uuid references public.tr_lines(id) on delete set null,
  run_id uuid references public.tr_runs(id) on delete set null,
  client_id uuid references public.tr_clients(id) on delete set null,
  direction text not null default 'in' check (direction in ('in', 'out')),
  route_id uuid references public.routes(id) on delete set null,
  name text,
  depart_min int not null,
  duration_min int not null default 60,
  expected int,
  min_seats int,
  driver_id uuid references public.profiles(id) on delete set null,
  vehicle_id uuid references public.vehicles(id) on delete set null,
  status text not null default 'planned' check (status in ('planned', 'cancelled', 'merged')),
  cancel_reason text,
  source text not null default 'default',   -- default | manual | paste | auto | copy | template | extra | cover | merge
  locked boolean not null default false,
  note text,
  base jsonb,                                -- the usual plan when the day was prepared
  pub jsonb,                                 -- what the driver was last told (null = never published)
  published_at timestamptz,
  assignment_id uuid references public.assignments(id) on delete set null,
  trip_id uuid references public.trips(id) on delete set null,
  sent_at timestamptz,
  seen_at timestamptz,
  confirmed_at timestamptz,
  problem jsonb,                             -- {kind, note, at, resolved_at, resolved_by}
  cover jsonb,                               -- {kind, from_driver_id, from_vehicle_id, reason, by, at, delay_min, ...}
  merge_id uuid,
  outcome text,                              -- done | late | missed | cancelled (set when it is known)
  facts jsonb,                               -- small measured facts for ratings and reports
  started_at timestamptz,
  ended_at timestamptz,
  price numeric,
  rev bigint not null default 0,
  sim boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  updated_by uuid
);
create unique index if not exists tr_trips_run_day_idx on public.tr_trips (org_id, plan_date, run_id) where run_id is not null;
create index if not exists tr_trips_day_idx on public.tr_trips (org_id, plan_date, depart_min);
create index if not exists tr_trips_driver_idx on public.tr_trips (driver_id, plan_date);
create index if not exists tr_trips_vehicle_idx on public.tr_trips (vehicle_id, plan_date);
create index if not exists tr_trips_line_idx on public.tr_trips (line_id, plan_date);
create index if not exists tr_trips_trip_idx on public.tr_trips (trip_id) where trip_id is not null;
create index if not exists tr_trips_assignment_idx on public.tr_trips (assignment_id) where assignment_id is not null;

-- keep = what the NEXT plan should take from this row instead of its own values
-- (a change meant for one day only, a cover for an absence); null = the row itself.
-- ack = warnings the dispatcher looked at and accepted on purpose.
alter table public.tr_trips add column if not exists keep jsonb;
alter table public.tr_trips add column if not exists ack jsonb;
-- the published day this plan started from
alter table public.tr_days add column if not exists source_date date;
alter table public.tr_days add column if not exists meta jsonb;
-- when the line's usual driver / bus was last changed on its own page (newer than
-- the last published plan = the plan follows it)
alter table public.tr_lines add column if not exists defaults_at timestamptz;

-- the dispatcher's own knowledge: who is preferred, better avoided or not allowed where
create table if not exists public.tr_prefs (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  kind text not null check (kind in ('prefer', 'avoid', 'never', 'note')),
  driver_id uuid references public.profiles(id) on delete cascade,
  vehicle_id uuid references public.vehicles(id) on delete cascade,
  client_id uuid references public.tr_clients(id) on delete cascade,
  line_id uuid references public.tr_lines(id) on delete cascade,
  note text,
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text
);
create index if not exists tr_prefs_org_idx on public.tr_prefs (org_id);

create table if not exists public.tr_changes (
  id bigserial primary key,
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date,
  plan_id uuid,
  batch_id uuid not null,
  actor_id uuid,
  actor_name text,
  source text not null default 'manual',
  note text,
  before jsonb,
  after jsonb,
  at timestamptz not null default now(),
  reverted_by uuid                            -- the batch that undid this one
);
create index if not exists tr_changes_day_idx on public.tr_changes (org_id, plan_date, id desc);
create index if not exists tr_changes_batch_idx on public.tr_changes (batch_id);
create index if not exists tr_changes_plan_idx on public.tr_changes (plan_id, id);

create table if not exists public.tr_templates (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  name text not null,
  note text,
  rows jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  created_by uuid,
  updated_at timestamptz not null default now()
);
create index if not exists tr_templates_org_idx on public.tr_templates (org_id);

-- a line's stops added to nearby buses (the "nearby line" cover)
create table if not exists public.tr_merges (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  plan_id uuid not null references public.tr_trips(id) on delete cascade,   -- the uncovered trip
  helpers jsonb not null,        -- [{plan_id, route_before, route_after, stops:[…], extra_min, extra_km, …}]
  status text not null default 'active' check (status in ('active', 'undone')),
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text,
  undone_at timestamptz,
  undone_by uuid
);
create index if not exists tr_merges_plan_idx on public.tr_merges (plan_id);
create index if not exists tr_merges_day_idx on public.tr_merges (org_id, plan_date);

-- 6. messages to drivers ------------------------------------------------------
create table if not exists public.tr_notices (       -- what the driver app shows, one per change
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  driver_id uuid not null references public.profiles(id) on delete cascade,
  plan_id uuid,
  plan_date date,
  kind text not null,                                -- assigned | changed | cancelled | added_stops | removed_stops
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  seen_at timestamptz
);
create index if not exists tr_notices_driver_idx on public.tr_notices (driver_id, created_at desc);

create table if not exists public.tr_messages (      -- WhatsApp / push log: never "sent" unless it was
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  driver_id uuid references public.profiles(id) on delete set null,
  plan_date date,
  plan_ids uuid[] not null default '{}',
  channel text not null,                             -- whatsapp | whatsapp_link | push
  kind text not null,                                -- publish | change | reminder | cancel | cover
  body text not null default '',
  status text not null,                              -- inactive | queued | sent | delivered | read | failed | opened
  reason text,
  provider_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  created_by uuid
);
create index if not exists tr_messages_day_idx on public.tr_messages (org_id, plan_date, created_at desc);
create index if not exists tr_messages_provider_idx on public.tr_messages (provider_id) where provider_id is not null;

-- 7. GPS devices --------------------------------------------------------------
create table if not exists public.tr_feeds (         -- a source of device positions (one key each)
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  provider text not null default 'generic',
  name text not null,
  key_hash text not null,
  key_prefix text not null,
  simulated boolean not null default false,
  active boolean not null default true,
  last_used_at timestamptz,
  created_at timestamptz not null default now(),
  created_by uuid,
  revoked_at timestamptz
);
create unique index if not exists tr_feeds_key_idx on public.tr_feeds (key_hash);
create index if not exists tr_feeds_org_idx on public.tr_feeds (org_id);

create table if not exists public.tr_devices (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  feed_id uuid references public.tr_feeds(id) on delete cascade,
  device_ref text not null,                          -- the id the provider sends (IMEI, unit number …)
  vehicle_id uuid references public.vehicles(id) on delete set null,
  label text,
  first_seen_at timestamptz not null default now(),
  last_seen_at timestamptz
);
create unique index if not exists tr_devices_ref_idx on public.tr_devices (org_id, feed_id, device_ref);
create index if not exists tr_devices_vehicle_idx on public.tr_devices (vehicle_id);

create table if not exists public.tr_positions (     -- the latest place of every bus (one row per bus)
  vehicle_id uuid primary key references public.vehicles(id) on delete cascade,
  org_id uuid not null references public.organizations(id) on delete cascade,
  lat double precision not null,
  lng double precision not null,
  speed real,                                        -- m/s
  heading real,
  source text not null default 'device',             -- device | phone
  recorded_at timestamptz not null,
  still_since timestamptz,
  trip_id uuid,
  updated_at timestamptz not null default now()
);
create index if not exists tr_positions_org_idx on public.tr_positions (org_id);

create table if not exists public.tr_tracks (        -- a device trip's driven track, packed (transport_track.py)
  trip_id uuid primary key references public.trips(id) on delete cascade,
  org_id uuid not null,
  n int not null default 0,
  t0 timestamptz not null,
  data text not null,
  updated_at timestamptz not null default now()
);

-- 8. sign-in protection, ratings, simulator ------------------------------------
create table if not exists public.tr_login_guard (
  key text primary key,                              -- hashed phone / hashed address
  fails int not null default 0,
  window_at timestamptz not null default now(),
  locked_until timestamptz,
  updated_at timestamptz not null default now()
);

create table if not exists public.tr_ratings (
  org_id uuid not null references public.organizations(id) on delete cascade,
  driver_id uuid not null references public.profiles(id) on delete cascade,
  period_start date not null,                        -- the week (Saturday)
  status text not null,                              -- rated | not_enough
  score numeric,
  stars numeric,
  rank int,
  rank_of int,
  trend numeric,
  detail jsonb not null default '{}'::jsonb,
  computed_at timestamptz not null default now(),
  primary key (org_id, driver_id, period_start)
);

create table if not exists public.tr_sim (           -- the demo operating day (demo orgs only)
  org_id uuid primary key references public.organizations(id) on delete cascade,
  status text not null default 'idle',               -- idle | starting | running | done
  started_at timestamptz,
  plan_date date,
  shift_min int not null default 0,
  seed int not null default 1,
  config jsonb not null default '{}'::jsonb,
  state jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

do $$
declare t text;
begin
  foreach t in array array['tr_settings','tr_clients','tr_shifts','tr_lines','tr_runs','tr_overrides','tr_holidays','tr_drivers',
    'tr_vehicles','tr_absences','tr_days','tr_trips','tr_changes','tr_templates','tr_merges','tr_notices','tr_messages','tr_feeds',
    'tr_prefs','tr_devices','tr_positions','tr_tracks','tr_login_guard','tr_ratings','tr_sim'] loop
    execute format('alter table public.%I enable row level security', t);
  end loop;
end $$;

-- 9. one atomic way to change a day's plan --------------------------------------
-- p = {org, date, batch, actor, actor_name, source, note, log, changes: [{id, set, was} | {new} | {id, del}]}
-- `was` = the values the person saw for the fields they change: if another
-- dispatcher changed one of them meanwhile, NOTHING is applied and the current
-- rows come back in `conflicts`. Every applied batch bumps the day's revision
-- once; rows carry the revision of their last change, so an open plan asks only
-- for rows newer than the revision it has.
create or replace function public.tr_plan_apply(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid;
  v_date date := (p->>'date')::date;
  v_batch uuid := coalesce(nullif(p->>'batch', '')::uuid, gen_random_uuid());
  v_actor uuid := nullif(p->>'actor', '')::uuid;
  v_log boolean := coalesce((p->>'log')::boolean, true);
  v_rev bigint;
  c jsonb; s jsonb; b jsonb; k text;
  r public.tr_trips; n public.tr_trips;
  conflicts jsonb := '[]'::jsonb;
  outs jsonb := '[]'::jsonb;
  gone jsonb := '[]'::jsonb;
begin
  insert into tr_days (org_id, plan_date) values (v_org, v_date) on conflict do nothing;
  select revision into v_rev from tr_days where org_id = v_org and plan_date = v_date for update;
  for c in select * from jsonb_array_elements(p->'changes') loop
    if c ? 'was' then
      select * into r from tr_trips where id = (c->>'id')::uuid and org_id = v_org and plan_date = v_date;
      if not found then
        conflicts := conflicts || jsonb_build_object('id', c->>'id', 'missing', true);
        continue;
      end if;
      b := to_jsonb(r);
      for k in select jsonb_object_keys(c->'was') loop
        if (b->k) is distinct from (c->'was'->k) then
          conflicts := conflicts || jsonb_build_object('id', c->>'id', 'field', k, 'row', b);
          exit;
        end if;
      end loop;
    end if;
  end loop;
  if jsonb_array_length(conflicts) > 0 then
    return jsonb_build_object('ok', false, 'revision', v_rev, 'conflicts', conflicts);
  end if;
  v_rev := v_rev + 1;
  for c in select * from jsonb_array_elements(p->'changes') loop
    if c ? 'new' then
      n := jsonb_populate_record(null::tr_trips, jsonb_build_object('id', gen_random_uuid(), 'direction', 'in', 'duration_min', 60,
             'status', 'planned', 'source', 'extra', 'locked', false, 'sim', false, 'created_at', now(), 'updated_at', now())
             || (c->'new') || jsonb_build_object('org_id', v_org, 'plan_date', v_date, 'rev', v_rev, 'updated_by', v_actor));
      begin
        insert into tr_trips select n.*;
      exception when unique_violation then
        continue;                                        -- the run is already in this day's plan
      end;
      outs := outs || to_jsonb(n);
      if v_log then
        insert into tr_changes (org_id, plan_date, plan_id, batch_id, actor_id, actor_name, source, note, before, after)
        values (v_org, v_date, n.id, v_batch, v_actor, p->>'actor_name', coalesce(p->>'source', 'manual'), p->>'note', null, c->'new');
      end if;
      continue;
    end if;
    select * into r from tr_trips where id = (c->>'id')::uuid and org_id = v_org and plan_date = v_date for update;
    if not found then continue; end if;
    if coalesce((c->>'del')::boolean, false) then
      delete from tr_trips where id = r.id;
      gone := gone || to_jsonb(r.id);
      if v_log then
        insert into tr_changes (org_id, plan_date, plan_id, batch_id, actor_id, actor_name, source, note, before, after)
        values (v_org, v_date, r.id, v_batch, v_actor, p->>'actor_name', coalesce(p->>'source', 'manual'), p->>'note', to_jsonb(r), null);
      end if;
      continue;
    end if;
    s := (c->'set') - array['id', 'org_id', 'plan_date', 'rev', 'created_at'];
    b := to_jsonb(r);
    n := jsonb_populate_record(r, s || jsonb_build_object('rev', v_rev, 'updated_at', now(), 'updated_by', coalesce(v_actor, r.updated_by)));
    update tr_trips t set
      line_id = n.line_id, run_id = n.run_id, client_id = n.client_id, direction = n.direction, route_id = n.route_id, name = n.name,
      depart_min = n.depart_min, duration_min = n.duration_min, expected = n.expected, min_seats = n.min_seats,
      driver_id = n.driver_id, vehicle_id = n.vehicle_id, status = n.status, cancel_reason = n.cancel_reason, source = n.source,
      locked = n.locked, note = n.note, base = n.base, pub = n.pub, published_at = n.published_at, assignment_id = n.assignment_id,
      trip_id = n.trip_id, sent_at = n.sent_at, seen_at = n.seen_at, confirmed_at = n.confirmed_at, problem = n.problem,
      cover = n.cover, merge_id = n.merge_id, outcome = n.outcome, facts = n.facts, started_at = n.started_at, ended_at = n.ended_at,
      price = n.price, sim = n.sim, keep = n.keep, ack = n.ack, rev = n.rev, updated_at = n.updated_at, updated_by = n.updated_by
      where t.id = r.id;
    outs := outs || to_jsonb(n);
    if v_log then
      select jsonb_object_agg(x.key, b->x.key) into b from jsonb_each(s) x;
      insert into tr_changes (org_id, plan_date, plan_id, batch_id, actor_id, actor_name, source, note, before, after)
      values (v_org, v_date, r.id, v_batch, v_actor, p->>'actor_name', coalesce(p->>'source', 'manual'), p->>'note', b, s);
    end if;
  end loop;
  update tr_days set revision = v_rev where org_id = v_org and plan_date = v_date;
  return jsonb_build_object('ok', true, 'revision', v_rev, 'batch', v_batch, 'rows', outs, 'removed', gone);
end $$;

-- 10. one write per engine tick --------------------------------------------------
-- p = {positions: [...], trips: [{id, progress_state, last_fix_at, ...}], visits: [...], tracks: [...], drivers: [...]}
create or replace function public.tr_engine_flush(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
begin
  if jsonb_array_length(coalesce(p->'positions', '[]'::jsonb)) > 0 then
    insert into tr_positions (vehicle_id, org_id, lat, lng, speed, heading, source, recorded_at, still_since, trip_id, updated_at)
    select x.vehicle_id, x.org_id, x.lat, x.lng, x.speed, x.heading, coalesce(x.source, 'device'), x.recorded_at, x.still_since, x.trip_id, now()
    from jsonb_to_recordset(p->'positions') as x(vehicle_id uuid, org_id uuid, lat float8, lng float8, speed real, heading real,
      source text, recorded_at timestamptz, still_since timestamptz, trip_id uuid)
    on conflict (vehicle_id) do update set lat = excluded.lat, lng = excluded.lng, speed = excluded.speed, heading = excluded.heading,
      source = excluded.source, recorded_at = excluded.recorded_at, still_since = excluded.still_since, trip_id = excluded.trip_id, updated_at = now()
      where tr_positions.recorded_at <= excluded.recorded_at;
  end if;
  if jsonb_array_length(coalesce(p->'trips', '[]'::jsonb)) > 0 then
    update trips t set progress_state = coalesce(x.progress_state, t.progress_state),
      progress_version = t.progress_version + (case when x.progress_state is null then 0 else 1 end),
      last_fix_at = coalesce(x.last_fix_at, t.last_fix_at), last_signal_at = coalesce(x.last_fix_at, t.last_signal_at),
      live_state = coalesce(x.live_state, t.live_state)
    from jsonb_to_recordset(p->'trips') as x(id uuid, progress_state jsonb, last_fix_at timestamptz, live_state text)
    where t.id = x.id and t.status = 'active';
  end if;
  if jsonb_array_length(coalesce(p->'tracks', '[]'::jsonb)) > 0 then
    insert into tr_tracks (trip_id, org_id, n, t0, data, updated_at)
    select x.trip_id, x.org_id, x.n, x.t0, x.data, now()
    from jsonb_to_recordset(p->'tracks') as x(trip_id uuid, org_id uuid, n int, t0 timestamptz, data text)
    on conflict (trip_id) do update set n = excluded.n, t0 = excluded.t0, data = excluded.data, updated_at = now();
  end if;
  if jsonb_array_length(coalesce(p->'drivers', '[]'::jsonb)) > 0 then
    update tr_drivers d set last_lat = x.lat, last_lng = x.lng, last_seen_at = x.at
    from jsonb_to_recordset(p->'drivers') as x(profile_id uuid, lat float8, lng float8, at timestamptz)
    where d.profile_id = x.profile_id;
  end if;
  return jsonb_build_object('ok', true);
end $$;

-- 11. what a new day starts from: the latest PUBLISHED day whose trips look most
-- like this one's, and for runs that day did not have, their own latest published row.
create or replace function public.tr_source(p jsonb) returns jsonb
language plpgsql stable security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid;
  v_date date := (p->>'date')::date;
  v_runs uuid[] := array(select jsonb_array_elements_text(p->'runs')::uuid);
  v_day date := nullif(p->>'day', '')::date;      -- a day the dispatcher chose, else found here
  v_rows jsonb;
begin
  if v_day is null then
    with d as (
      select t.plan_date, count(*) filter (where t.run_id = any(v_runs)) as hit, count(*) as total
      from tr_trips t join tr_days y on y.org_id = t.org_id and y.plan_date = t.plan_date
      where t.org_id = v_org and t.plan_date < v_date and t.plan_date >= v_date - 42 and y.published_at is not null
        and t.run_id is not null and t.status <> 'cancelled' and t.pub is not null
      group by 1
    ), s as (select plan_date, hit, 2.0 * hit / nullif(total + cardinality(v_runs), 0) as score from d)
    select plan_date into v_day from s where hit > 0 and score >= (select max(score) from s) - 0.1 order by plan_date desc limit 1;
  end if;
  select jsonb_agg(to_jsonb(x)) into v_rows from (
    select distinct on (t.run_id) t.run_id, t.plan_date, t.driver_id, t.vehicle_id, t.depart_min, t.keep, t.base, t.status, y.published_at
    from tr_trips t join tr_days y on y.org_id = t.org_id and y.plan_date = t.plan_date
    where t.org_id = v_org and t.run_id = any(v_runs) and t.pub is not null and t.plan_date < v_date and t.plan_date >= v_date - 120
      and y.published_at is not null
    order by t.run_id, (t.plan_date = v_day) desc, t.plan_date desc) x;
  return jsonb_build_object('day', v_day, 'rows', coalesce(v_rows, '[]'::jsonb));
end $$;

-- 12. what the dispatcher's own history says: who knows which line, how busy each driver was
create or replace function public.tr_insights(p jsonb) returns jsonb
language sql stable security definer set search_path = public as $$
  with t as (
    select line_id, driver_id, plan_date from tr_trips
    where org_id = (p->>'org')::uuid and plan_date < (p->>'date')::date and plan_date >= (p->>'date')::date - 45
      and driver_id is not null and line_id is not null and pub is not null and status = 'planned'
  ), f as (select line_id, driver_id, count(*) as n from t group by 1, 2),
  g as (select line_id, jsonb_object_agg(driver_id, n) as m from f group by 1),
  w as (select driver_id, count(*) as n from t where plan_date >= (p->>'date')::date - 7 group by 1)
  select jsonb_build_object('fam', coalesce((select jsonb_object_agg(line_id, m) from g), '{}'::jsonb),
                            'load', coalesce((select jsonb_object_agg(driver_id, n) from w), '{}'::jsonb));
$$;

revoke all on function public.tr_source(jsonb) from public, anon, authenticated;
revoke all on function public.tr_insights(jsonb) from public, anon, authenticated;
grant execute on function public.tr_source(jsonb) to service_role;
grant execute on function public.tr_insights(jsonb) to service_role;
revoke all on function public.tr_plan_apply(jsonb) from public, anon, authenticated;
revoke all on function public.tr_engine_flush(jsonb) from public, anon, authenticated;
grant execute on function public.tr_plan_apply(jsonb) to service_role;
grant execute on function public.tr_engine_flush(jsonb) to service_role;

notify pgrst, 'reload schema';
