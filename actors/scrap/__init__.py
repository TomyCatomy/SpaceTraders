"""
ScrapShip: sell a ship for good (`POST /my/ships/{ship}/scrap`, at a shipyard).

`ScrapShipState(ship)` (kind `scrap_ship`): read the ship; sell what is in its hold where possible (`SellCargo`
with `route`; a failed sale does not stop the scrapping); fly to the nearest waypoint of its system with a
shipyard and dock; read the quote; scrap; then record the income (ledger kind SCRAP), drop the ship from the cache
and from the dispatcher's scan and holds. Its lease goes when the actor ends.

Crash safety: the POST is not repeatable, so after a failed or lost one `reconcile` reads the ship: gone (404)
means it was scrapped, and the income is recorded from the quote; the ledger key is per ship, so never twice.
"""
from actors.scrap.actor import ScrapShip
from actors.scrap.state import NoShipyard, ScrapPhase, ScrapShipState

__all__ = ["NoShipyard", "ScrapPhase", "ScrapShip", "ScrapShipState"]
