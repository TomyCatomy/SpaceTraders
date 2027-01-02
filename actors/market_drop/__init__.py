"""
SellAtMarket: the market drop-off. Fly a ship to one market and sell what it holds of `good` there, lot by lot.

`SellAtMarketState` (kind `market_drop`, a `DropOffState`, actors/supply): `ship`, `good`, `market` (a waypoint),
`max_units` (None: all it holds), `claim` (set when an extraction diversion carries the good: the diversion key its
operation learns the delivery by). It neither buys nor collects anything. Suppliers `Call` it at the end of the line
(the `supply_market` operation, actors/supply_market); extraction diversions run it before their own sale.

1. Read the ship (fresh). The first read fixes `floor`: the units of the good to leave aboard (held less `max_units`),
   so the cap comes from the cargo, never from a counter.
2. Not docked at the market: `Call(TravelState(dock=True))`, then read the ship again (the trip may burn FUEL).
3. Read the market fresh (prices and `tradeVolume` need a ship there), then sell lots of at most `tradeVolume` until
   the cargo is at the floor. `dropped` is the cargo's fall since the first read (not a counter), so a lot whose
   response was lost is still counted. Every lot is recorded in `lots` (units, price per unit, when): the market's
   price falls as it takes the good, and this is how the operation's effect on it is seen. `earned` is the credits
   received.

Crash safety: decisions come from the cargo as last read; after a failed or lost sale reconcile reads the ship again,
so a sale applied unseen shows as cargo and is not repeated. Its price never reached the cache, so unless a later sale
answers, the market is read once more (`unseen_sale`): a stale higher price would let supply_market's buyers buy past
its loss cap. Fails permanently (MarketDropError) when the market does
not trade the good.
"""
from actors.market_drop.actor import SellAtMarket
from actors.market_drop.state import MarketDropError, MarketDropPhase, SaleLot, SellAtMarketState

__all__ = ["MarketDropError", "MarketDropPhase", "SaleLot", "SellAtMarket", "SellAtMarketState"]
