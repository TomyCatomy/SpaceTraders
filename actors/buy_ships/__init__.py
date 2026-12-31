"""
BuyShips: buy new ships, e.g. `order={"SHIP_MINING_DRONE": 2, "SHIP_LIGHT_HAULER": 2}`.

Buying needs one of our ships at the shipyard (the "presence" ship; prices and specs are also only shown while one is
there). `ship` names it; without one the actor picks an unleased ship of the system itself (`PICK`: the one that
reaches the first shipyard soonest, satellites first on a tie) and claims it from then on. It always claims
`BUY_SHIPS_LEASE`, so only one BuyShips runs at a time (two would count each other's ships). A `local` order (with
`system`) claims only `local_lease(system)` and counts only the ships new in that system, so one runs per system.

1. SHIPS: list every ship. The first listing, which records the ships that existed before the order (`before`), may
   come from the cache (at most FLEET_MAX_AGE, 10 minutes, old: purchases join the cached list, so it lacks only
   ships bought outside this process or with a lost response). A later one (after a failed purchase) is fresh.
   With neither `shipyard` nor `system` (`anywhere`, the default), the cheapest known source first (below).
2. The system (default: the presence ship's, else the agent's headquarters'), its shipyards
   (`FetchWaypoints(traits=SHIPYARD)`) and what each sells (`FetchShipyard`, one per step), with STATIC_MAX_AGE.
   Known prices (`prices_seen`: those reads, and with a SqlFetchCache `CacheReader.ship_prices`, at most
   `price_max_age` old) choose the shipyard per type: the cheapest known, else the nearest to the presence ship.
   With `shipyard` set, only that shipyard is read and every type is bought there (its system is the default
   `system`); a type it does not sell is skipped.
3. Types are bought in the order's order (its priority when the money runs out): travel the presence ship there
   (`Call(TravelState)`), read the shipyard fresh (price, and the specs of every type it sells), read the agent's
   credits fresh, then buy ONE ship per step and read the shipyard again (the price rises with each purchase).
   A type is skipped (`skipped`, with the reason) when its next ship would cost more than the credits, would
   push `spent` above `max_total_price`, or is not sold in the system / at the shipyard. The actor ends DONE when
   every type is bought or skipped.

Crash safety. A purchase is not idempotent, so how many ships are still needed is never taken from a counter but from
the fleet: `_owned` counts the ships of each ordered type among the ships listed (and returned by purchases) that are
not in `before` (with `fleet_target`: among all ships, so `order` is the fleet size wanted). A ship's type comes from
the purchase response when we saw it, else from its spec signature (frame, reactor, engine, mounts, modules) matched
against the specs the shipyard showed (`signatures`; a type is only bought after its shipyard was read with specs).
After a failed or interrupted purchase, reconcile goes back to SHIPS: the fresh re-listing shows a ship
the server sold us unseen, so it is counted and not bought again (its price in `spent` is then the last quote, marked
`estimated`).
Ships bought meanwhile by someone else (another process, a human) count too if they match.

After each purchase the new ship joins the cache's ship list snapshot (`SqlFetchCache.note_bought`; no reload) and
a running dispatcher actor is nudged, so it lists the fleet again and can put the new ships to work at once.

Another system: with `allow_jump` the presence ship's trip to a shipyard in another system goes through the gates
(TravelTo `allow_jump`: our gate, one jump, on to the shipyard), e.g. `ship` = one ship sent ahead and `shipyard` in
the neighbour system; once ships of ours are there, a later order with `system` set picks one of them instead.

Cheapest source (`anywhere`: no `shipyard`, no `system`; choose.py, sources.py, costs.py; from the cache, no API call),
at the first listing: for each type, every yard with a cached price at most `source_max_age` (SOURCE_MAX_AGE, a day)
old in any known system (prospects' `ship_prospects`) that a presence ship can get to: one of ours docked there, else
the named `ship`, else the unleased ship whose trip costs least, within `max_jumps` (MAX_SOURCE_JUMPS, 3) over the
cache's built links (`known_links`, `jump_path`). The cheapest wins (ties: the shorter presence trip); it is fixed in
`yards`, the best three with their breakdown in `sources` (HQ `GET /ships/orders`), and its presence ship becomes
`ship`. An order may set `max_jumps` (any distance: a large one).
With `delivery` (off by default) a yard's `total` adds the presence ship's trip there and the bought ship's
trip to its target (`TripMap.trip`: CRUISE fuel at the cheapest cached FUEL price, each jump's ANTIMATTER at the
gate's cached price else DEFAULT_ANTIMATTER_PRICE, and flight plus jump cooldowns at `time_value` credits/s,
DELIVERY_TIME_VALUE 20), so a dearer yard nearer the target can win. A type with no priced reachable yard falls back
to the system's shipyards as below (unknown prices: the nearest). The presence trip jumps as needed: one jump through
the Journey, several through TravelTo `via` (the path's gates in turn).

Targets (deliver.py): where each `then` entry's ship is first needed: `deliver_to`, else a job's `waypoint` param (a
station) or first site, an extraction role's `site`, a pool's system (where most of its ships are); none for a hold.
A ship bought in another system than its target is handed over as a `station` job through the gates to the target
(`via`), which hands it on to `then` there (a station `then` only gets `jump` and `via`); receivers in the yard's own
system travel themselves. With `deliver_to` the station trip is made within the system too.

Handing over (`then`, handover.py; HQ `POST /ships/buy`): what each ship bought is for (a job, a hold, a running
pool or extraction; one entry for all or one per ship in purchase order). The purchase step records the ship and
claims its lease in the same commit, so the dispatcher never sees it idle; `known_fleet` keeps the dispatcher off
ships not listed yet (a lost purchase response). The dispatcher hands each over (actors/dispatcher/handover.py) and
the order waits in HAND until every one has a receiver (`handed`). Without a running Dispatcher nothing hands them.
`max_unit_price` caps the price of one ship.

The `buy_ships` job (bottom) runs this with `fleet_target=True` on an idle ship of the dispatcher as presence ship.
"""
from actors.buy_ships.actor import BuyShips, buy_ships_job, missing_ships
from actors.buy_ships.costs import TripMap
from actors.buy_ships.deliver import delivered, order_targets, then_target
from actors.buy_ships.handover import Bought, then_for
from actors.buy_ships.models import DELIVERY_TIME_VALUE, MAX_SOURCE_JUMPS, Leg, Target, YardCost
from actors.buy_ships.plan import count_types, pick_presence, remaining
from actors.buy_ships.signatures import offer_signature, ship_signature
from actors.buy_ships.sources import Sourcing, rank_yards
from actors.buy_ships.state import BUY_SHIPS_LEASE, SOURCE_MAX_AGE, BuyShipsState, Spot, local_lease
from actors.buy_ships.view import order_view

__all__ = [
    "BUY_SHIPS_LEASE", "Bought", "BuyShips", "BuyShipsState", "DELIVERY_TIME_VALUE", "Leg", "MAX_SOURCE_JUMPS",
    "SOURCE_MAX_AGE", "Sourcing", "Spot", "Target", "TripMap", "YardCost", "buy_ships_job", "count_types", "delivered",
    "local_lease",
    "missing_ships", "offer_signature", "order_targets", "order_view", "pick_presence", "rank_yards", "remaining",
    "ship_signature", "then_for", "then_target",
]
