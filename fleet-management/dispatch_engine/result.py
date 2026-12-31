"""What comes out of the engine, as plain typed structures with JSON in and out.

Every sentence for people is a {"ar", "en"} pair."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .model import InputError


@dataclass
class PlannedTrip:
    trip: str
    start_min: int
    end_min: int
    drive_min: int = 0                # the empty drive before it
    empty_km: float = 0.0
    wait_min: int = 0                 # waiting before it
    spare_min: Optional[int] = None   # how late he can be on the trip before and still make this one; None = first trip
    locked: bool = False
    hand: bool = False                # a person chose this driver for it
    yesterday: bool = False           # he did it yesterday too
    why: dict = field(default_factory=dict)


@dataclass
class Duty:
    driver: str
    window: int                       # which of the driver's windows this is
    bus: Optional[str]
    trips: list
    start_min: int = 0                # first trip starts, or the moment he became free for a running duty
    end_min: int = 0                  # last trip ends
    length_min: int = 0               # with what he worked before this plan
    leave_home_min: Optional[int] = None    # None = not known, or already on the road
    back_home_min: Optional[int] = None
    leave_home_km: Optional[float] = None   # from the overnight place to the first trip, when both are known
    back_home_km: Optional[float] = None    # and from the last trip back to it
    empty_km: float = 0.0
    waiting_min: int = 0
    points: int = 0                   # trips, a far zone counts as two
    longest_stretch_min: int = 0      # the longest time without a real break
    breaks: list = field(default_factory=list)      # [[from, to], …]


@dataclass
class Uncovered:
    trip: str
    why: dict                         # the sentence
    reasons: dict                     # {code: how many drivers}
    suggestion: Optional[dict] = None # {"driver", "bus", "start_min", "delays": [{"trip", "minutes"}], "why"}
    hand: bool = False                # a person left it open


@dataclass
class ExternalVehicle:
    kind: str                         # "bus" | "car"
    trips: list                       # [{"trip", "start_min", "end_min"}]
    start_min: int = 0
    end_min: int = 0
    empty_km: float = 0.0


@dataclass
class DayPlan:
    ok: bool                          # the independent check found nothing wrong
    status: str                       # "ok" | "locks_break_rules" | "failed_check"
    summary: dict
    duties: list
    uncovered: list
    external: dict                    # {"buses", "cars", "at_least", "vehicles": [ExternalVehicle]}
    reserved: list = field(default_factory=list)    # trips of a reserved zone
    outside: list = field(default_factory=list)     # trips a person gave to someone outside
    idle: list = field(default_factory=list)        # [{"driver", "code", "ar", "en"}]
    warnings: list = field(default_factory=list)    # [{"code", "driver", "trips", "ar", "en"}]
    handoff: list = field(default_factory=list)     # for tomorrow's input: duties that go on after this plan
    trips: dict = field(default_factory=dict)       # trip -> {"duration_min", "earliest_start", "latest_start", "from", "to"}
    check: dict = field(default_factory=dict)
    solver: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return asdict(self)


def read_duties(plan: Any) -> list:
    """[(driver, window, [(trip, start)])] from a DayPlan or its JSON. Only these fields are needed."""
    if isinstance(plan, DayPlan):
        return [(d.driver, d.window, [(t.trip, t.start_min) for t in d.trips]) for d in plan.duties]
    out, bad = [], []
    rows = plan.get("duties") if isinstance(plan, dict) else None
    if not isinstance(rows, list):
        raise InputError([{"where": "plan.duties", "message": "is missing"}])
    for i, d in enumerate(rows):
        try:
            out.append((d["driver"], int(d.get("window", 0)), [(t["trip"], t["start_min"]) for t in d["trips"]]))
        except (KeyError, TypeError, ValueError) as e:
            bad.append({"where": f"plan.duties[{i}]", "message": f"needs driver and trips with trip and start_min ({type(e).__name__}: {e})"})
    if bad:
        raise InputError(bad)
    return out
