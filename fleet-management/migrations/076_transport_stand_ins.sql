-- 076 — transport module: who works in a driver's place on one day (additive only)
--  tr_stand_ins : a person who is not one of the drivers here takes a driver's bus, hours and usual day, for that day only.
--                 His name stands in the lists and the messages of the day, and the day is not learned as the driver's own.
--                 An absence written after it counts again: then he did not come either.
--  tr_drivers.hours_left : {start, end}, the hours a driver really had, which a person saw beside the written ones and left aside.
--                          They are not shown again until they are others.

create table if not exists public.tr_stand_ins (
  org_id uuid not null references public.organizations(id) on delete cascade,
  plan_date date not null,
  driver_id uuid not null,                       -- the driver whose place it is
  name text not null,                            -- who works that day
  created_at timestamptz not null default now(),
  created_by uuid,
  created_by_name text,
  primary key (org_id, plan_date, driver_id)
);
alter table public.tr_stand_ins enable row level security;

alter table public.tr_drivers add column if not exists hours_left jsonb;

notify pgrst, 'reload schema';
