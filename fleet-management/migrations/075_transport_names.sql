-- 075 — transport module: a name on every line, and a plan that can be watched while it is made (additive only)
--  tr_hired               : the outside vehicles of a day. Each keeps its number and, once a person has written it, a name;
--                           its trips are the ones that person drives. Rows appear when a plan is applied and go when it is taken back.
--  tr_learned.other_name  : who drove a line of an old list when he is not one of our drivers, so that his name can be offered again
--  tr_zones.reserved_name : who a reserved zone is reserved for; written in the group list where nobody else is
--  tr_dispatch.progress   : what the engine is doing now and the best plan so far, only while it works
--  tr_imports.names       : {row: name} for the rows that still wait for an answer. Erased when the row is answered or left,
--                           and when the upload is replaced or taken back. Nothing else reads it.

create table if not exists public.tr_hired (
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  n int not null,                                -- "outside 1": the number in the group list
  kind text not null default 'bus' check (kind in ('bus', 'car')),
  name text,                                     -- null = nobody yet
  trips jsonb not null default '[]'::jsonb,      -- [trip id]
  zone_ids jsonb not null default '[]'::jsonb,   -- where they go, for the next time this name is offered
  updated_at timestamptz not null default now(),
  updated_by uuid,
  primary key (org_id, plan_date, n)
);
alter table public.tr_hired enable row level security;

alter table public.tr_learned  add column if not exists other_name text;
alter table public.tr_zones    add column if not exists reserved_name text;
alter table public.tr_dispatch add column if not exists progress jsonb;
alter table public.tr_imports  add column if not exists names jsonb;

-- the same function as 074, with the other person's name ----
create or replace function public.tr_learn(p jsonb) returns int
language plpgsql security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid; v_day date := (p->>'day')::date; v_site uuid := (p->>'site')::uuid; n int;
begin
  perform pg_advisory_xact_lock(hashtext('tr_learn' || v_org::text || v_day::text));
  delete from tr_learned l where l.org_id = v_org and l.day = v_day and l.site_id = v_site
    and (jsonb_typeof(p->'hours') is distinct from 'array'
         or exists (select 1 from jsonb_array_elements(p->'hours') h where h->>0 = l.direction and (h->>1)::int = l.shift_min));
  insert into tr_learned (org_id, day, site_id, direction, shift_min, zone_ids, driver_id, other_name, created_by, created_by_name)
    select v_org, v_day, v_site, r->>'direction', (r->>'shift_min')::int, r->'zone_ids', nullif(r->>'driver_id', '')::uuid, nullif(r->>'other_name', ''),
           nullif(p->>'actor', '')::uuid, p->>'actor_name'
    from jsonb_array_elements(coalesce(p->'rows', '[]'::jsonb)) r;
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.tr_learn(jsonb) from public, anon, authenticated;
grant execute on function public.tr_learn(jsonb) to service_role;

notify pgrst, 'reload schema';
