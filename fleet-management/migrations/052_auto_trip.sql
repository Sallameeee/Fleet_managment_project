-- 052: automatic trip start / end (auto_trip.py).
--
-- trips.start_mode   'manual' (the driver pressed Start trip, also from the
--                    reminder notification) or 'auto' (the driver app's departure
--                    watch saw the bus leave stop 1 and the org has automatic
--                    start switched on). Existing rows become 'manual'.
-- trips.end_reason   gains 'auto_completed' (the server ended the trip: the bus
--                    stayed at the last stop, or parked after every stop was done).
--
-- Settings need no column: organizations.log_settings.auto_trip (jsonb, 043).
-- Only additive; idempotent; safe to run twice; no existing value changes
-- (the end_reason check is replaced by a strictly wider one).

alter table trips add column if not exists start_mode text not null default 'manual';

do $$ begin
    alter table trips add constraint trips_start_mode_check check (start_mode in ('manual', 'auto'));
exception when duplicate_object then null; end $$;

alter table trips drop constraint if exists trips_end_reason_check;
alter table trips add constraint trips_end_reason_check check (end_reason is null or end_reason in
    ('normal', 'cancelled', 'driver_deactivated', 'app_closed', 'network_lost_resumed', 'device_power', 'uncertain',
     'auto_completed'));

comment on column trips.start_mode is
    'manual | auto — auto = started by the driver app when the bus left stop 1 inside the window (auto_trip.py)';

-- The Today screen reads the trips of the day by assignment.
create index if not exists idx_trips_assignment_started on trips (assignment_id, started_at);
