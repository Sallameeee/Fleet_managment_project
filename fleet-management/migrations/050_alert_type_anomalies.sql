-- 050: critical-anomaly LOG POINTS (anomalies.py, Part 5) reuse the alerts
-- table / alert_type enum, like the trip-lifecycle points of 045.
--
--   gps_lost          driver app alive, no GPS fix for N minutes (once per episode)
--   trip_not_started  a scheduled assignment's start passed by N minutes, no trip
--
-- Both are toggled per org in Edit Logs (organizations.log_settings) with a
-- threshold and a `notify` flag. Until this runs the backend still detects
-- them and writes the Trip debug log, but stores no alerts rows.
--
-- Safe to run twice (IF NOT EXISTS). Enum values cannot be added and used in
-- the same transaction, so this file holds ONLY the enum change.
-- NOT APPLIED to production yet (Part 5 is on feat/smart-driver-algorithms).

alter type alert_type add value if not exists 'gps_lost';
alter type alert_type add value if not exists 'trip_not_started';
