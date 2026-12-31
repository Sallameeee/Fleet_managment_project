-- 073 — transport module: the dispatcher's own corrections to a plan (additive only)
--  tr_trips.outside       : a person gave this trip to a vehicle from outside the company
--  tr_drivers.home_approx : the overnight place is the middle of an area, not a point a person placed
--  tr_absences.from_min   : off from this minute of from_date on (null = the whole day)
--  tr_absences.dispatch_id: written by applying a plan; undoing the plan cancels it again
--  tr_dispatch.sites      : the work sites this plan hands out (null = all of them)
--  tr_dispatch_steps      : what a person changed in a proposal before applying it, one row per change,
--                           each with the proposal as it was before, so that every change can be undone

alter table public.tr_trips    add column if not exists outside boolean;
alter table public.tr_drivers  add column if not exists home_approx boolean;
alter table public.tr_absences add column if not exists from_min int;
alter table public.tr_absences add column if not exists dispatch_id uuid references public.tr_dispatch(id) on delete set null;
alter table public.tr_dispatch add column if not exists sites jsonb;
create index if not exists tr_absences_dispatch_idx on public.tr_absences (dispatch_id) where dispatch_id is not null;

create table if not exists public.tr_dispatch_steps (
  dispatch_id uuid not null references public.tr_dispatch(id) on delete cascade,
  n int not null,                                -- 1, 2, 3 …
  org_id uuid not null references public.organizations(id) on delete cascade,
  ask jsonb not null,                            -- [{kind, trip, driver, ...}]
  before jsonb,                                  -- {input, plan, summary} of the proposal before this change
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text,
  primary key (dispatch_id, n)
);
alter table public.tr_dispatch_steps enable row level security;

-- the same function as 071, with the new column -----------------------------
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
      vehicle_kind = n.vehicle_kind, points = n.points, duration_est = n.duration_est, outside = n.outside, rev = n.rev, updated_at = n.updated_at, updated_by = n.updated_by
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

-- the same function as 072; the absences a plan was made for are written and cancelled with it ----
-- p = {org, id, undo: bool, wrote, absences: [...], + the arguments of tr_plan_apply (date, batch, actor, actor_name, source, note, changes)}
create or replace function public.tr_dispatch_apply(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  v_undo boolean := coalesce((p->>'undo')::boolean, false);
  d public.tr_dispatch;
  got jsonb;
begin
  select * into d from tr_dispatch where id = (p->>'id')::uuid and org_id = (p->>'org')::uuid for update;
  if not found or d.status <> 'done' or d.plan_date <> (p->>'date')::date then
    return jsonb_build_object('ok', false, 'code', 'not_ready');
  end if;
  if v_undo and (d.applied_at is null or d.undone_at is not null) then
    return jsonb_build_object('ok', false, 'code', 'not_applied');
  end if;
  if not v_undo and d.applied_at is not null and d.undone_at is null then
    return jsonb_build_object('ok', false, 'code', 'applied');
  end if;
  got := tr_plan_apply(p);
  if not (got->>'ok')::boolean then
    return got;                                  -- nothing was written
  end if;
  if v_undo then
    update tr_changes set reverted_by = (got->>'batch')::uuid where org_id = d.org_id and batch_id = d.batch_id;
    update tr_dispatch set undone_at = now() where id = d.id;
    update tr_absences set cancelled_at = now() where org_id = d.org_id and dispatch_id = d.id and cancelled_at is null;
  else
    update tr_dispatch set applied_at = now(), undone_at = null, applied_by = nullif(p->>'actor', '')::uuid, applied_by_name = p->>'actor_name',
      batch_id = (got->>'batch')::uuid, wrote = p->'wrote' where id = d.id;
    insert into tr_absences (org_id, kind, subject_id, from_date, to_date, from_min, reason, created_by, dispatch_id)
    select d.org_id, x->>'kind', (x->>'subject_id')::uuid, (x->>'from_date')::date, (x->>'to_date')::date, (x->>'from_min')::int, x->>'reason',
           nullif(p->>'actor', '')::uuid, d.id from jsonb_array_elements(coalesce(p->'absences', '[]'::jsonb)) x;
  end if;
  return got;
end $$;

-- one correction of a proposal: p = {org, id, n, ask, input, plan, summary, actor, actor_name}, or {org, id, back: true}
-- `n` is the step the person's screen expects to be next: two at once cannot overwrite each other
create or replace function public.tr_dispatch_step(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  d public.tr_dispatch;
  v_last int;
  b jsonb;
begin
  select * into d from tr_dispatch where id = (p->>'id')::uuid and org_id = (p->>'org')::uuid for update;
  if not found or d.status <> 'done' or d.kind <> 'day' or (d.applied_at is not null and d.undone_at is null) then
    return jsonb_build_object('ok', false, 'code', 'not_ready');
  end if;
  select coalesce(max(n), 0) into v_last from tr_dispatch_steps where dispatch_id = d.id;
  if coalesce((p->>'back')::boolean, false) then
    select before into b from tr_dispatch_steps where dispatch_id = d.id and n = v_last;
    if b is null or b->'plan' is null then
      return jsonb_build_object('ok', false, 'code', 'nothing');
    end if;
    update tr_dispatch set input = b->'input', plan = b->'plan', summary = b->'summary' where id = d.id;
    delete from tr_dispatch_steps where dispatch_id = d.id and n = v_last;
    return jsonb_build_object('ok', true, 'n', v_last - 1);
  end if;
  if (p->>'n')::int <> v_last + 1 then
    return jsonb_build_object('ok', false, 'code', 'moved');
  end if;
  insert into tr_dispatch_steps (dispatch_id, n, org_id, ask, before, created_by, created_by_name)
  values (d.id, v_last + 1, d.org_id, p->'ask', jsonb_build_object('input', d.input, 'plan', d.plan, 'summary', d.summary), nullif(p->>'actor', '')::uuid, p->>'actor_name');
  update tr_dispatch set input = p->'input', plan = p->'plan', summary = p->'summary' where id = d.id;
  -- the whole proposal is kept for the last 40 steps; of an older one only what the day looked like at the start
  update tr_dispatch_steps set before = case when n = 1 then jsonb_build_object('input', before->'input') else null end
    where dispatch_id = d.id and n <= v_last + 1 - 40 and before ? 'plan';
  return jsonb_build_object('ok', true, 'n', v_last + 1);
end $$;

revoke all on function public.tr_dispatch_step(jsonb) from public, anon, authenticated;
grant execute on function public.tr_dispatch_step(jsonb) to service_role;
revoke all on function public.tr_plan_apply(jsonb) from public, anon, authenticated;
revoke all on function public.tr_dispatch_apply(jsonb) from public, anon, authenticated;
grant execute on function public.tr_plan_apply(jsonb) to service_role;
grant execute on function public.tr_dispatch_apply(jsonb) to service_role;

notify pgrst, 'reload schema';
