-- 049: make the app-event de-duplication index usable by ON CONFLICT.
--
-- 048 created uq_trip_events_client as a PARTIAL unique index
-- (... where client_event_id is not null). PostgREST's upsert
-- (on_conflict=trip_id,client_event_id) emits ON CONFLICT (trip_id, client_event_id)
-- without the index predicate, and Postgres only matches a partial index when the
-- predicate is given: every app-event batch failed with 42P10 "there is no unique
-- or exclusion constraint matching the ON CONFLICT specification" (found on the
-- real phone test 2026-11-29; the in-memory test DB does not enforce it).
--
-- A plain unique index is equivalent: NULLs are distinct in a Postgres unique
-- index, so server rows (client_event_id NULL) are never constrained.
-- Idempotent; safe to run twice. Run after 048.

create unique index if not exists uq_trip_events_trip_client
    on trip_events (trip_id, client_event_id);

drop index if exists uq_trip_events_client;
