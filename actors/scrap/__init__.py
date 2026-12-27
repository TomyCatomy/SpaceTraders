"""
ScrapShip: sell a ship for good (`POST /my/ships/{ship}/scrap`, at a shipyard).

`ScrapShipState(ship)` (kind `scrap_ship`): read the ship; sell what is in its hold where possible (`SellCargo`
with `route`; a failed sale does not stop the scrapping); fly to the nearest waypoint of its system with a
shipyard (none there: to another system, see below) and dock; read the quote; scrap; then record the income (ledger
kind SCRAP), drop the ship from the cache and from the dispatcher's scan and holds. Its lease goes when the actor ends.

Another system (`search.py`): breadth first through built gates, fewest jumps, at most MAX_JUMPS (3). Waypoint lists
and gate connections are fetch sub-actors that accept cached answers of any age (they rarely change), so what the
cache knows costs no request; a gate seen under construction over a day ago is read again. A level's systems with a
cached shipyard are looked at first, and the first shipyard found is taken. The trip is TravelTo `allow_jump` with
`via` (the path's gates). None reachable: NoShipyard (permanent).

Crash safety: the POST is not repeatable, so after a failed or lost one `reconcile` reads the ship: gone (404)
means it was scrapped, and the income is recorded from the quote; the ledger key is per ship, so never twice.
"""
from actors.scrap.actor import ScrapShip
from actors.scrap.state import NoShipyard, ScrapPhase, ScrapShipState

__all__ = ["NoShipyard", "ScrapPhase", "ScrapShip", "ScrapShipState"]
