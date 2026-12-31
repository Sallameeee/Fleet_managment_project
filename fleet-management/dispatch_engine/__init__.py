"""The engine that gives each driver a full day.

    from dispatch_engine import plan_day, replan, look, candidates, check_plan, windows_for_day, InputError

    plan_day(day)                      -> DayPlan          the whole day
    replan(day, plan, change, now)     -> Change           only what differs after something happened
    look(day, plan)                    -> DayPlan          a day people made, with its numbers and what breaks a rule
    candidates(day, plan, trip_id)     -> dict             who can take one trip, and why the others cannot
    check_plan(day, plan)              -> dict             every rule again, by code the solver does not use
    windows_for_day(from, to, …)       -> list             the company's "7 PM to 10 AM" as windows of one plan day

`day` is a DayInput or its JSON (model.py), a plan is a DayPlan or its JSON (result.py).
No database, no web framework, no knowledge of any client in here."""

from .changes import Change, look, replan
from .engine import candidates, check_plan, plan_day
from .model import DayInput, InputError, Settings, Weights, windows_for_day
from .result import DayPlan

__all__ = ["plan_day", "replan", "look", "candidates", "check_plan", "windows_for_day", "DayInput", "DayPlan", "Change", "Settings", "Weights", "InputError"]
