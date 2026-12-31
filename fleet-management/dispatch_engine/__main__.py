"""One job in a process of its own:  python -m dispatch_engine < job.json > answer.json

    {"op": "plan", "day", "progress"?}                  -> {"ok": true, "result": the plan}   progress: a file that says, every two seconds, how far it is
    {"op": "replan", "day", "plan", "change", "now_min"} -> {"ok": true, "result": the difference, with the whole new plan in "plan" and the new input in "day"}
    {"op": "look", "day", "plan"}                        -> {"ok": true, "result": the day people made, as a plan}
    bad input                                            -> {"ok": false, "errors": [{"where", "message"}]}

Planning keeps a processor busy for a minute or two. In a process of its own the server that
asked for it goes on answering everybody else, and the memory is given back at the end."""

from __future__ import annotations

import json
import os
import sys

from . import InputError, look, plan_day, replan


def _teller(path):
    """Writes each report over the one before. The reader finds a whole one or, for a moment, the last one."""
    if not path:
        return None

    def send(what: dict) -> None:
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(what, f, ensure_ascii=False)
        try:
            os.replace(path + ".new", path)
        except PermissionError:                              # Windows, while it is being read: the next one comes in two seconds
            pass
    return send


def answer(job: dict) -> dict:
    try:
        if job.get("op") == "plan":
            return {"ok": True, "result": plan_day(job["day"], _teller(job.get("progress"))).to_json()}
        if job.get("op") == "replan":
            c = replan(job["day"], job["plan"], job["change"], job.get("now_min"))
            return {"ok": True, "result": {**c.to_json(), "plan": c.plan.to_json(), "day": c.day.to_json()}}
        if job.get("op") == "look":
            return {"ok": True, "result": look(job["day"], job["plan"]).to_json()}
        return {"ok": False, "errors": [{"where": "op", "message": "must be 'plan', 'replan' or 'look'"}]}
    except InputError as e:
        return {"ok": False, "errors": e.errors}


if __name__ == "__main__":
    out = os.fdopen(os.dup(1), "wb")
    if hasattr(os, "nice"):
        os.nice(10)                                          # people first
    os.dup2(2, 1)                                            # anything a library prints must not end up inside the answer
    out.write(json.dumps(answer(json.loads(sys.stdin.buffer.read().decode("utf-8"))), ensure_ascii=False).encode("utf-8"))
    out.close()
