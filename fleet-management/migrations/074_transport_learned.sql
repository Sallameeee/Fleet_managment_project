-- 074 — transport module: what the company's own old lists teach the system (additive only)
--  tr_learned             : one row per line of an old distribution: this hour, these zones, this driver (null = somebody
--                           who is not one of our drivers). It changes no trip, starts nothing and tells nobody.
--  tr_said                : what a written text means, once a person has said so: a driver's name, a place, a whole line,
--                           a word that is only a detail, or a note in a sheet's pickup column
--  tr_drivers.areas       : {zone id: 'own' | 'never'}, set by a person; stronger than what was learned
--  tr_drivers.hours_guess : the working hours were worked out from old lists; the company has not confirmed them

create table if not exists public.tr_learned (
  id bigserial primary key,
  org_id uuid not null references public.organizations(id) on delete cascade,
  day date not null,                             -- the plan day
  site_id uuid not null references public.tr_sites(id) on delete cascade,
  direction text not null check (direction in ('in', 'out')),
  shift_min int not null,                        -- minutes of the plan day, above 1440 after midnight
  zone_ids jsonb not null,
  driver_id uuid references public.profiles(id) on delete cascade,
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text
);
create index if not exists tr_learned_day_idx on public.tr_learned (org_id, day, site_id);

create table if not exists public.tr_said (
  org_id uuid not null references public.organizations(id) on delete cascade,
  kind text not null check (kind in ('driver', 'place', 'line', 'detail', 'note')),
  site text not null default '',                 -- zones belong to a site; '' = everywhere
  said text not null,                            -- as transport_core.norm writes it
  means jsonb not null default '{}'::jsonb,      -- {driver} | {zones} | {zones, driver} | {} | {in, out}
  updated_at timestamptz not null default now(),
  updated_by uuid,
  primary key (org_id, kind, site, said)
);

alter table public.tr_drivers add column if not exists areas jsonb;
alter table public.tr_drivers add column if not exists hours_guess boolean;
alter table public.tr_learned enable row level security;
alter table public.tr_said enable row level security;

-- p = {org, day, site, actor, actor_name, hours: [[direction, shift_min]], rows: [{direction, shift_min, zone_ids, driver_id}]}
-- The hours that a list holds replace what was known for the same hours, so the same list twice counts once,
-- and the two or three messages of one day can be given one after another. {hours: null} clears the whole day.
create or replace function public.tr_learn(p jsonb) returns int
language plpgsql security definer set search_path = public as $$
declare
  v_org uuid := (p->>'org')::uuid; v_day date := (p->>'day')::date; v_site uuid := (p->>'site')::uuid; n int;
begin
  perform pg_advisory_xact_lock(hashtext('tr_learn' || v_org::text || v_day::text));
  delete from tr_learned l where l.org_id = v_org and l.day = v_day and l.site_id = v_site
    and (jsonb_typeof(p->'hours') is distinct from 'array'
         or exists (select 1 from jsonb_array_elements(p->'hours') h where h->>0 = l.direction and (h->>1)::int = l.shift_min));
  insert into tr_learned (org_id, day, site_id, direction, shift_min, zone_ids, driver_id, created_by, created_by_name)
    select v_org, v_day, v_site, r->>'direction', (r->>'shift_min')::int, r->'zone_ids', nullif(r->>'driver_id', '')::uuid,
           nullif(p->>'actor', '')::uuid, p->>'actor_name'
    from jsonb_array_elements(coalesce(p->'rows', '[]'::jsonb)) r;
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.tr_learn(jsonb) from public, anon, authenticated;
grant execute on function public.tr_learn(jsonb) to service_role;
notify pgrst, 'reload schema';
