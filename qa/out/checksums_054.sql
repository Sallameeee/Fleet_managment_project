-- Real-data fingerprint before/after migrations 053 + 054 (pre-existing columns only).
select 'trips' t, count(*) n, md5(string_agg(row(id, org_id, assignment_id, driver_id, route_id, vehicle_id, status, started_at, ended_at,
       score, end_reason, end_detail, progress_state, progress_version, start_mode, last_fix_at)::text, ',' order by id)) h from trips
union all select 'location_pings', count(*), md5(string_agg(row(id, trip_id, lat, lng, speed, heading, recorded_at, is_outlier, reject_reason, accuracy)::text, ',' order by id)) from location_pings
union all select 'stop_visits', count(*), md5(string_agg(v::text, ',' order by id)) from stop_visits v
union all select 'profiles', count(*), md5(string_agg(p::text, ',' order by id)) from profiles p
union all select 'organizations', count(*), md5(string_agg(o::text, ',' order by id)) from organizations o
union all select 'alerts', count(*), md5(string_agg(a::text, ',' order by id)) from alerts a
union all select 'assignments', count(*), md5(string_agg(a::text, ',' order by id)) from assignments a
union all select 'routes', count(*), md5(string_agg(r::text, ',' order by id)) from routes r
union all select 'route_stops', count(*), md5(string_agg(s::text, ',' order by id)) from route_stops s
order by 1;
