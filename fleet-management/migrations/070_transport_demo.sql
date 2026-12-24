-- 070 — transport module, second part (additive only)
--  tr_drivers.app_seen_at : when the driver's app last asked for the day
--  tr_demo_drives         : one recorded drive per demo road (demo organisations only), replayed by the simulator
--  tr_source              : a simulated demo day never becomes the start of a real plan
alter table public.tr_drivers add column if not exists app_seen_at timestamptz;

create table if not exists public.tr_demo_drives (
  route_id uuid primary key references public.routes(id) on delete cascade,
  org_id uuid not null references public.organizations(id) on delete cascade,
  end_s real not null,
  visits jsonb not null,
  track text not null
);
alter table public.tr_demo_drives enable row level security;
create index if not exists tr_demo_drives_org_idx on public.tr_demo_drives (org_id);
create index if not exists trips_transport_active_idx on public.trips (org_id) where status = 'active' and tracking_source is not null;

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
      where t.org_id = v_org and t.plan_date < v_date and t.plan_date >= v_date - 42 and y.published_at is not null and not coalesce(y.sim, false)
        and t.run_id is not null and t.status <> 'cancelled' and t.pub is not null
      group by 1
    ), s as (select plan_date, hit, 2.0 * hit / nullif(total + cardinality(v_runs), 0) as score from d)
    select plan_date into v_day from s where hit > 0 and score >= (select max(score) from s) - 0.1 order by plan_date desc limit 1;
  end if;
  select jsonb_agg(to_jsonb(x)) into v_rows from (
    select distinct on (t.run_id) t.run_id, t.plan_date, t.driver_id, t.vehicle_id, t.depart_min, t.keep, t.base, t.status, y.published_at
    from tr_trips t join tr_days y on y.org_id = t.org_id and y.plan_date = t.plan_date
    where t.org_id = v_org and t.run_id = any(v_runs) and t.pub is not null and t.plan_date < v_date and t.plan_date >= v_date - 120
      and y.published_at is not null and not coalesce(y.sim, false)
    order by t.run_id, (t.plan_date = v_day) desc, t.plan_date desc) x;
  return jsonb_build_object('day', v_day, 'rows', coalesce(v_rows, '[]'::jsonb));
end $$;
revoke all on function public.tr_source(jsonb) from public, anon, authenticated;
grant execute on function public.tr_source(jsonb) to service_role;

-- one row per device in a company, whichever key it arrived through
create unique index if not exists tr_devices_org_ref_uq on public.tr_devices (org_id, device_ref);
