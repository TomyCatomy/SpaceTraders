"""
SellCargo: sell what a ship carries, each good where it is known to pay best, inside the ship's system.

`SellCargoState` (kind `sell_cargo`): `ship`, `keep` (goods never sold; FUEL by default, it feeds trips).
1. Read the ship (fresh). At the first read, plan from the cache (`CacheReader.best_sale`, any age, else a market
   known to trade the good: imports first): one market per good aboard. A good with no known buyer stays aboard
   (`kept`). Without a cache nothing is known, and everything stays aboard.
2. Market by market (in the plan's order): travel there and dock (`TravelTo`), read the ship again (the trip may burn
   FUEL from the hold), read the market fresh (prices and `tradeVolume` need a ship there), then sell each of its goods
   in transactions of at most `tradeVolume`. A good the market turns out not to trade stays aboard (`kept`).
With `min_price` (good -> the least a unit may fetch) the market is read again before every transaction of those goods,
and a good priced under it stays aboard (`kept`).
DONE when every planned good is sold or kept. Reports `sold` (good -> units) and `earned`.
With `markets` only those markets are planned (a sell-here extraction site's extractors: actors/extraction), and with
`jettison_unsold` goods none of them is known to buy are jettisoned instead of kept.

With `route=True` the plan is a sale route instead (`planning.py`, `route.py`: `plan_sales`): up to 3 markets out of
the 6 best candidates, ordered to maximise revenue minus trip time (at `time_value`) and fuel, with prices moved by our
ledger sales since each read and by the other running sellers' and traders' plans (actors/trade impact, against
herding); markets only listed as buying a good count at a token price. With `jettison_unsold` goods no market is known
to buy are jettisoned first (phase JETTISON) instead of kept.

Used as a CyclicalActor's `terminate` part by the suppliers (actors/contract_plan.py): a ship that gets no more work
from a supplier sells what is left aboard.

Crash safety: decisions come from the cargo as last read and the plan fixed at the first read; after a failed or lost
sale reconcile reads the ship again, so a sale applied unseen shows as cargo and is not repeated.
"""
from actors.sell.actor import SellCargo
from actors.sell.plan import SellCargoState

__all__ = [
    "SellCargo", "SellCargoState",
]
