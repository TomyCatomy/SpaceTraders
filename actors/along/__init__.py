"""
Trading along a trip (design below). TravelTo with `trade` calls `RouteStop` (kind `route_stop`) at each market it
visits anyway, before the next hop and at the destination; no detours.

- Stops: the current waypoint and those of the hops ahead (`legs.py`); room per leg is the hold less the cargo aboard
  that is not ours, less FUEL carried (with what is bought at the leg's end), less lots riding it.
- Plan (`plan.py`, pure): any good bought at one stop and sold at a later one, prices at most PRICE_MAX_AGE old moved
  by our trades and other ships' plans (actors/trade impact), in batches of at most `tradeVolume` priced by
  `trade_units`; greedily the best batch fitting every leg it rides, ranked by profit per unit and per unit per leg
  (the better of both). A stop is traded at only if it adds at least the HQ setting `min_stop_profit`
  (`stops.py`).
- Steps: dock, read the market fresh, sell what is due, ask the budget (a TRADE claim; unfunded: keep flying), buy one
  batch, plan the rest again. Only unbought deals are ever dropped. Nothing but what was bought here is sold; FUEL
  never. A failed stop never fails the trip.
"""
from actors.along.actor import RouteStop
from actors.along.plan import PRICE_MAX_AGE, Deal, plan_deals
from actors.along.state import RouteStopState, StopPhase
from actors.along.stops import worthwhile

__all__ = ["PRICE_MAX_AGE", "Deal", "RouteStop", "RouteStopState", "StopPhase", "plan_deals", "worthwhile"]
