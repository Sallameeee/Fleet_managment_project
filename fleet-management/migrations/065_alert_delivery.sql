-- 065 — Alert delivery: urgent alerts reach the right person wherever they are
-- (study roadmap item 4).
--
-- * push_subscriptions: one row per browser / installed dashboard that turned
--   on notifications (Web Push endpoint + keys, language, label).
-- * mobile_devices: one row per phone of the RouteMind app (FCM token), for
--   any role (driver / supervisor, student, parent, staff). The next task
--   (students & parents app) registers devices here.
-- * notify_prefs: a person's own choices (which alerts, which channels, the
--   summary frequency, quiet hours) + when their last summary went out.
-- * notify_org_policy: the organisation's defaults (who gets urgent alerts,
--   escalation, daily cap, quiet hours, summary frequency).
-- * notification_deliveries: EVERY delivery attempt — channel, recipient,
--   queued / sent / delivered / failed / skipped / held, opened, acted, retries.
-- * notify_keys: server secrets created on first use (the VAPID key pair for
--   Web Push and the receipt-signing secret). Service role only.
-- * alert_events: when delivery was planned, escalated and acknowledged.
--
-- Safe and repeatable: only adds; never deletes or rewrites data.

create table if not exists public.push_subscriptions (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  user_id uuid not null,
  endpoint text not null,
  p256dh text not null,
  auth text not null,
  lang text not null default 'ar',
  label text,
  user_agent text,
  origin text,
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  last_ok_at timestamptz,
  last_error text,
  failures integer not null default 0,
  disabled_at timestamptz,
  disabled_reason text
);
create unique index if not exists push_subscriptions_endpoint_idx on public.push_subscriptions (endpoint);
create index if not exists push_subscriptions_user_idx on public.push_subscriptions (user_id) where disabled_at is null;
alter table public.push_subscriptions enable row level security;

create table if not exists public.mobile_devices (
  id uuid primary key default gen_random_uuid(),
  org_id uuid,
  user_id uuid not null,
  role text,
  platform text not null default 'android',
  app text not null default 'routemind',
  token text not null,
  app_version text,
  lang text not null default 'ar',
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  last_ok_at timestamptz,
  last_error text,
  failures integer not null default 0,
  disabled_at timestamptz,
  disabled_reason text
);
create unique index if not exists mobile_devices_token_idx on public.mobile_devices (token);
create index if not exists mobile_devices_user_idx on public.mobile_devices (user_id) where disabled_at is null;
alter table public.mobile_devices enable row level security;

create table if not exists public.notify_prefs (
  user_id uuid primary key,
  org_id uuid not null,
  prefs jsonb not null default '{}'::jsonb,
  last_digest_at timestamptz,
  updated_at timestamptz not null default now()
);
create index if not exists notify_prefs_org_idx on public.notify_prefs (org_id);
alter table public.notify_prefs enable row level security;

create table if not exists public.notify_org_policy (
  org_id uuid primary key,
  policy jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  updated_by uuid,
  updated_by_name text
);
alter table public.notify_org_policy enable row level security;

create table if not exists public.notification_deliveries (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  event_id uuid,
  event_type text,
  trip_id uuid,
  kind text not null,                 -- alert | escalation | digest | test | onboard | rider
  user_id uuid,
  recipient_name text,
  recipient_role text,
  channel text not null,              -- web_push | email | mobile_push | sms | whatsapp | digest | none
  target_id uuid,
  target_label text,
  status text not null default 'queued',  -- queued | sending | sent | delivered | failed | skipped | held | in_digest
  reason text,
  attempts integer not null default 0,
  next_try_at timestamptz,
  sent_at timestamptz,
  delivered_at timestamptz,
  opened_at timestamptz,
  acted_at timestamptz,
  action text,
  error text,
  provider_id text,
  lang text,
  title text,
  body text,
  payload jsonb,
  dedup_key text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists notification_deliveries_dedup_idx on public.notification_deliveries (dedup_key);
create index if not exists notification_deliveries_event_idx on public.notification_deliveries (event_id);
create index if not exists notification_deliveries_org_idx on public.notification_deliveries (org_id, created_at desc);
create index if not exists notification_deliveries_user_idx on public.notification_deliveries (user_id, created_at desc);
create index if not exists notification_deliveries_due_idx on public.notification_deliveries (next_try_at) where status = 'queued';
create index if not exists notification_deliveries_held_idx on public.notification_deliveries (user_id) where status = 'held';
alter table public.notification_deliveries enable row level security;

create table if not exists public.notify_keys (
  name text primary key,
  value text not null,
  created_at timestamptz not null default now()
);
alter table public.notify_keys enable row level security;

alter table public.alert_events add column if not exists delivery_planned_at timestamptz;
alter table public.alert_events add column if not exists escalated_at timestamptz;
alter table public.alert_events add column if not exists acked_at timestamptz;
alter table public.alert_events add column if not exists acked_by uuid;
alter table public.alert_events add column if not exists acked_by_name text;
alter table public.alert_events add column if not exists acked_via text;
create index if not exists alert_events_delivery_todo_idx on public.alert_events (notified_at)
  where severity = 'red' and delivery_planned_at is null;
create index if not exists alert_events_escalate_idx on public.alert_events (notified_at)
  where severity = 'red' and escalated_at is null and acked_at is null;
