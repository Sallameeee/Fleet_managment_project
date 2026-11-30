-- 053: route-aware tracking log point (route_match.py + stop_progress route mode).
--
--   wrong_way   the bus drove >= 80 m backwards along its route line
--               (anomalies.wrong_way_detected: one alert per trip per 15 min,
--               School managers also get a notification)
--
-- Safe to run twice (IF NOT EXISTS). Enum values cannot be added and used in the
-- same transaction, so this file holds ONLY the enum change. Until it runs the
-- backend still detects wrong way and writes the Trip debug line, without an
-- alerts row (probe cached like 050).

alter type alert_type add value if not exists 'wrong_way';
