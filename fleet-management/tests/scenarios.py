"""SCENARIO CATALOG for the stop / driver rules (Part 5).

Every scenario is a replayable, NOISY GPS trace (gps_sim.Track: Gaussian
position noise, jittered ~5 s cadence, noisy device speed, reported accuracy)
plus the decisions we expect. `run()` pushes the trace through the REAL server
pipeline — gps_filter.filter_fixes (the gate) then stop_progress.step /
finalize — exactly what progress_runtime does with an ingested batch. The same
traces are exported to shared/dart/test/vectors.json (section "pipeline") so the
driver app's GpsGate + stepProgress must decide identically.

  python tests/scenarios.py            # table: id, expected, got, PASS/FAIL
  python tests/scenarios.py --before   # also run the rule on origin/main (before Part 5)

Scenario ids are stable — docs/algorithms-report.md refers to them.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import gps_filter as gf  # noqa: E402
import gps_sim as g  # noqa: E402
import route_match as rmatch  # noqa: E402
import stop_progress as sp  # noqa: E402

T0 = datetime(2026, 11, 24, 6, 30, tzinfo=timezone.utc)
A = (30.0444, 31.2357)  # anywhere; geometry is relative
V, P, S = "visited", "passed", "skipped"


def o(n, e, base=A):
    return g.offset(base, n, e)


LINE3 = [o(0, 0), o(0, 1500), o(0, 3000)]
LINE4 = [o(0, 0), o(0, 1500), o(0, 3000), o(0, 4500)]
APPROACH = o(0, -500)


def arrive_all(stops, kmh=35, dwell=45):
    ops = []
    for s in stops:
        ops += [("drive", s, kmh), ("dwell", dwell)]
    return ops


# Each scenario: id, group, title, stops, ops (first item = start point),
# expect (status per stop), and optional: cfg, seed, sigma, cadence,
# how {stop index: how}, conf {stop index: confidence}, forbid [decision types],
# require [decision types], post (callable on the Track after building).
SCENARIOS = [
    # ── A. Where the bus stops relative to the pin ──────────────────────────
    dict(id="A1", group="Stop geometry", title="Stops right at the pin, 45 s",
         stops=LINE3, ops=[APPROACH] + arrive_all(LINE3), expect=[V, V, V], conf={1: "high"}),
    dict(id="A2", group="Stop geometry", title="Other side of a divided road (45 m across), waits 60 s",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(45, 1490), 40), ("dwell", 60),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], how={1: "stood"}),
    dict(id="A3", group="Stop geometry", title="Stops 40 m BEFORE the pin, 40 s",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1460), 40), ("dwell", 40),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V]),
    dict(id="A4", group="Stop geometry", title="Stops 40 m AFTER the pin, 40 s",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1540), 40), ("dwell", 40),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V]),
    dict(id="A5", group="Stop geometry", title="Misplaced pin (MSA, 174 m off the road): bus waits 4 min beside it",
         stops=[LINE3[0], o(174, 1500), LINE3[2]],
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell", 240),
              ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], how={1: "near"}, conf={1: "low"},
         # On the route the bus stood AT the stop's place (the pin is off the road):
         # a normal arrival, confidence capped at medium because the pin is flagged.
         road=LINE3, how_route={1: "stood"}, conf_route={1: "medium"}),
    dict(id="A6", group="Stop geometry", title="Misplaced pin 174 m off the road: bus drives by without waiting",
         stops=[LINE3[0], o(174, 1500), LINE3[2]],
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, (S, P), V],
         road=LINE3),
    dict(id="A7", group="Stop geometry", title="Quick pickup: stands still only ~10 s at the pin",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell", 10),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], how={1: "stood"}),

    # ── B. Passing without stopping / skipping ──────────────────────────────
    dict(id="B1", group="Passing / skipping", title="Drives straight through stop 2 at 40 km/h",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, P, V]),
    dict(id="B2", group="Passing / skipping", title="Skips stop 2 entirely (other street, never within 150 m)",
         stops=[LINE3[0], o(900, 1500), LINE3[2]],
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[2], 50), ("dwell", 45)], expect=[V, S, V]),
    dict(id="B3", group="Passing / skipping", title="Slow traffic: crawls past stop 2 at 5 km/h without stopping",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1350), 40),
                           ("drive", o(0, 1650), 5), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, P, V], seed=3, sigma=10),
    dict(id="B4", group="Passing / skipping", title="Stop-and-go jam past stop 2 (brake every 40 m, one-fix halts)",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1300), 40),
                           ("stop_and_go", o(0, 1700), 6, 40.0, 1), ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, P, V], seed=4, sigma=8),
    dict(id="B5", group="Passing / skipping", title="Red light 100 m before stop 2 (outside the radius), 40 s, then drives through",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1400), 40), ("dwell", 40),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, P, V], seed=5, sigma=8),
    dict(id="B6", group="Passing / skipping", title="Red light right at stop 2 (inside the radius), 25 s",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1470), 40), ("dwell", 25),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], how={1: "stood"}, seed=5, sigma=8),
    dict(id="B7", group="Passing / skipping", title="Flyover directly above stop 2 at 60 km/h",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[2], 60), ("dwell", 45)],
         expect=[V, P, V], seed=6),
    dict(id="B8", group="Passing / skipping", title="Parallel road 80 m away; bus pauses 30 s there (not at the stop)",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(80, 1300), 40), ("drive", o(80, 1500), 40),
                           ("dwell", 30), ("drive", o(80, 1700), 40), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, P, V], seed=7, sigma=8),
    dict(id="B9", group="Passing / skipping", title="Speeding: 110 km/h through two city stops",
         stops=LINE4, ops=[APPROACH, ("drive", LINE4[0], 35), ("dwell", 45), ("drive", LINE4[3], 110), ("dwell", 45)],
         expect=[V, P, P, V], seed=8, sigma=12),

    # ── C. Order and route shape ────────────────────────────────────────────
    dict(id="C1", group="Order / route shape", title="Detour around a block between stops",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 700), 40), ("drive", o(400, 700), 30),
                           ("drive", o(400, 1100), 30), ("drive", o(0, 1100), 30), ("drive", LINE3[1], 40), ("dwell", 45),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=9),
    dict(id="C2", group="Order / route shape", title="U-turn: passes stop 2, turns back 400 m later and stops at it",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1900), 40), ("drive", o(0, 1505), 30),
                           ("dwell", 40), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], require=["stop_upgraded"], seed=10),
    dict(id="C3", group="Order / route shape", title="Different order: stop 3 first, then back to stop 2, then on",
         stops=[o(0, 0), o(0, 1500), o(0, 2200), o(0, 4000)],
         ops=[APPROACH, ("drive", o(0, 0), 35), ("dwell", 45), ("drive", o(300, 1500), 40), ("drive", o(300, 2200), 40),
              ("drive", o(0, 2200), 30), ("dwell", 45), ("drive", o(0, 1500), 30), ("dwell", 45), ("drive", o(0, 4000), 40), ("dwell", 45)],
         expect=[V, V, V, V], seed=11),
    dict(id="C4", group="Order / route shape", title="Stops close together (45 m apart), bus stops at each",
         stops=[A, o(0, 45), o(0, 1500)], ops=[o(0, -400), ("drive", A, 30), ("dwell", 30), ("drive", o(0, 45), 10), ("dwell", 30),
                                              ("drive", o(0, 1500), 40), ("dwell", 30)], expect=[V, V, V], seed=6, sigma=10),
    dict(id="C5", group="Order / route shape", title="Loop route: last stop is back at the first stop's location",
         stops=[A, o(0, 1500), o(1500, 1500), o(1500, 0), o(0, -40)],
         ops=[A, ("dwell", 40), ("drive", o(0, 1500), 40), ("dwell", 40), ("drive", o(1500, 1500), 40), ("dwell", 40),
              ("drive", o(1500, 0), 40), ("dwell", 40), ("drive", o(0, -40), 30), ("dwell", 40)], expect=[V, V, V, V, V], seed=12, sigma=8),
    dict(id="C6", group="Order / route shape", title="Wrong route: driver takes a road 1 km away from every stop",
         stops=LINE3, ops=[o(1000, -500), ("drive", o(1000, 3500), 40), ("dwell", 30)], expect=[S, S, S], seed=13),
    dict(id="C7", group="Order / route shape", title="Doubling back: overshoots to near stop 3, comes back for stop 2",
         stops=[A, o(700, 1500), o(0, 3000)], ops=[A, ("dwell", 30), ("drive", o(0, 2600), 50), ("drive", o(700, 1500), 40), ("dwell", 40),
                                                   ("drive", o(0, 3000), 40), ("dwell", 30)], expect=[V, V, V], seed=10),

    # ── D. Starting and ending ──────────────────────────────────────────────
    dict(id="D1", group="Start / end", title="Starts the trip 5 km before stop 1",
         stops=LINE3, ops=[o(0, -5000)] + arrive_all(LINE3, kmh=50), expect=[V, V, V], seed=14),
    dict(id="D2", group="Start / end", title="Starts the trip already past stop 1",
         stops=LINE3, ops=[o(400, 700), ("drive", LINE3[1], 40), ("dwell", 30), ("drive", LINE3[2], 40), ("dwell", 30)],
         expect=[S, V, V], seed=9),
    dict(id="D3", group="Start / end", title="Parked at the depot 15 min (depot is not a stop), then drives the route",
         stops=LINE3, ops=[o(-800, -800), ("dwell", 900), ("drive", APPROACH, 30)] + arrive_all(LINE3), expect=[V, V, V], seed=15, sigma=12),
    dict(id="D4", group="Start / end", title="Depot IS stop 1: waits there 15 min with GPS drift",
         stops=LINE3, ops=[LINE3[0], ("dwell", 900), ("drive", LINE3[1], 40), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, V, V], seed=16, sigma=20),
    dict(id="D5", group="Start / end", title="Ends the trip early, after stop 2 of 4 (unreached stops -> skipped at end)",
         stops=LINE4, ops=[APPROACH, ("drive", LINE4[0], 35), ("dwell", 45), ("drive", LINE4[1], 40), ("dwell", 45),
                           ("drive", o(0, 1800), 30)], expect=[V, V, S, S], seed=17),
    dict(id="D6", group="Start / end", title="Forgets to end: parked at the last stop for an hour",
         stops=LINE3, ops=[APPROACH] + arrive_all(LINE3)[:-1] + [("dwell", 3600)], expect=[V, V, V], seed=18, sigma=15),

    # ── E. GPS quality ──────────────────────────────────────────────────────
    dict(id="E1", group="GPS quality", title="Tunnel: no GPS for 3 min while passing stop 2, then back",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1000), 40), ("gap", 180, o(0, 2300)),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, S, V], seed=19),
    dict(id="E2", group="GPS quality", title="GPS lost 10 min, reappears at stop 5 (jump)",
         stops=[o(0, i * 1500) for i in range(6)],
         ops=[APPROACH, ("drive", A, 35), ("dwell", 40), ("drive", o(0, 600), 35), ("gap", 600, o(0, 5970)), ("drive", o(0, 6000), 10),
              ("dwell", 40), ("drive", o(0, 7500), 40), ("dwell", 40)], expect=[V, S, S, S, V, V], require=["gps_gap_jump"], seed=31, sigma=8),
    dict(id="E3", group="GPS quality", title="Drift while parked 5 min at stop 1 (sigma 25 m)",
         stops=[A, o(0, 2000)], ops=[o(0, -300), ("drive", A, 30), ("dwell", 300), ("drive", o(0, 2000), 40), ("dwell", 30)],
         expect=[V, V], seed=7, sigma=25),
    dict(id="E4", group="GPS quality", title="Low-accuracy fixes (900 m) land on stop 2 — filtered out",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 600), 40), ("spike", 0, 900.0),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, P, V], seed=20),
    dict(id="E5", group="GPS quality", title="Multipath spike 3 km away mid-leg — rejected, no false jump",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 700), 40), ("spike", 3000),
                           ("drive", LINE3[1], 40), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=21),
    dict(id="E6", group="GPS quality", title="Stuck/cached fix inside stop 2's radius while the bus keeps driving at 50",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1480), 50),
                           ("cached_repeat", 8, o(0, 2100), 50), ("drive", LINE3[2], 50), ("dwell", 45)], expect=[V, P, V], seed=22, sigma=6),
    dict(id="E7", group="GPS quality", title="Phone never reports speed: waits 40 s at each stop",
         stops=LINE3, ops=[APPROACH] + arrive_all(LINE3, dwell=40), post="speedless", expect=[V, V, V], how={1: "dwell"}, seed=23),
    dict(id="E8", group="GPS quality", title="Phone in a pocket: poor accuracy (30-60 m), sigma 25 m",
         stops=LINE3, ops=[APPROACH] + arrive_all(LINE3, dwell=60), post=("accuracy", 30, 60), expect=[V, V, V], seed=24, sigma=25),

    # ── F. Driver behaviour between stops ───────────────────────────────────
    dict(id="F1", group="Driver behaviour", title="Unplanned fuel stop 6 min between stops 1 and 2",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(30, 750), 40), ("dwell", 360),
                           ("drive", LINE3[1], 40), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=25),
    dict(id="F2", group="Driver behaviour", title="Breakdown 25 min 300 m before stop 2 (outside every radius)",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1200), 40), ("dwell", 1500),
                           ("drive", LINE3[1], 30), ("dwell", 45), ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=26),
    dict(id="F3", group="Driver behaviour", title="Waits far too long at stop 2 (15 min)",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell", 900),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=27, sigma=15),
    dict(id="F4", group="Driver behaviour", title="Driver gets out at stop 2, phone walks around 15 m for 3 min",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell", 20), ("wander", 180, 15.0),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], seed=28, sigma=8),
    dict(id="F5", group="Driver behaviour", title="Phone reports a bogus ~1.5 m/s speed while parked 90 s at stop 2",
         stops=LINE3, ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell_speed", 90, 1.5),
                           ("drive", LINE3[2], 40), ("dwell", 45)], expect=[V, V, V], how={1: "long"}, seed=29, sigma=5),

    # -- G. Route-aware (need the route line; run in route mode only) ---------
    # "2D" for these = the same rule without the route line.
    dict(id="G1", group="Route-aware", title="Overlapping sections: one road driven twice; red light at a 2nd-pass stop on the 1st pass",
         road=[o(0, 0), o(0, 2000), o(600, 2000), o(600, 0), o(0, 0), o(0, 3000)],
         stops=[o(0, 0), o(0, 1000), o(600, 1000), o(0, 1600), o(0, 3000)],
         ops=[o(0, -300), ("drive", o(0, 0), 30), ("dwell", 40), ("drive", o(0, 1000), 40), ("dwell", 40),
              ("drive", o(0, 1600), 40), ("dwell", 35), ("drive", o(0, 2000), 40), ("drive", o(600, 2000), 40),
              ("drive", o(600, 1000), 40), ("dwell", 40), ("drive", o(600, 0), 40), ("drive", o(0, 0), 40),
              ("drive", o(0, 1600), 40), ("dwell", 40), ("drive", o(0, 3000), 40), ("dwell", 40)],
         expect=[V, V, V, V, V], arrivals=[0, 1, 2, 3, 4], forbid=["stop_upgraded"], route_only=True, seed=41, sigma=8),
    dict(id="G2", group="Route-aware", title="Figure of eight: drives through stop 2 at the crossing, later waits at the crossing",
         road=[o(0, 0), o(1000, 1000), o(1000, 0), o(0, 1000)],
         stops=[o(0, 0), o(489, 489), o(1000, 500), o(300, 700), o(0, 1000)],
         ops=[o(-200, -200), ("drive", o(0, 0), 30), ("dwell", 40), ("drive", o(1000, 1000), 40),
              ("drive", o(1000, 500), 40), ("dwell", 40), ("drive", o(1000, 0), 40), ("drive", o(500, 500), 40),
              ("dwell", 40), ("drive", o(300, 700), 40), ("dwell", 40), ("drive", o(0, 1000), 40), ("dwell", 40)],
         expect=[V, P, V, V, V], forbid=["stop_upgraded"], route_only=True, seed=42, sigma=8),
    dict(id="G3", group="Route-aware", title="Flyover crossing right above stop 2: stuck 30 s on it in a jam",
         road=LINE3, stops=LINE3,
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 500), 40), ("drive", o(800, 500), 40),
              ("drive", o(800, 1500), 40), ("drive", o(5, 1500), 40), ("dwell", 30), ("drive", o(-800, 1500), 40),
              ("drive", o(-800, 2200), 40), ("drive", o(0, 2200), 40), ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, P, V], require=["stop_arrival_blocked", "route_left"], route_only=True, seed=43, sigma=8),
    dict(id="G4", group="Route-aware", title="Wrong way: drives the whole route backwards, stopping at every stop",
         road=LINE3, stops=LINE3,
         ops=[o(0, 3400), ("drive", LINE3[2], 35), ("dwell", 40), ("drive", LINE3[1], 40), ("dwell", 40),
              ("drive", LINE3[0], 40), ("dwell", 40)],
         expect=[P, P, P], require=["route_wrong_way", "stop_arrival_blocked"], route_only=True, seed=44, sigma=8),
    dict(id="G5", group="Route-aware", title="Parallel road 85 m from the route: waits 75 s beside stop 2 there",
         road=LINE3, stops=LINE3,
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1000), 40), ("drive", o(85, 1100), 30),
              ("drive", o(85, 1500), 40), ("dwell", 75), ("drive", o(85, 1900), 40), ("drive", o(0, 2000), 30),
              ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, P, V], route_only=True, seed=45, sigma=6),
    dict(id="G6", group="Route-aware", title="U-turn mid-route: out and back on one road, stops facing each other",
         road=[o(0, 0), o(0, 2500), o(30, 2500), o(30, 0)],
         stops=[o(0, 0), o(-10, 1500), o(40, 1460), o(40, 0)],
         ops=[o(0, -300), ("drive", o(0, 0), 30), ("dwell", 40), ("drive", o(0, 1500), 40), ("dwell", 40),
              ("drive", o(0, 2500), 40), ("drive", o(30, 2500), 15), ("drive", o(30, 1460), 40), ("dwell", 40),
              ("drive", o(30, 0), 40), ("dwell", 40)],
         expect=[V, V, V, V], arrivals=[0, 1, 2, 3], forbid=["stop_upgraded"], route_only=True, seed=46, sigma=8),
    # 1 Dec 2026 (test55): the route line ends at the last stop; the bus went
    # round the block, came back across the line, parked beside the stop for
    # minutes, then drove off sideways. Was held back as "crossing" for good.
    dict(id="G7", group="Route-aware", title="Last stop: loops round, parks beside the stop across the line 3 min, leaves sideways",
         road=LINE3, stops=[LINE3[0], LINE3[1], o(15, 3000)],
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", LINE3[1], 40), ("dwell", 45),
              ("drive", o(0, 2880), 40), ("drive", o(180, 2880), 25), ("drive", o(180, 3010), 20),
              ("drive", o(25, 3010), 20), ("dwell", 180), ("drive", o(220, 3010), 25)],
         expect=[V, V, V], route_only=True, guard=True, seed=47, sigma=5),
    # A bay beside a mid-route stop: the bus drives the route into the stop,
    # overshoots it a little, pulls back across the line into the bay, waits,
    # leaves sideways. A guard: the route rule must not refuse it.
    dict(id="G8", group="Route-aware", title="Bay beside stop 2: overshoots along the route, pulls back across into the bay, leaves sideways",
         road=LINE3, stops=LINE3,
         ops=[APPROACH, ("drive", LINE3[0], 35), ("dwell", 45), ("drive", o(0, 1490), 40), ("drive", o(0, 1525), 15),
              ("drive", o(25, 1515), 8), ("drive", o(22, 1500), 6), ("dwell", 60), ("drive", o(200, 1500), 25),
              ("drive", o(200, 2100), 40), ("drive", o(0, 2200), 30), ("drive", LINE3[2], 40), ("dwell", 45)],
         expect=[V, V, V], route_only=True, guard=True, seed=48, sigma=5),
]


def build(sc):
    tr = g.Track(sc["ops"][0], T0, seed=sc.get("seed", 1), sigma_m=sc.get("sigma", 12.0), cadence_s=sc.get("cadence", 5.0))
    for op in sc["ops"][1:]:
        getattr(tr, op[0])(*op[1:])
    post = sc.get("post")
    if post:
        post = post if isinstance(post, tuple) else (post,)
        getattr(tr, post[0])(*post[1:])
    return g.stops_from(sc["stops"]), tr.fixes


def route_for(sc, stops, cfg):
    """The route line of a scenario (its `road`, else straight through the stops)."""
    pts = sc.get("road") or sc["stops"]
    return rmatch.prepare([[q[1], q[0]] for q in pts], stops, far_m=cfg["arrive_radius_m"])


def run(sc, rule=sp, built=None, route_mode=False):
    """The server pipeline: gate (gps_filter) -> shared progression (with the
    route line when route_mode)."""
    stops, fixes = built or build(sc)
    accepted, _ = gf.filter_fixes(fixes)
    cfg = rule.config(sc.get("cfg"))
    route = route_for(sc, stops, cfg) if route_mode else None
    st = rule.new_state()
    decisions = []
    for f in accepted:
        st, ds = rule.step(st, stops, f, cfg, route) if route_mode else rule.step(st, stops, f, cfg)
        decisions += ds
    st, ds = rule.finalize(st, stops, fixes[-1]["recorded_at"], cfg)
    decisions += ds
    statuses = [st["stops"].get(s["id"], {}).get("status") for s in stops]
    return {"stops": stops, "fixes": fixes, "accepted": accepted, "decisions": decisions, "state": st, "statuses": statuses,
            "route": route, "route_mode": route_mode}


def check(sc, r):
    """List of failure strings (empty = PASS). In route mode the `*_route`
    expectations override the plain ones (documented per scenario)."""
    bad = []
    rmode = r.get("route_mode")
    expect = sc.get("expect_route", sc["expect"]) if rmode else sc["expect"]
    if len(r["statuses"]) != len(expect) or any(
            got not in (want if isinstance(want, tuple) else (want,)) for got, want in zip(r["statuses"], expect)):
        bad.append(f"statuses {r['statuses']} != {expect}")
    arr = {d.get("stop_id"): d for d in r["decisions"] if d["type"] == "stop_arrived"}
    if sc.get("arrivals") is not None:
        idx = {s["id"]: i for i, s in enumerate(r["stops"])}
        got = [idx[d["stop_id"]] for d in r["decisions"] if d["type"] == "stop_arrived"]
        if got != sc["arrivals"]:
            bad.append(f"arrival order {got} != {sc['arrivals']}")
    hows = (sc.get("how_route") or sc.get("how")) if rmode else sc.get("how")
    confs = (sc.get("conf_route") or sc.get("conf")) if rmode else sc.get("conf")
    for i, how in (hows or {}).items():
        got = (arr.get(r["stops"][i]["id"]) or {}).get("payload", {}).get("how")
        if got != how:
            bad.append(f"stop {i + 1} how={got} != {how}")
    for i, conf in (confs or {}).items():
        got = r["state"]["stops"].get(r["stops"][i]["id"], {}).get("confidence")  # final (at departure)
        if got != conf:
            bad.append(f"stop {i + 1} confidence={got} != {conf}")
    types = {d["type"] for d in r["decisions"]}
    for t in sc.get("require") or []:
        if t not in types:
            bad.append(f"missing decision {t}")
    for t in sc.get("forbid") or []:
        if t in types:
            bad.append(f"unexpected decision {t}")
    return bad


def load_before():
    """stop_progress.py as it is on origin/main (before Part 5), for before/after."""
    import importlib.util
    import subprocess
    import tempfile
    src = subprocess.run(["git", "show", "origin/main:fleet-management/stop_progress.py"], capture_output=True, text=True,
                         cwd=os.path.dirname(HERE), check=True).stdout
    path = os.path.join(tempfile.mkdtemp(), "stop_progress_before.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location("stop_progress_before", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def legacy_scenarios():
    return [sc for sc in SCENARIOS if not sc.get("route_only")]


def robustness(seeds: int, rule=sp, route_mode=False):
    """Pass rate of every scenario over `seeds` different noise seeds."""
    rows = []
    for sc in (SCENARIOS if route_mode else legacy_scenarios()):
        ok = 0
        fails = []
        for seed in range(1, seeds + 1):
            v = dict(sc, seed=1000 + seed)
            bad = check(v, run(v, rule, route_mode=route_mode))
            ok += not bad
            if bad and len(fails) < 2:
                fails.append(f"seed {1000 + seed}: {bad[0]}")
        rows.append((sc["id"], ok, seeds, fails))
    return rows


def main():
    route_mode = "--route" in sys.argv
    if "--seeds" in sys.argv:
        n = int(sys.argv[sys.argv.index("--seeds") + 1])
        rule = load_before() if "--before" in sys.argv else sp
        for sid, ok, tot, fails in robustness(n, rule, route_mode):
            print(f"{sid:<3} {ok}/{tot}" + ("" if not fails else "  " + " | ".join(fails)))
        return 0
    before = load_before() if "--before" in sys.argv else None
    fails = 0
    cat = SCENARIOS if route_mode else legacy_scenarios()
    for sc in cat:
        built = build(sc)
        r = run(sc, sp, built, route_mode)
        bad = check(sc, r)
        fails += bool(bad)
        line = f"{sc['id']:<3} {'PASS' if not bad else 'FAIL'}  {sc['title'][:70]:<70} got={r['statuses']}"
        if route_mode:  # the same rule WITHOUT the route line
            rb = run(sc, sp, built, False)
            wrong = check(dict(sc, how=None, conf=None, require=None), rb)
            line += f"  2D={rb['statuses']}" + (f" (wrong: {wrong[0]})" if wrong else "")
        elif before is not None:
            rb = run(sc, before, built)
            line += f"  before={rb['statuses']}{'' if not check(dict(sc, how=None, conf=None, require=None), rb) else ' (wrong)'}"
        print(line + ("" if not bad else "  <- " + "; ".join(bad)))
    print(f"{len(cat) - fails}/{len(cat)} scenarios pass" + (" (route mode)" if route_mode else ""))
    return fails


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
