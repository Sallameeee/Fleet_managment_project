-- 062: the Trips section — trip numbers, the trip list, notes and review.
--
-- 1. A short, permanent, human trip number per organisation (TR-1001, TR-1002…)
--    `trips.trip_no`, unique per org. New trips get the next number from
--    `trip_counters` in a BEFORE INSERT trigger (one row lock per org, so two
--    trips starting at the same moment never share a number). Existing trips
--    are numbered once, per org, in the order they started (oldest = 1001).
--    The number never changes and is never reused.
-- 2. `trips.summary` — the trip's measured numbers (distance, top speed,
--    moving time, tracking gaps…) computed once from its GPS points by
--    trip_summary.py, so the list never reads GPS points.
-- 3. Review mark (`trips.reviewed_*`) and admin notes (`trip_notes`), also on a
--    scheduled run that never started (assignment_id + plan_date).
-- 4. Indexes for the list (org + start time, per driver / bus / route).
-- 5. `trip_records_page(jsonb)` — ONE query for the Trips list: started trips
--    AND scheduled runs that never started, filters, problem flag, event counts
--    by severity (from alert_events, the same table as the Alerts page), status
--    counts, sorting and paging — all inside Postgres.
--
-- Module-neutral (University and School trips are the same table; every read is
-- org-scoped). Safe to run twice; nothing is deleted or rewritten except the
-- one-time numbering of trips that have no number yet.

-- ── 1. trip numbers ───────────────────────────────────────────────────────
create table if not exists public.trip_counters (
  org_id uuid primary key references public.organizations(id) on delete cascade,
  last_no integer not null
);
alter table public.trip_counters enable row level security;

alter table public.trips add column if not exists trip_no integer;

-- one-time numbering of existing trips (only rows still without a number)
with base as (
  select org_id, coalesce(max(trip_no), 1000) as top from public.trips group by org_id
), todo as (
  select t.id, t.org_id,
         row_number() over (partition by t.org_id order by coalesce(t.started_at, t.created_at), t.created_at, t.id) as rn
  from public.trips t where t.trip_no is null
)
update public.trips t set trip_no = b.top + todo.rn
from todo join base b on b.org_id = todo.org_id
where t.id = todo.id;

insert into public.trip_counters (org_id, last_no)
select org_id, max(trip_no) from public.trips where trip_no is not null group by org_id
on conflict (org_id) do update set last_no = greatest(public.trip_counters.last_no, excluded.last_no);

create unique index if not exists trips_org_trip_no_uq on public.trips (org_id, trip_no);

create or replace function public.trips_assign_no() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.trip_no is null and new.org_id is not null then
    insert into public.trip_counters as c (org_id, last_no) values (new.org_id, 1001)
    on conflict (org_id) do update set last_no = c.last_no + 1
    returning last_no into new.trip_no;
  end if;
  return new;
end $$;

drop trigger if exists trips_assign_no on public.trips;
create trigger trips_assign_no before insert on public.trips
for each row execute function public.trips_assign_no();

comment on column public.trips.trip_no is
  'Human trip number, unique per org, shown as TR-<n>. Assigned by trigger trips_assign_no; never changes.';

-- ── 2. measured numbers + 3. review ───────────────────────────────────────
alter table public.trips add column if not exists summary jsonb;
alter table public.trips add column if not exists summary_at timestamptz;
alter table public.trips add column if not exists reviewed_at timestamptz;
alter table public.trips add column if not exists reviewed_by uuid;
alter table public.trips add column if not exists reviewed_by_name text;

comment on column public.trips.summary is
  'Measured from the trip''s GPS points by trip_summary.py: distance_km, top_speed_kmh, moving_s, gaps… (cache; recomputed when stale).';

create table if not exists public.trip_notes (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  trip_id uuid references public.trips(id) on delete cascade,
  assignment_id uuid references public.assignments(id) on delete cascade,
  plan_date date,
  author_id uuid,
  author_name text,
  kind text not null default 'note',          -- note | reviewed | unreviewed
  body text,
  created_at timestamptz not null default now(),
  constraint trip_notes_subject check (trip_id is not null or assignment_id is not null)
);
create index if not exists trip_notes_trip_idx on public.trip_notes (trip_id, created_at);
create index if not exists trip_notes_assignment_idx on public.trip_notes (assignment_id, created_at) where assignment_id is not null;
alter table public.trip_notes enable row level security;
drop policy if exists trip_notes_read_org on public.trip_notes;
create policy trip_notes_read_org on public.trip_notes for select using (org_id = auth_org_id());

-- ── 4. indexes for the list ───────────────────────────────────────────────
create index if not exists trips_org_started_idx on public.trips (org_id, started_at desc);
create index if not exists trips_org_driver_started_idx on public.trips (org_id, driver_id, started_at desc);
create index if not exists trips_org_vehicle_started_idx on public.trips (org_id, vehicle_id, started_at desc);
create index if not exists trips_org_route_started_idx on public.trips (org_id, route_id, started_at desc);
create index if not exists trips_summary_todo_idx on public.trips (ended_at) where summary_at is null;
create index if not exists alert_events_trip_sev_idx on public.alert_events (trip_id, severity) where trip_id is not null;

-- ── 5. the list ───────────────────────────────────────────────────────────
-- p: {org, from, to (Cairo days), status[], driver, vehicle, route, problems,
--     trip_no, reviewed ('yes'|'no'), tests ('include'|'exclude'|'only'),
--     sort, limit, offset, late_min, now}
-- status of a row: live | completed | cancelled | upcoming | late_start | not_started
-- "problem": any yellow / red event (what the Alerts page counts as needing
-- attention), a run that did not start on time, or a trip the system closed
-- because the phone went silent.
create or replace function public.trip_records_page(p jsonb) returns jsonb
language plpgsql stable security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid;
  v_from date := coalesce((p->>'from')::date, (now() at time zone 'Africa/Cairo')::date);
  v_to date := coalesce((p->>'to')::date, v_from);
  v_lo timestamptz := (v_from::timestamp) at time zone 'Africa/Cairo';
  v_hi timestamptz := ((v_to + 1)::timestamp) at time zone 'Africa/Cairo';
  v_now timestamptz := coalesce((p->>'now')::timestamptz, now());
  v_late interval := make_interval(mins => coalesce((p->>'late_min')::int, 10));
  v_status text[] := case when jsonb_typeof(p->'status') = 'array'
                          then array(select jsonb_array_elements_text(p->'status')) else null end;
  v_driver uuid := nullif(p->>'driver', '')::uuid;
  v_vehicle uuid := nullif(p->>'vehicle', '')::uuid;
  v_route uuid := nullif(p->>'route', '')::uuid;
  v_problems boolean := coalesce((p->>'problems')::boolean, false);
  v_no int := nullif(p->>'trip_no', '')::int;
  v_reviewed text := p->>'reviewed';
  v_tests text := coalesce(p->>'tests', 'include');
  v_sort text := coalesce(p->>'sort', 'default');
  v_limit int := least(greatest(coalesce((p->>'limit')::int, 50), 1), 500);
  v_offset int := greatest(coalesce((p->>'offset')::int, 0), 0);
  v_result jsonb;
begin
  with trip_rows as (
    select 'trip'::text as kind, t.id, t.trip_no, t.assignment_id, a.trip_date as plan_date,
           case when t.status = 'active' then 'live'
                when t.status = 'cancelled' or t.end_reason = 'cancelled' then 'cancelled'
                when t.status = 'scheduled' then 'upcoming'
                else 'completed' end as status,
           t.driver_id, t.vehicle_id, t.route_id,
           case when a.id is not null and coalesce(a.start_time, r.start_time) is not null
                then (a.trip_date + coalesce(a.start_time, r.start_time)) at time zone 'Africa/Cairo' end as sched_start,
           case when a.id is not null and a.end_time is not null
                then (a.trip_date + a.end_time) at time zone 'Africa/Cairo' end as sched_end,
           t.started_at, t.ended_at, t.end_reason, t.start_mode, coalesce(t.is_test, false) as is_test,
           t.reviewed_at, t.summary, t.live_state, t.last_signal_at,
           a.shift_label
    from public.trips t
    left join public.assignments a on a.id = t.assignment_id
    left join public.routes r on r.id = t.route_id
    where t.org_id = v_org
      and (case when v_no is not null then t.trip_no = v_no
                else t.started_at >= v_lo and t.started_at < v_hi end)
      and (v_driver is null or t.driver_id = v_driver)
      and (v_vehicle is null or t.vehicle_id = v_vehicle)
      and (v_route is null or t.route_id = v_route)
      and (v_reviewed is null or (v_reviewed = 'yes') = (t.reviewed_at is not null))
      and (v_tests = 'include' or (v_tests = 'only') = coalesce(t.is_test, false))
  ), plan_rows as (
    select 'plan'::text as kind, null::uuid as id, null::int as trip_no, a.id as assignment_id, a.trip_date as plan_date,
           null::text as status, a.driver_id, a.vehicle_id, a.route_id,
           case when coalesce(a.start_time, r.start_time) is not null
                then (a.trip_date + coalesce(a.start_time, r.start_time)) at time zone 'Africa/Cairo' end as sched_start,
           case when a.end_time is not null then (a.trip_date + a.end_time) at time zone 'Africa/Cairo' end as sched_end,
           null::timestamptz as started_at, null::timestamptz as ended_at, null::text as end_reason, null::text as start_mode,
           false as is_test, null::timestamptz as reviewed_at, null::jsonb as summary, null::text as live_state,
           null::timestamptz as last_signal_at, a.shift_label
    from public.assignments a
    left join public.routes r on r.id = a.route_id
    where a.org_id = v_org and v_no is null
      and a.trip_date >= v_from and a.trip_date <= v_to
      and (v_driver is null or a.driver_id = v_driver)
      and (v_vehicle is null or a.vehicle_id = v_vehicle)
      and (v_route is null or a.route_id = v_route)
      and v_reviewed is null and v_tests <> 'only'
      and not exists (select 1 from public.trips t where t.assignment_id = a.id)
  ), plans as (
    select pr.kind, pr.id, pr.trip_no, pr.assignment_id, pr.plan_date,
           case
             when pr.sched_start is null then case when pr.plan_date < (v_now at time zone 'Africa/Cairo')::date then 'not_started' else 'upcoming' end
             when v_now < pr.sched_start + v_late then 'upcoming'
             when v_now < coalesce(pr.sched_end, pr.sched_start + interval '3 hours') then 'late_start'
             else 'not_started' end as status,
           pr.driver_id, pr.vehicle_id, pr.route_id, pr.sched_start, pr.sched_end, pr.started_at, pr.ended_at,
           pr.end_reason, pr.start_mode, pr.is_test, pr.reviewed_at, pr.summary, pr.live_state, pr.last_signal_at, pr.shift_label
    from plan_rows pr
  ), allrows as (
    select * from trip_rows union all select * from plans
  ), scored as (
    select x.*, ev.red, ev.yellow, ev.green,
           (coalesce(ev.red, 0) + coalesce(ev.yellow, 0) > 0
            or x.status in ('late_start', 'not_started')
            or x.end_reason in ('app_closed', 'device_power', 'uncertain')) as problem,
           case when x.started_at is not null and x.sched_start is not null
                then extract(epoch from (x.started_at - x.sched_start)) end as start_delay_s,
           case when x.started_at is not null
                then extract(epoch from (coalesce(x.ended_at, v_now) - x.started_at)) end as duration_s
    from allrows x
    left join lateral (
      select count(*) filter (where e.severity = 'red') as red,
             count(*) filter (where e.severity = 'yellow') as yellow,
             count(*) filter (where e.severity = 'green') as green
      from public.alert_events e
      where (x.id is not null and e.trip_id = x.id)
         or (x.id is null and e.assignment_id = x.assignment_id and e.trip_id is null and e.type = 'trip_not_started'
             and (e.metrics->>'due_at') is not null and ((e.metrics->>'due_at')::timestamptz at time zone 'Africa/Cairo')::date = x.plan_date)
    ) ev on true
    where (not v_problems or (coalesce(ev.red, 0) + coalesce(ev.yellow, 0) > 0
            or x.status in ('late_start', 'not_started')
            or x.end_reason in ('app_closed', 'device_power', 'uncertain')))
  ), counted as (
    select jsonb_build_object(
      'all', count(*),
      'live', count(*) filter (where status = 'live'),
      'completed', count(*) filter (where status = 'completed'),
      'cancelled', count(*) filter (where status = 'cancelled'),
      'upcoming', count(*) filter (where status = 'upcoming'),
      'late_start', count(*) filter (where status = 'late_start'),
      'not_started', count(*) filter (where status = 'not_started'),
      'problem', count(*) filter (where problem),
      'unreviewed_problem', count(*) filter (where problem and kind = 'trip' and reviewed_at is null),
      'red', coalesce(sum(red), 0), 'yellow', coalesce(sum(yellow), 0)
    ) as c from scored
  ), filtered as (
    select * from scored where v_status is null or status = any(v_status)
  ), ordered as (
    select f.*, row_number() over (order by
      case when v_sort = 'default' and f.status = 'live' then 0 when v_sort = 'default' and f.status = 'late_start' then 1 else 2 end,
      case when v_sort in ('default', 'newest') then coalesce(f.started_at, f.sched_start) end desc nulls last,
      case when v_sort = 'oldest' then coalesce(f.started_at, f.sched_start) end asc nulls last,
      case when v_sort = 'longest' then f.duration_s end desc nulls last,
      case when v_sort = 'distance' then (f.summary->>'distance_km')::float end desc nulls last,
      case when v_sort = 'events' then coalesce(f.red, 0) end desc nulls last,
      case when v_sort = 'events' then coalesce(f.yellow, 0) end desc nulls last,
      case when v_sort = 'delay' then f.start_delay_s end desc nulls last,
      case when v_sort = 'number' then f.trip_no end desc nulls last,
      coalesce(f.started_at, f.sched_start) desc nulls last, f.trip_no desc nulls last
    ) as rn
    from filtered f
  ), paged as (
    select * from ordered where rn > v_offset and rn <= v_offset + v_limit
  )
  select jsonb_build_object(
    'counts', (select c from counted),
    'total', (select count(*) from filtered),
    'rows', coalesce((select jsonb_agg(jsonb_build_object(
        'kind', kind, 'id', id, 'trip_no', trip_no, 'assignment_id', assignment_id, 'plan_date', plan_date,
        'status', status, 'driver_id', driver_id, 'vehicle_id', vehicle_id, 'route_id', route_id,
        'sched_start', sched_start, 'sched_end', sched_end, 'started_at', started_at, 'ended_at', ended_at,
        'end_reason', end_reason, 'start_mode', start_mode, 'is_test', is_test, 'reviewed_at', reviewed_at,
        'summary', summary, 'live_state', live_state, 'last_signal_at', last_signal_at, 'shift_label', shift_label,
        'red', coalesce(red, 0), 'yellow', coalesce(yellow, 0), 'green', coalesce(green, 0),
        'problem', problem, 'start_delay_s', start_delay_s, 'duration_s', duration_s) order by rn) from paged), '[]'::jsonb)
  ) into v_result;
  return v_result;
end $$;

revoke all on function public.trip_records_page(jsonb) from public, anon, authenticated;
