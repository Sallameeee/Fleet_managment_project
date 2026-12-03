-- 061: what the driver's phone says about itself (tracking reliability).
--
-- The driver app sends its own state on every heartbeat ("phone"): the
-- problems it sees (location switched off, location permission removed,
-- location allowed only while the app is open, battery saver limiting
-- location, airplane mode), its GPS state, and — after the app was stopped —
-- Android's own record of why (closed from recent apps, closed by the battery
-- manager, closed for memory, crash, app updated, phone restarted).
-- Heartbeats are queued while the phone is offline, so after a silence they
-- arrive with the whole story.
--
-- phone_cause.py turns these reports into the cause shown on the "connection
-- lost", "no location" and "trip closed after silence" events, instead of a
-- guess. Nothing here is a debugging log: it is the product's answer to "why
-- did this bus go silent?".
--
--   trip_heartbeats.phone   the state sent with that heartbeat (JSON object)
--   trips.last_phone        the latest state, for the sweeper (no extra query)
--   trips.last_phone_at     when the phone sent it
--
-- Shared by both modules (trips and heartbeats are module-neutral). Safe to
-- run twice.

alter table public.trip_heartbeats add column if not exists phone jsonb;
alter table public.trips add column if not exists last_phone jsonb;
alter table public.trips add column if not exists last_phone_at timestamptz;

comment on column public.trip_heartbeats.phone is
  'Driver phone state sent with this heartbeat (issues, gps, exit record). See phone_cause.py.';
comment on column public.trips.last_phone is
  'Latest driver phone state (from heartbeats); the sweeper names the cause of a silence from it.';
comment on column public.trips.last_phone_at is
  'When the phone sent trips.last_phone.';
