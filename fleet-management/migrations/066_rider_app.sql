-- 066 — Riders app (parents in School, students in University).
--
-- * rider_org_settings: what an organisation lets its riders see and receive
--   (which buses, other stops, contacts, default language, student choice,
--   which automatic notifications). One row per organisation; missing row =
--   the module's safe defaults.
-- * rider_prefs: a rider's own choices (language, which notifications, how
--   early "the bus is approaching" should come).
-- * rider_messages: the rider's inbox — every automatic notification
--   (bus started, approaching, at your stop, running late, boarded, cancelled,
--   office message) in English and Arabic. Read in the app today; the same
--   row is pushed to the phone once Firebase is configured.
--
-- Safe and repeatable: only adds; never deletes or rewrites data.

create table if not exists public.rider_org_settings (
  org_id uuid primary key,
  settings jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  updated_by uuid,
  updated_by_name text
);
alter table public.rider_org_settings enable row level security;

create table if not exists public.rider_prefs (
  user_id uuid primary key,
  org_id uuid not null,
  lang text,
  prefs jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
alter table public.rider_prefs enable row level security;

create table if not exists public.rider_messages (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  user_id uuid not null,
  module text not null,
  student_id uuid,
  trip_id uuid,
  route_id uuid,
  kind text not null,
  title_en text not null,
  title_ar text not null,
  body_en text,
  body_ar text,
  data jsonb not null default '{}'::jsonb,
  dedup_key text,
  created_at timestamptz not null default now(),
  read_at timestamptz
);
create unique index if not exists rider_messages_dedup_idx on public.rider_messages (dedup_key);
create index if not exists rider_messages_user_idx on public.rider_messages (user_id, created_at desc);
create index if not exists rider_messages_trip_idx on public.rider_messages (trip_id);
alter table public.rider_messages enable row level security;
