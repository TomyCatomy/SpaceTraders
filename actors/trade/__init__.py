"""
TradeRoute: buy a good where it is cheap and sell it where it pays more, with one ship inside its system.

Planning (`plan_trades`, pure; see its docstring for the model) works on known prices: the cache's (`CacheReader`,
filled by scouting probes and by every ship that reads a market) merged with the prices this actor read itself
(`quotes`), only those seen within `price_max_age`. It ranks every (good, buy market, sell market) by estimated profit
per hour and keeps those that clear `min_profit`. Before planning, the quotes are moved by our own effect on prices
(`impact.py`): our transactions since each quote was read (the ledger) and what the other running trade actors' plans
will still buy and sell, so ships do not herd onto one route or return to one they have just emptied. With `burn`
(default on) each of the round's two flights is priced in CRUISE and in BURN (where a BURN hop fits the tank) and the
pair with the best profit per hour wins (`modes`); the trips are then valued at the plan's profit per second
(`TravelState.time_value`, with the plan's fuel price), so the router burns where the round's time is worth the fuel and
cruises where it is not. With `burn` off: CRUISE only.
With `cross_system` (default off) a good bought in the ship's system may also be sold in one reached from it through
built jump gates in at most `max_jumps` jumps (`systems.py`: the gates' cached connections, those systems' cached
prices and coordinates; an unread gate here is fetched once). Both kinds of route rank together by profit per hour: the
other system's sell price counts `jump_margin` less (stale prices), each jump costs its ANTIMATTER (`jump_costs`) and
its cooldown as time, and `trade_units` limits the units by the hold and both markets' `tradeVolume`. `TradePlan.via`
names the gates the sale trip jumps through (actors/jump/, actors/travel/journey.py). Before buying, a destination
price read since planning lowers the expectation; once bought, the goods are sold there whatever it pays. The next
round plans from where the ship then is, so with `cross_system` a trade is chosen by the sequence of up to `lookahead`
(default 5) trades it starts, per hour (`lookahead.py`: a beam search over `universe.py`'s routes per system), and only
that first trade is carried out.

1. Ship and credits: read the ship (position, fuel, engine, cargo) and the system's waypoints (STATIC_MAX_AGE), then
   the agent's credits (fresh).
2. PLAN (no API call): the best route, or none. With none the actor finishes DONE with `reason` set and `ran_out`
   (`out_of_work()`: a pool runs it on the ship again after NO_WORK_RERUN); it never trades at a loss on stale hopes.
   The job factory declines in the same situation (from the cache), so the dispatcher does
   not start a job that ends at once; and a run that ends without any round is remembered for NO_TRADE_COOLDOWN
   (`recently_idle`), in process memory, so the factory also declines when the cache looked better than the fresh
   reads did.
3. Buy: `Call(TravelState(dest=buy market, dock=True))`, read the market fresh and re-check the route with the fresh
   purchase price (the first trip is sunk by then). If it no longer clears `min_profit` and nothing has been bought, the
   plan is dropped and the actor replans from where it is (the fresh read is part of the next plan's prices); at most
   MAX_REPLANS times per round. Then read the credits (fresh) and buy in transactions of at most `tradeVolume` units
   until the target is held, the hold is full, the credits run out, or the estimated next price
   reaches the expected sell price.
4. Sell: `Call(TravelState(dest=sell market))`, read the market fresh, sell in transactions of at most `tradeVolume`
   until none of the good is left. The goods are sold whatever the price has done meanwhile: holding them helps no one.
5. A round is done when the good's cargo is gone; with `rounds` left (None: no limit) plan again from fresh data.

Crash safety, as in FulfillContract: every decision comes from `_next`, which looks only at the ship's cargo as last
read, the target held units (`target_units`, fixed when planning) and whether the round is selling (`selling`, set
in the step that decides to leave the buy market). After a purchase or sale (the mutating phases) whose outcome was
not seen, reconcile sends the actor back to SHIP: the ship is re-read, and the market and the credits are read again
before the next transaction, so an applied purchase shows as cargo (not bought again) and an applied sale as less
cargo (not sold again). `bought`/`spent`/`sold`/`earned`/`profit` are bookkeeping only (they miss a transaction whose
response was lost, and exclude fuel, which TravelTo buys). `history` keeps the latest rounds' plan next to their
outcome (`RoundRecord`: planned vs actual units, gross and seconds), to measure the planner live.
"""
from actors.trade.actor import TradeRoute, trade_job
from actors.trade.impact import Flow, adjusted, ledger_flows, pending_flows
from actors.trade.plan import TradePlan, plan_trades, trade_units
from actors.trade.quotes import (
    DEFAULT_FUEL_PRICE,
    MAX_BATCHES,
    NO_TRADE_COOLDOWN,
    PRICE_STEP,
    Quote,
    cached_coords,
    cached_quotes,
    fuel_price_of,
    market_quotes,
    merge_quotes,
)
from actors.trade.state import TradeState, recently_idle
from actors.trade.systems import trade_coords, trade_reach

__all__ = [
    "adjusted", "cached_coords", "cached_quotes", "DEFAULT_FUEL_PRICE", "Flow", "fuel_price_of",
    "ledger_flows", "market_quotes", "MAX_BATCHES", "merge_quotes", "NO_TRADE_COOLDOWN", "pending_flows",
    "plan_trades", "PRICE_STEP", "Quote", "recently_idle", "trade_coords", "trade_job", "trade_reach", "trade_units",
    "TradePlan", "TradeRoute", "TradeState",
]
