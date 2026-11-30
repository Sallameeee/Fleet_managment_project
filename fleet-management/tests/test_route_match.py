"""Route matching (route_match.py): projection onto the route line, stop
placement on roads driven twice, data-quality flags, wrong way, off route."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gps_sim as g  # noqa: E402
import route_match as rm  # noqa: E402
import stop_progress as sp  # noqa: E402

A = (30.0444, 31.2357)


def o(n, e):
    return g.offset(A, n, e)


def line(*pts):
    return [[p[1], p[0]] for p in pts]


def stops(*pts):
    return g.stops_from(list(pts))


class Prepare(unittest.TestCase):
    def test_along_and_offset(self):
        r = rm.prepare(line(o(0, 0), o(0, 1000), o(1000, 1000)), stops(o(0, 0), o(20, 500), o(1000, 1000)))
        self.assertTrue(r["ok"])
        self.assertEqual(r["quality"], "good")
        self.assertAlmostEqual(r["length_m"], 2000, delta=3)
        self.assertAlmostEqual(r["stops"]["s2"]["along"], 500, delta=2)
        self.assertAlmostEqual(r["stops"]["s2"]["offset"], 20, delta=1)

    def test_far_pin_is_flagged_but_usable(self):
        r = rm.prepare(line(o(0, 0), o(0, 3000)), stops(o(0, 0), o(174, 1500), o(0, 3000)), far_m=60)
        self.assertTrue(r["ok"])
        self.assertEqual(r["quality"], "fair")
        self.assertTrue(r["stops"]["s2"]["far"])
        self.assertEqual([i["code"] for i in r["issues"]], ["stop_far"])
        txt = rm.stop_far_text(r["stops"]["s2"]["offset"])
        self.assertEqual(txt["ar"], "موقع المحطة بعيد عن المسار بمقدار 174 مترًا.")
        self.assertEqual(txt["en"], "The stop pin is 174 m from the route line.")

    def test_stop_on_a_road_driven_twice_goes_on_its_own_pass(self):
        # Out east, loop north and back west, then east again over the same road.
        road = line(o(0, 0), o(0, 2000), o(600, 2000), o(600, 0), o(0, 0), o(0, 3000))
        r = rm.prepare(road, stops(o(0, 0), o(0, 1000), o(600, 1000), o(0, 1600), o(0, 3000)))
        self.assertTrue(r["ok"])
        self.assertLess(r["stops"]["s2"]["along"], 2000)          # first pass
        self.assertGreater(r["stops"]["s4"]["along"], 5200)       # second pass, not 1600
        alongs = [r["stops"][f"s{i}"]["along"] for i in range(1, 6)]
        self.assertEqual(alongs, sorted(alongs))

    def test_missing_and_poor_geometry_fall_back(self):
        self.assertEqual(rm.prepare(None, stops(o(0, 0)))["quality"], "missing")
        self.assertEqual(rm.prepare([[31.0, 30.0]], stops(o(0, 0)))["quality"], "missing")
        short = rm.prepare(line(o(0, 0), o(0, 50)), stops(o(0, 0), o(0, 50)))
        self.assertEqual(short["quality"], "poor")
        self.assertFalse(short["ok"])
        off = rm.prepare(line(o(0, 0), o(0, 3000)), stops(o(0, 0), o(900, 1500), o(0, 3000)))
        self.assertEqual(off["quality"], "poor")  # the line does not go near stop 2
        self.assertIn("stop_off_line", [i["code"] for i in off["issues"]])
        # A poor route is ignored by the stop rule: identical to no route at all.
        st1, st2 = sp.new_state(), sp.new_state()
        fix = {"lat": A[0], "lng": A[1], "recorded_at": "2026-11-24T06:00:00Z", "speed": 0.0}
        s = stops(o(0, 0), o(900, 1500), o(0, 3000))
        _, d1 = sp.step(st1, s, fix, sp.config(), off)
        _, d2 = sp.step(st2, s, fix, sp.config())
        self.assertEqual(d1, d2)
        self.assertNotIn("rm", st1)

    def test_geometry_formats(self):
        ls = {"type": "LineString", "coordinates": [[31.0, 30.0], [31.01, 30.0]]}
        self.assertEqual(rm.line_coords(ls), ls["coordinates"])
        self.assertEqual(rm.line_coords({"type": "Feature", "geometry": ls}), ls["coordinates"])
        self.assertIsNone(rm.line_coords({"type": "Point", "coordinates": [31, 30]}))
        self.assertIsNone(rm.line_coords(None))


class Matcher(unittest.TestCase):
    def setUp(self):
        self.r = rm.prepare(line(o(0, 0), o(0, 3000)), stops(o(0, 0), o(0, 3000)))

    def feed(self, pts, dt=5.0, speed=10.0, st=None):
        st = st or rm.new_state()
        flags = []
        for p in pts:
            flags.append(rm.update(self.r, st, p[0], p[1], dt, speed))
        return st, flags

    def test_follows_the_line_and_never_goes_backwards_on_noise(self):
        pts = [o((-1) ** i * 12, 50 * i) for i in range(30)]
        st, _ = self.feed(pts)
        self.assertTrue(st["on"])
        self.assertAlmostEqual(st["prog"], 50 * 29, delta=3)
        self.assertEqual(st["head"], "fwd")
        self.assertFalse(st["ww"])

    def test_wrong_way_is_detected_and_cleared(self):
        st, flags = self.feed([o(0, 3000 - 50 * i) for i in range(10)])
        self.assertTrue(st["ww"])
        self.assertTrue(any("ww_start" in f for f in flags))
        st, flags = self.feed([o(0, 2550 + 50 * i) for i in range(6)], st=st)
        self.assertFalse(st["ww"])
        self.assertTrue(any("ww_end" in f for f in flags))

    def test_off_route_and_back(self):
        pts = [o(0, 50 * i) for i in range(10)] + [o(300, 500 + 50 * i) for i in range(5)] + [o(0, 800 + 50 * i) for i in range(4)]
        st, flags = self.feed(pts)
        self.assertTrue(any("left" in f for f in flags))
        self.assertTrue(any("rejoined" in f for f in flags))
        self.assertTrue(st["on"])

    def test_standing_noise_does_not_change_heading(self):
        st, _ = self.feed([o(0, 50 * i) for i in range(8)])
        noisy = [o(((-1) ** i) * 15, 350 + ((-1) ** (i // 2)) * 15) for i in range(30)]
        st, _ = self.feed(noisy, speed=0.0, st=st)
        self.assertEqual(st["head"], "fwd")
        self.assertFalse(st["ww"])

    def test_crossing_is_classified(self):
        st, _ = self.feed([o(0, 50 * i) for i in range(4)])
        st, _ = self.feed([o(400 - 60 * i, 1500) for i in range(9)], st=st)
        self.assertEqual(st["head"], "cross")


if __name__ == "__main__":
    unittest.main()
