-- 071 — transport module: a work site's daily sheet becomes trips (additive only)
--  tr_sites / tr_zones : where people work, and the areas they are collected from
--  tr_imports          : one row per uploaded sheet (version, counts, questions and their answers)
--  tr_trips            : a trip may belong to a site and its zones instead of a line
--  tr_drivers          : the hours a driver works, in minutes from midnight (an end past midnight is above 1440)
--  tr_sheet_apply      : one upload = one transaction, even when it touches two plan days
-- Nobody from a sheet is stored anywhere: only how many people stand at each point.

create table if not exists public.tr_sites (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  name text not null,
  words jsonb not null default '[]'::jsonb,      -- words in a file name that mean this site
  lat double precision,
  lng double precision,
  address text,
  archived_at timestamptz,
  created_at timestamptz not null default now(),
  created_by uuid
);
create index if not exists tr_sites_org_idx on public.tr_sites (org_id);

create table if not exists public.tr_zones (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  site_id uuid not null references public.tr_sites(id) on delete cascade,
  name text not null,
  aliases jsonb not null default '[]'::jsonb,    -- every other spelling met in a sheet
  lat double precision,
  lng double precision,
  approx boolean not null default true,          -- the centre is a guess until a person puts it on the map
  always_with jsonb not null default '[]'::jsonb,-- zone ids that always share a vehicle with this one (kept on both sides)
  fits_with jsonb not null default '[]'::jsonb,  -- zone ids that share only when everybody fits in one vehicle (kept on both sides)
  archived_at timestamptz,
  created_at timestamptz not null default now(),
  created_by uuid
);
create index if not exists tr_zones_site_idx on public.tr_zones (org_id, site_id);

create table if not exists public.tr_imports (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  site_id uuid not null references public.tr_sites(id) on delete cascade,
  sheet_date date not null,                      -- the day the sheet is for; its last departures belong to the next plan day
  version int not null default 1,
  file_name text,
  file_hash text not null,
  counts jsonb not null default '{}'::jsonb,
  data jsonb not null default '{}'::jsonb,       -- the sheet as numbers of people per hour, zone and point (no names, phones or ids)
  open jsonb not null default '[]'::jsonb,       -- questions still waiting: [{id, kind, rows, ...}]
  answers jsonb not null default '[]'::jsonb,    -- [{id, kind, rows, value, by, by_name, at}]
  batch_id uuid not null,                        -- the change-log batch of everything this upload did
  days jsonb not null default '[]'::jsonb,       -- the plan days it touched
  status text not null default 'active' check (status in ('active', 'undone')),
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text,
  updated_at timestamptz not null default now(),
  undone_at timestamptz,
  undone_by uuid
);
create unique index if not exists tr_imports_version_idx on public.tr_imports (org_id, site_id, sheet_date, version);
create index if not exists tr_imports_day_idx on public.tr_imports (org_id, sheet_date);
create index if not exists tr_imports_batch_idx on public.tr_imports (batch_id);

alter table public.tr_trips add column if not exists site_id uuid references public.tr_sites(id) on delete set null;
alter table public.tr_trips add column if not exists zone_ids jsonb;          -- [zone id, ...]
alter table public.tr_trips add column if not exists import_id uuid references public.tr_imports(id) on delete set null;
alter table public.tr_trips add column if not exists sheet_key text;          -- the same trip keeps its key in every version of a sheet
alter table public.tr_trips add column if not exists sheet jsonb;             -- {date, of: [what the sheet said for the trip(s) in this row], hand}
alter table public.tr_trips add column if not exists shift_min int;           -- arrival: when the shift starts; departure: when it ends (same clock as depart_min)
alter table public.tr_trips add column if not exists vehicle_kind text;       -- bus | car
alter table public.tr_trips add column if not exists points jsonb;            -- [{name, n}]
alter table public.tr_trips add column if not exists duration_est boolean;    -- the duration is an estimate
create index if not exists tr_trips_import_idx on public.tr_trips (import_id) where import_id is not null;
create index if not exists tr_trips_site_idx on public.tr_trips (org_id, site_id, plan_date) where site_id is not null;
create index if not exists tr_changes_batch_idx on public.tr_changes (org_id, batch_id);

alter table public.tr_drivers add column if not exists work_start_min int;    -- earliest start
alter table public.tr_drivers add column if not exists work_start_max int;    -- latest start ("8 or 9")
alter table public.tr_drivers add column if not exists work_end_min int;      -- earliest end
alter table public.tr_drivers add column if not exists work_end_max int;      -- latest end (above 1440 = after midnight)
alter table public.tr_drivers add column if not exists work_text text;        -- the company's own words for the hours
alter table public.tr_drivers add column if not exists name_aliases jsonb;    -- other spellings of the name
alter table public.tr_drivers add column if not exists private_car boolean;   -- drives a private car, not a bus

do $$
declare t text;
begin
  foreach t in array array['tr_sites','tr_zones','tr_imports'] loop
    execute format('alter table public.%I enable row level security', t);
  end loop;
end $$;

-- the same function as 069, with the new columns ----------------------------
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
      price = n.price, sim = n.sim, keep = n.keep, ack = n.ack,
      site_id = n.site_id, zone_ids = n.zone_ids, import_id = n.import_id, sheet_key = n.sheet_key, sheet = n.sheet, shift_min = n.shift_min,
      vehicle_kind = n.vehicle_kind, points = n.points, duration_est = n.duration_est, rev = n.rev, updated_at = n.updated_at, updated_by = n.updated_by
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

-- one upload, one transaction -------------------------------------------------
-- p = {org, site, date, base, parts: [tr_plan_apply arguments, one per plan day], import: {a tr_imports row} | null,
--      patch: {id, ...fields of that row} | null}
-- `base` = the version the person was looking at (0 = none): when somebody saved another
-- one meanwhile nothing is applied and {ok: false, stale: true} comes back.
create or replace function public.tr_sheet_apply(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid;
  v_site uuid := (p->>'site')::uuid;
  v_date date := (p->>'date')::date;
  v_now int;
  x jsonb; got jsonb; bad jsonb;
  outs jsonb := '[]'::jsonb;
  m public.tr_imports;
begin
  perform pg_advisory_xact_lock(hashtextextended(v_org::text || v_site::text || v_date::text, 71));
  select coalesce(max(version), 0) into v_now from tr_imports where org_id = v_org and site_id = v_site and sheet_date = v_date and status = 'active';
  if v_now <> coalesce((p->>'base')::int, 0) then
    return jsonb_build_object('ok', false, 'stale', true, 'version', v_now);
  end if;
  begin
    if jsonb_typeof(p->'import') = 'object' then
      m := jsonb_populate_record(null::tr_imports, jsonb_build_object('id', gen_random_uuid(), 'status', 'active', 'counts', '{}'::jsonb, 'data', '{}'::jsonb,
             'open', '[]'::jsonb, 'answers', '[]'::jsonb, 'days', '[]'::jsonb, 'created_at', now(), 'updated_at', now())
             || (p->'import') || jsonb_build_object('org_id', v_org, 'site_id', v_site, 'sheet_date', v_date,
             'version', (select coalesce(max(version), 0) + 1 from tr_imports where org_id = v_org and site_id = v_site and sheet_date = v_date)));
      insert into tr_imports select m.*;
    end if;
    for x in select * from jsonb_array_elements(coalesce(p->'parts', '[]'::jsonb)) loop
      got := tr_plan_apply(x || jsonb_build_object('org', v_org));
      if not (got->>'ok')::boolean then
        bad := got;
        raise exception 'tr_sheet_conflict';
      end if;
      outs := outs || jsonb_build_object('date', x->>'date', 'revision', got->'revision', 'n', jsonb_array_length(got->'rows'), 'removed', got->'removed');
    end loop;
    if jsonb_typeof(p->'patch') = 'object' then
      select * into m from tr_imports where id = (p->'patch'->>'id')::uuid and org_id = v_org for update;
      if not found then raise exception 'tr_sheet_conflict'; end if;
      m := jsonb_populate_record(m, (p->'patch') - array['id', 'org_id', 'site_id', 'sheet_date', 'version'] || jsonb_build_object('updated_at', now()));
      update tr_imports t set counts = m.counts, data = m.data, open = m.open, answers = m.answers, days = m.days, status = m.status,
        undone_at = m.undone_at, undone_by = m.undone_by, updated_at = m.updated_at where t.id = m.id;
    end if;
  exception when raise_exception then
    return jsonb_build_object('ok', false, 'conflicts', coalesce(bad->'conflicts', '[]'::jsonb));
  end;
  return jsonb_build_object('ok', true, 'id', m.id, 'version', m.version, 'days', outs);
end $$;

revoke all on function public.tr_plan_apply(jsonb) from public, anon, authenticated;
revoke all on function public.tr_sheet_apply(jsonb) from public, anon, authenticated;
grant execute on function public.tr_plan_apply(jsonb) to service_role;
grant execute on function public.tr_sheet_apply(jsonb) to service_role;

notify pgrst, 'reload schema';
