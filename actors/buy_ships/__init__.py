"""
BuyShips: buy new ships, e.g. `order={"SHIP_MINING_DRONE": 2, "SHIP_LIGHT_HAULER": 2}`.

Buying needs one of our ships at the shipyard (the "presence" ship; prices and specs are also only shown while one is
there). `ship` names it; without one the actor picks an unleased ship of the system itself (`PICK`: the one that
reaches the first shipyard soonest, satellites first on a tie) and claims it from then on. It always claims
`BUY_SHIPS_LEASE`, so only one BuyShips runs at a time (two would count each other's ships).

1. SHIPS: list every ship, fresh. The first listing records which ships existed before the order (`before`).
2. The system (default: the presence ship's, else the agent's headquarters'), its shipyards
   (`FetchWaypoints(traits=SHIPYARD)`) and what each sells (`FetchShipyard`, one per step), with STATIC_MAX_AGE.
   Known prices (`prices_seen`: those reads, and with a SqlFetchCache `CacheReader.ship_prices`, at most
   `price_max_age` old) choose the shipyard per type: the cheapest known, else the nearest to the presence ship.
   With `shipyard` set, only that shipyard is read and every type is bought there (its system is the default
   `system`); a type it does not sell is skipped.
3. Types are bought in the order's order (its priority when the money runs out): travel the presence ship there
   (`Call(TravelState)`), read the shipyard fresh (price, and the specs of every type it sells), read the agent's
   credits fresh, then buy ONE ship per step and read the shipyard again (the price rises with each purchase).
   A type is skipped (`skipped`, with the reason) when its next ship would leave less than `credit_reserve`, would
   push `spent` above `max_total_price`, or is not sold in the system / at the shipyard. The actor ends DONE when
   every type is bought or skipped.

Crash safety. A purchase is not idempotent, so how many ships are still needed is never taken from a counter but from
the fleet: `_owned` counts the ships of each ordered type among the ships listed (and returned by purchases) that are
not in `before` (with `fleet_target`: among all ships, so `order` is the fleet size wanted). A ship's type comes from
the purchase response when we saw it, else from its spec signature (frame, reactor, engine, mounts, modules) matched
against the specs the shipyard showed (`signatures`; a type is only bought after its shipyard was read with specs).
After a failed or interrupted purchase, reconcile goes back to SHIPS: the re-listing shows a ship the server sold us
unseen, so it is counted and not bought again (its price in `spent` is then the last quote, marked `estimated`).
Ships bought meanwhile by someone else (another process, a human) count too if they match.

After each purchase the cache's ship list snapshot is invalidated (`SqlFetchCache.invalidate_list(SHIPS_LIST_KEY)`)
and a running dispatcher actor is nudged, so it lists the fleet again and can put the new ships to work at once.

Another system: with `allow_jump` the presence ship's trip to a shipyard in another system goes through the gates
(TravelTo `allow_jump`: our gate, one jump, on to the shipyard), e.g. `ship` = one ship sent ahead and `shipyard` in
the neighbour system; once ships of ours are there, a later order with `system` set picks one of them instead.

Handing over (`then`, handover.py; HQ `POST /ships/buy`): what each ship bought is for (a job, a hold, a running
pool or extraction; one entry for all or one per ship in purchase order). The purchase step records the ship and
claims its lease in the same commit, so the dispatcher never sees it idle; `known_fleet` keeps the dispatcher off
ships not listed yet (a lost purchase response). The dispatcher hands each over (actors/dispatcher/handover.py) and
the order waits in HAND until every one has a receiver (`handed`). Without a running Dispatcher nothing hands them.
`max_unit_price` caps the price of one ship.

The `buy_ships` job (bottom) runs this with `fleet_target=True` on an idle ship of the dispatcher as presence ship.
"""
from actors.buy_ships.actor import BuyShips, buy_ships_job, missing_ships
from actors.buy_ships.handover import Bought, then_for
from actors.buy_ships.plan import count_types, pick_presence, remaining
from actors.buy_ships.signatures import offer_signature, ship_signature
from actors.buy_ships.state import BUY_SHIPS_LEASE, BuyShipsState, Spot
from actors.buy_ships.view import order_view

__all__ = [
    "BUY_SHIPS_LEASE", "Bought", "BuyShips", "BuyShipsState", "Spot", "buy_ships_job", "count_types", "missing_ships",
    "offer_signature", "order_view", "pick_presence", "remaining", "ship_signature", "then_for",
]
