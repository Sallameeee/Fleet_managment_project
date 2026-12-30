-- 072 — transport module: the plans the dispatch engine makes (additive only)
--  tr_zones.far / .reserved : a far zone counts as two trips when work is shared; a reserved
--                             one belongs to somebody outside the plan
--  tr_dispatch              : one row per plan asked for: queued, running, done, failed or cancelled.
--                             A plan is a proposal. tr_trips changes only when a person applies it.
--  tr_dispatch_apply        : puts a plan in the day (or takes it out again) in one transaction, and
--                             only while every trip in it is still as it was when the plan was made

alter table public.tr_zones add column if not exists far boolean;
alter table public.tr_zones add column if not exists reserved boolean;

create table if not exists public.tr_dispatch (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  kind text not null default 'day' check (kind in ('day', 'change')),
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed', 'cancelled')),
  keep text not null default 'given' check (keep in ('given', 'locked')),   -- which trips stay as they are: every one that has a driver, or only the locked ones
  now_min int,                    -- the minute of the plan day it was asked at, when that day had begun
  ask jsonb,                      -- kind 'change': what happened, [{kind, driver, ...}]
  input jsonb,                    -- what the engine was given
  was jsonb,                      -- {trip: [driver, bus, start, minutes]} at that moment
  left_out jsonb,                 -- [{trip, code, ar, en}] trips the engine could not be given
  plan jsonb,                     -- what it answered
  summary jsonb,                  -- the numbers a list of plans needs
  wrote jsonb,                    -- {trip: [start, minutes]} set by this plan when it was applied
  error jsonb,                    -- {ar, en, detail}
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text,
  started_at timestamptz,
  beat_at timestamptz not null default now(),   -- the server that works on it says so every few seconds
  finished_at timestamptz,
  applied_at timestamptz,
  applied_by uuid,
  applied_by_name text,
  batch_id uuid,                  -- the batch in tr_changes, so it can be undone
  undone_at timestamptz
);
create index if not exists tr_dispatch_day_idx on public.tr_dispatch (org_id, plan_date, created_at desc);
create unique index if not exists tr_dispatch_one_idx on public.tr_dispatch (org_id, plan_date) where status in ('queued', 'running');

alter table public.tr_dispatch enable row level security;

-- p = {org, id, undo: bool, wrote, + the arguments of tr_plan_apply (date, batch, actor, actor_name, source, note, changes)}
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
  else
    update tr_dispatch set applied_at = now(), undone_at = null, applied_by = nullif(p->>'actor', '')::uuid, applied_by_name = p->>'actor_name',
      batch_id = (got->>'batch')::uuid, wrote = p->'wrote' where id = d.id;
  end if;
  return got;
end $$;

revoke all on function public.tr_dispatch_apply(jsonb) from public, anon, authenticated;
grant execute on function public.tr_dispatch_apply(jsonb) to service_role;

notify pgrst, 'reload schema';
