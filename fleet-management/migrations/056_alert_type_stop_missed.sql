-- 056: "did not stop at a stop" log point (progress_runtime.stop_alerts).
--
--   stop_missed   the bus drove past a scheduled stop that requires a wait
--                 WITHOUT stopping there (the shared stop progression decided
--                 "passed"). Before this, the geofence rule logged such a
--                 drive-through as short_stop "Stopped 0.0 min at X, required
--                 4 min" — on every stop placed on a highway.
--
-- Safe to run twice (IF NOT EXISTS). Enum values cannot be added and used in the
-- same transaction, so this file holds ONLY the enum change. Until it runs the
-- backend writes no stop_missed rows (probe cached like 050 / 053).

alter type alert_type add value if not exists 'stop_missed';
