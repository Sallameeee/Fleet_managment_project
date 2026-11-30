// ROUTE MATCHING — the driver app's copy of fleet-management/route_match.py.
//
// WHERE ON THE ROUTE is the bus? prepareRoute() projects the route line onto a
// local metric plane, measures the distance ALONG it and puts every stop on it
// (on the first pass at or after the previous stop, so a road the route drives
// twice never gets a stop on the wrong pass). updateRouteMatch() follows the bus
// along the line inside a window around its last position, judges its heading
// from real movement only (fwd / back / cross) and flags off-route, rejoin and
// wrong way. Line-by-line port: same constants, same arithmetic order, checked
// against the same golden vectors (test/vectors.json: route_prepare,
// pipeline_route). Change one side only together with the other.

import 'dart:math' as math;

const double kRouteK = 111320.0;
const double kRouteMaxOffsetM = 100.0;
const double _backM = 150.0;
const double _aheadM = 250.0;
const double _backMps = 15.0;
const double _maxMps = 45.0;
const double _maxDtS = 900.0;
const double _passTolM = 15.0;
const int _reacquireFixes = 3;
const int _leftFixes = 3;
const double _headMinM = 40.0;
const double _headMinMSpeedless = 80.0;
const double _headMinMps = 2.0;
const double kRouteWrongWayM = 80.0;
const double _minLengthM = 200.0;
const double _poorStopM = 300.0;

const double _inf = double.infinity;

double _rad(double deg) => deg * (math.pi / 180.0);

/// [[lng, lat], ...] from a routes.geometry value (LineString or a Feature
/// wrapping one), or null when there is no usable line.
List? routeLineCoords(Object? geometry) {
  var g = geometry;
  if (g is Map && g['type'] == 'Feature') g = g['geometry'];
  if (g is Map && g['type'] == 'LineString') {
    final c = g['coordinates'];
    if (c is List && c.length >= 2) return c;
  }
  return null;
}

List<double> _project(Map route, double lat, double lng) =>
    [(lng - (route['lng0'] as double)) * (route['kx'] as double), (lat - (route['lat0'] as double)) * kRouteK];

/// [along, offset, t] of the closest point to (x, y) on segment i.
List<double> _projSeg(Map route, int i, double x, double y) {
  final xy = route['xy'] as List;
  final a = xy[i] as List, b = xy[i + 1] as List;
  final ax = a[0] as double, ay = a[1] as double, bx = b[0] as double, by = b[1] as double;
  final dx = bx - ax, dy = by - ay;
  final l2 = dx * dx + dy * dy;
  var t = 0.0;
  if (l2 > 0) {
    t = ((x - ax) * dx + (y - ay) * dy) / l2;
    t = t < 0 ? 0.0 : (t > 1 ? 1.0 : t);
  }
  final cx = ax + t * dx, cy = ay + t * dy;
  final ex = x - cx, ey = y - cy;
  final cum = route['cum'] as List;
  final c0 = cum[i] as double, c1 = cum[i + 1] as double;
  return [c0 + t * (c1 - c0), math.sqrt(ex * ex + ey * ey), t];
}

class _Passes {
  final List<List<double>> passes; // [along, off, seg]
  final double best;
  _Passes(this.passes, this.best);
}

_Passes _passes(Map route, double x, double y, double lo, double hi, double tol) {
  final cum = route['cum'] as List;
  final n = cum.length - 1;
  final proj = List<List<double>?>.filled(n, null);
  var best = _inf;
  for (var i = 0; i < n; i++) {
    if ((cum[i + 1] as double) < lo || (cum[i] as double) > hi) continue;
    final pr = _projSeg(route, i, x, y);
    proj[i] = [pr[0], pr[1]];
    if (pr[1] < best) best = pr[1];
  }
  final out = <List<double>>[];
  List<double>? cur;
  final lim = best + tol;
  for (var i = 0; i < n; i++) {
    final pr = proj[i];
    if (pr == null || pr[1] > lim) {
      if (cur != null) {
        out.add(cur);
        cur = null;
      }
      continue;
    }
    if (cur == null || pr[1] < cur[1]) cur = [pr[0], pr[1], i.toDouble()];
  }
  if (cur != null) out.add(cur);
  return _Passes(out, best);
}

double _bestOff(Map route, double x, double y) {
  var best = _inf;
  final n = (route['cum'] as List).length - 1;
  for (var i = 0; i < n; i++) {
    final o = _projSeg(route, i, x, y)[1];
    if (o < best) best = o;
  }
  return best;
}

double _r1(num x) => (x * 10).round() / 10.0;

/// Prepare a route line for matching (see route_match.py prepare()).
Map<String, dynamic> prepareRoute(List? coords, List<Map> stops, {double farM = 60.0}) {
  final pts = <List<double>>[];
  for (final c in coords ?? const []) {
    if (c is! List || c.length < 2 || c[0] is! num || c[1] is! num) continue;
    final lng = (c[0] as num).toDouble(), lat = (c[1] as num).toDouble();
    if (lat.isNaN || lng.isNaN) continue;
    if (pts.isNotEmpty && pts.last[0] == lat && pts.last[1] == lng) continue;
    pts.add([lat, lng]);
  }
  if (pts.length < 2) {
    return {'ok': false, 'quality': 'missing', 'issues': [{'code': 'no_line'}], 'stops': <String, dynamic>{}, 'length_m': 0.0};
  }
  final lat0 = pts[0][0], lng0 = pts[0][1];
  final route = <String, dynamic>{'lat0': lat0, 'lng0': lng0, 'kx': kRouteK * math.cos(_rad(lat0)), 'xy': <List<double>>[], 'cum': <double>[0.0]};
  for (final p in pts) {
    (route['xy'] as List).add(_project(route, p[0], p[1]));
  }
  final xy = route['xy'] as List, cum = route['cum'] as List<double>;
  for (var i = 1; i < pts.length; i++) {
    final dx = (xy[i] as List)[0] - (xy[i - 1] as List)[0];
    final dy = (xy[i] as List)[1] - (xy[i - 1] as List)[1];
    cum.add(cum.last + math.sqrt(dx * dx + dy * dy));
  }
  final total = cum.last;
  route['length_m'] = total;
  final issues = <Map<String, dynamic>>[];
  final placed = <String, dynamic>{};
  var prev = -_inf;
  for (final s in stops) {
    if (s['lat'] == null || s['lng'] == null) continue;
    final p = _project(route, (s['lat'] as num).toDouble(), (s['lng'] as num).toDouble());
    final ps = _passes(route, p[0], p[1], -_inf, _inf, 25.0 + 0.25 * _bestOff(route, p[0], p[1]));
    List<double>? pick;
    for (final q in ps.passes) {
      if (q[0] >= prev - 20.0) {
        pick = q;
        break;
      }
    }
    final orderOk = pick != null;
    if (pick == null) {
      if (ps.passes.isNotEmpty) {
        pick = ps.passes.first;
        for (final q in ps.passes) {
          if (q[1] < pick![1]) pick = q;
        }
      } else {
        pick = [0.0, ps.best, 0.0];
      }
      issues.add({'code': 'stop_order', 'stop_id': s['id']});
    }
    final far = pick![1] > farM;
    placed[s['id'].toString()] = {'along': pick[0], 'offset': pick[1], 'far': far, 'order_ok': orderOk};
    if (far) issues.add({'code': 'stop_far', 'stop_id': s['id'], 'offset_m': _r1(pick[1])});
    if (pick[1] > _poorStopM) issues.add({'code': 'stop_off_line', 'stop_id': s['id'], 'offset_m': _r1(pick[1])});
    if (orderOk) prev = pick[0];
  }
  route['stops'] = placed;
  var quality = 'good';
  if (issues.any((i) => i['code'] == 'stop_far')) quality = 'fair';
  if (total < _minLengthM) {
    issues.add({'code': 'too_short', 'length_m': _r1(total)});
    quality = 'poor';
  }
  if (issues.any((i) => i['code'] == 'stop_order' || i['code'] == 'stop_off_line')) quality = 'poor';
  route['quality'] = quality;
  route['issues'] = issues;
  route['ok'] = quality == 'good' || quality == 'fair';
  return route;
}

Map<String, dynamic> newRouteMatch() => {
      'a': null, 'off': null, 'on': false, 'seg': 0, 'pa': null, 'poff': null, 'pon': false,
      'lx': null, 'ly': null, 'la': null, 'mx': null, 'my': null, 'head': null, 'hc': null, 'hc_n': 0, 'hlast': null,
      'moved': false, 'back_m': 0.0, 'ww': false, 'out_n': 0, 'left': false, 'cand': null, 'cand_n': 0, 'prog': null, 'jump': false,
    };

List<double> _closestPass(List<List<double>> passes, double a) {
  List<double>? best;
  var bg = 0.0;
  for (final p in passes) {
    var g = p[0] - a;
    g = g < 0 ? -g : g;
    if (best == null || g < bg) {
      best = p;
      bg = g;
    }
  }
  return best!;
}

void _set(Map rm, List<double> p) {
  rm['a'] = p[0];
  rm['off'] = p[1];
  rm['seg'] = p[2].toInt();
  rm['on'] = true;
}

/// Advance the matcher by one accepted fix (mutates `rm`). Flags: 'left'
/// (offset m), 'rejoined' (jump m), 'ww_start' (backward m), 'ww_end'.
Map<String, dynamic> updateRouteMatch(Map route, Map<String, dynamic> rm, double lat, double lng, double? dt, double? speed) {
  final flags = <String, dynamic>{};
  final xy = _project(route, lat, lng);
  final x = xy[0], y = xy[1];
  rm['pa'] = rm['a'];
  rm['poff'] = rm['off'];
  rm['pon'] = rm['on'] == true;
  rm['jump'] = false;
  rm['moved'] = false;
  final a = (rm['a'] as num?)?.toDouble();
  final d = dt == null ? 0.0 : (dt < _maxDtS ? dt : _maxDtS);
  if (a == null) {
    final ps = _passes(route, x, y, -_inf, _inf, _passTolM);
    if (ps.passes.isNotEmpty && ps.best <= kRouteMaxOffsetM) {
      _set(rm, ps.passes.first);
    } else {
      rm['on'] = false;
      rm['off'] = ps.best;
    }
  } else {
    final ps = _passes(route, x, y, a - _backM - _backMps * d, a + _aheadM + _maxMps * d, _passTolM);
    if (ps.passes.isNotEmpty && ps.best <= kRouteMaxOffsetM) {
      _set(rm, _closestPass(ps.passes, a));
      rm['cand'] = null;
      rm['cand_n'] = 0;
    } else {
      final gp = _passes(route, x, y, -_inf, _inf, _passTolM);
      if (gp.passes.isNotEmpty && gp.best <= kRouteMaxOffsetM) {
        final p = _closestPass(gp.passes, a);
        final c = (rm['cand'] as num?)?.toDouble();
        final gap = c == null ? 0.0 : (p[0] >= c ? p[0] - c : c - p[0]);
        rm['cand_n'] = (c != null && gap <= _aheadM + _maxMps * d) ? ((rm['cand_n'] as int?) ?? 0) + 1 : 1;
        rm['cand'] = p[0];
        if ((rm['cand_n'] as int) >= _reacquireFixes || (gp.passes.length == 1 && gp.best <= kRouteMaxOffsetM / 2)) {
          flags['rejoined'] = p[0] - a;
          _set(rm, p);
          rm['jump'] = true;
          rm['cand'] = null;
          rm['cand_n'] = 0;
          rm['prog'] = p[0];
        } else {
          rm['on'] = false;
          rm['off'] = gp.best;
        }
      } else {
        rm['on'] = false;
        rm['off'] = gp.best;
        rm['cand'] = null;
        rm['cand_n'] = 0;
      }
    }
  }
  _heading(route, rm, x, y, d, speed, flags);
  if (rm['on'] == true) {
    rm['out_n'] = 0;
    if (rm['left'] == true) {
      rm['left'] = false;
      flags.putIfAbsent('rejoined', () => 0.0);
    }
    final prog = (rm['prog'] as num?)?.toDouble();
    final aa = rm['a'] as double;
    rm['prog'] = (prog == null || rm['ww'] == true || aa > prog) ? aa : prog;
  } else {
    rm['out_n'] = ((rm['out_n'] as int?) ?? 0) + 1;
    if ((rm['out_n'] as int) >= _leftFixes && rm['left'] != true) {
      rm['left'] = true;
      flags['left'] = rm['off'];
    }
  }
  return flags;
}

void _heading(Map route, Map<String, dynamic> rm, double x, double y, double dt, double? speed, Map<String, dynamic> flags) {
  final on = rm['on'] == true;
  if (rm['lx'] == null) {
    rm['lx'] = x;
    rm['ly'] = y;
    rm['la'] = on ? rm['a'] : null;
    return;
  }
  final ex = x - (rm['lx'] as num).toDouble(), ey = y - (rm['ly'] as num).toDouble();
  final disp = math.sqrt(ex * ex + ey * ey);
  var moved = false;
  if (disp >= (speed != null ? _headMinM : _headMinMSpeedless)) {
    final v = speed ?? (dt > 0 ? disp / dt : 0.0);
    if (v >= _headMinMps) {
      rm['mx'] = ex / disp;
      rm['my'] = ey / disp;
      moved = true;
    }
  }
  final la = (rm['la'] as num?)?.toDouble();
  rm['moved'] = moved;
  if (moved) {
    rm['lx'] = x;
    rm['ly'] = y;
    rm['la'] = on ? rm['a'] : null;
  }
  if (!on || rm['mx'] == null || !(moved || rm['jump'] == true || rm['pon'] != true)) return;
  final i = rm['seg'] as int;
  final xy = route['xy'] as List;
  final pa = xy[i] as List, pb = xy[i + 1] as List;
  final sx = (pb[0] as double) - (pa[0] as double), sy = (pb[1] as double) - (pa[1] as double);
  final sl = math.sqrt(sx * sx + sy * sy);
  if (sl <= 0) return;
  final cos = ((rm['mx'] as double) * sx + (rm['my'] as double) * sy) / sl;
  final cand = cos >= 0.5 ? 'fwd' : (cos <= -0.5 ? 'back' : 'cross');
  if (moved) rm['hlast'] = cand;
  final aa = rm['a'] as double;
  if (cand == 'back' && moved && la != null && aa < la) {
    rm['back_m'] = ((rm['back_m'] as num?) ?? 0).toDouble() + (la - aa);
  }
  if (rm['jump'] == true || rm['pon'] != true || cand == rm['head']) {
    rm['head'] = cand;
    rm['hc'] = null;
    rm['hc_n'] = 0;
  } else if (cand == rm['hc']) {
    rm['hc_n'] = ((rm['hc_n'] as int?) ?? 0) + 1;
    if ((rm['hc_n'] as int) >= 2) {
      rm['head'] = cand;
      rm['hc'] = null;
      rm['hc_n'] = 0;
    }
  } else {
    rm['hc'] = cand;
    rm['hc_n'] = 1;
  }
  if (rm['head'] == 'fwd') {
    rm['back_m'] = 0.0;
    if (rm['ww'] == true) {
      rm['ww'] = false;
      flags['ww_end'] = true;
    }
  } else if (rm['head'] == 'back' && rm['ww'] != true && ((rm['back_m'] as num?) ?? 0) >= kRouteWrongWayM) {
    rm['ww'] = true;
    flags['ww_start'] = rm['back_m'];
  }
}
