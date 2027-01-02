"""The gate planner: which settings finish the jump gate soonest? Pure: it reads numbers and changes nothing.

`choose` simulates a small grid of settings on the measured `Rates` and returns the best one next to the forecast of
the current rule's settings, so both can be logged in shadow mode. `forecast` simulates one setting.
"""
from scripts.startup.planner.model import Forecast, LeaderRule, Plan, Settings, Situation
from scripts.startup.planner.search import choose, current_rule
from scripts.startup.planner.sim import forecast

__all__ = ["Forecast", "LeaderRule", "Plan", "Settings", "Situation", "choose", "current_rule", "forecast"]
