"""What the engine is doing now, for the person who waits for it: the stage it is in, and the best plan it has so far.

It only reads. The same input gives the same plan whether anybody listens or not, and a listener that fails is not asked again.

    {"stage": "read" | "first" | "improve" | "outside" | "check",
     "trips", "drivers",                      what it was given
     "covered", "open", "vehicles", "km", "wait", "longest",     the best plan so far; vehicles = from outside, for the open trips, counted the quick way until "outside" counts them well
     "tried",                                 how many other ways to share the trips it has worked out
     "news": {"what": "covered" | "km" | "wait" | "same", "n"},     what got better since the last report
     "duties": [[driver, [[trip, start, end], …]], …]}"""

from __future__ import annotations

import time
from typing import Callable, Optional

EVERY_S = 2.0


class Progress:
    def __init__(self, send: Optional[Callable] = None):
        self.send, self.at, self.said, self.seen = send, -1e9, {}, None

    def stage(self, name: str, **more) -> None:
        self.said = {**self.said, "stage": name, **more}
        self._tell()

    def look(self, plan, tried: int, now: bool = False) -> None:
        """The best plan so far. Cheap when it is not yet time to say something."""
        if self.send is None or (not now and time.monotonic() - self.at < EVERY_S):
            return
        self.said["tried"] = tried
        if plan is not self.seen:
            self.seen = plan
            self._read(plan)
        else:
            self.said["news"] = {"what": "same", "n": 0}
        self._tell()

    def _read(self, p) -> None:
        from .external import quick_count
        b, was = p.b, self.said
        open_ = [i for i in p.open() if not b.trips[i].other]
        km, wait = sum(b.K[x][y] for c in p.chain for x, y in zip(c, c[1:])), sum(r.wait for r in p.runs if r)
        new = {"covered": sum(w is not None and not b.trips[i].other for i, w in enumerate(p.where)), "open": len(open_), "km": round(km), "wait": round(wait), "longest": round(max((r.length for r in p.runs if r), default=0)),
               "vehicles": quick_count(b.day, b.tr, [*(b.trips[i].id for i in open_), *b.outside]),
               "duties": [[s.driver.id, [[b.trips[i].id, int(t), int(t + b.busy[i])] for i, t in zip(p.chain[s.i], p.runs[s.i].starts)]] for s in b.slots if p.chain[s.i]]}
        gain = [(k, n) for k, n in (("covered", new["covered"] - was.get("covered", 0)), ("km", was.get("km", 0) - new["km"]), ("wait", was.get("wait", 0) - new["wait"])) if n > 0] if "covered" in was else []
        self.said = {**was, **new, "news": {"what": gain[0][0], "n": gain[0][1]} if gain else {"what": "same", "n": 0}}

    def _tell(self) -> None:
        self.at = time.monotonic()
        if self.send is None:
            return
        try:
            self.send(self.said)
        except Exception:                                    # nobody can be told: the plan matters more
            self.send = None
