"""
TradeRoute: buy a good where it is cheap and sell it where it pays more, with one ship inside its system.

Planning (`plan_trades`, pure; see its docstring for the model) works on known prices: the cache's (`CacheReader`,
filled by scouting probes and by every ship that reads a market) merged with the prices this actor read itself
(`quotes`), only those seen within `price_max_age`. It ranks every (good, buy market, sell market) by estimated profit
per hour and keeps those that clear `min_profit`.

1. Ship and credits: read the ship (position, fuel, engine, cargo) and the system's waypoints (STATIC_MAX_AGE), then
   the agent's credits (fresh).
2. PLAN (no API call): the best route, or none. With none the actor finishes DONE with `reason` set; it never trades
   at a loss on stale hopes. The job factory declines in the same situation (from the cache), so the dispatcher does
   not start a job that ends at once; and a run that ends without any round is remembered for NO_TRADE_COOLDOWN
   (`recently_idle`), in process memory, so the factory also declines when the cache looked better than the fresh
   reads did.
3. Buy: `Call(TravelState(dest=buy market, dock=True))`, read the market fresh and re-check the route with the fresh
   purchase price (the first trip is sunk by then). If it no longer clears `min_profit` and nothing has been bought, the
   plan is dropped and the actor replans from where it is (the fresh read is part of the next plan's prices); at most
   MAX_REPLANS times per round. Then read the credits (fresh) and buy in transactions of at most `tradeVolume` units
   until the target is held, the hold is full, the credits above `credit_reserve` run out, or the estimated next price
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
response was lost, and exclude fuel, which TravelTo buys).
"""
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from typing import Any, Iterable, Literal, Mapping

from pydantic import BaseModel

from actors.fetch import FetchAgentState, FetchMarketState, FetchShipState, FetchWaypointsState
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.routing import distance, fuel_cost, travel_seconds
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship, ShipCargo
from models.systems.market import Market
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.clock import Clock
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_response

PRICE_MAX_AGE = timedelta(hours=1)  # known prices older than this are ignored
DEFAULT_MIN_PROFIT = 500  # credits per round
MAX_BATCHES = 3  # at most this many tradeVolume transactions per side and round
PRICE_STEP = 0.05  # assumed price move per tradeVolume transaction: +5% buying, -5% selling
DEFAULT_FUEL_PRICE = 100  # credits per market unit of FUEL (100 tank units) when no FUEL price is known
DEFAULT_SPEED = 30  # engine speed the job factory assumes (it only ranks; the actor uses the ship's)
ROUND_OVERHEAD_SECONDS = 60  # docking, market reads and transactions per round, for the profit per hour
MAX_REPLANS = 3  # plans dropped per round because the margin vanished, before the actor gives up
NO_TRADE_COOLDOWN = timedelta(minutes=30)  # how long the job declines a ship whose run found nothing to trade
BUYABLE = frozenset({"EXPORT", "EXCHANGE"})  # imports are not sold to us (as for contracts)


class TradeError(Exception):
    """The trade cannot go on (e.g. the sell market does not trade the good). Permanent."""


# --- the planner (pure) -------------------------------------------------------------------------------------------

class Quote(BaseModel):
    """A good's prices at a market, as seen at `at`."""
    market: str
    good: str
    listing: str  # EXPORT / IMPORT / EXCHANGE
    purchase_price: int  # what we pay per unit
    sell_price: int  # what we get per unit
    trade_volume: int  # most units per transaction
    at: datetime


class TradePlan(BaseModel):
    good: str
    buy_market: str
    sell_market: str
    units: int  # to buy (on top of what the ship already holds)
    buy_price: int  # first transaction's price per unit, as known
    sell_price: int
    buy_volume: int
    sell_volume: int
    cost: int  # estimated, price drift included
    revenue: int
    fuel: int  # tank units both trips burn
    fuel_cost: int  # credits
    seconds: int  # both trips plus ROUND_OVERHEAD_SECONDS
    profit: int  # revenue - cost - fuel_cost
    profit_per_hour: float


def merge_quotes(*sources: Iterable[Quote]) -> list[Quote]:
    """The newest quote per (market, good) of all sources."""
    best: dict[tuple[str, str], Quote] = {}
    for source in sources:
        for q in source:
            key = (q.market, q.good)
            if key not in best or q.at > best[key].at:
                best[key] = q
    return list(best.values())


def fuel_price_of(quotes: Iterable[Quote]) -> int:
    """The cheapest known price of FUEL where it is sold, else DEFAULT_FUEL_PRICE."""
    prices = [q.purchase_price for q in quotes if q.good == "FUEL" and q.listing in BUYABLE]
    return min(prices, default=DEFAULT_FUEL_PRICE)


def trade_units(buy_price: int, buy_volume: int, sell_price: int, sell_volume: int, cap: int, budget: float,
                max_batches: int = MAX_BATCHES, price_step: float = PRICE_STEP) -> tuple[int, int, int]:
    """
    (units, cost, revenue) of the most units worth trading, unit by unit while the next one still earns something:
    the k-th transaction of `buy_volume` units costs `ceil(buy_price * (1 + price_step * k))` per unit and the k-th
    of `sell_volume` units pays `floor(sell_price * (1 - price_step * k))`. At most `cap` units (free hold), at most
    `max_batches` transactions per side, and a total cost within `budget`.
    """
    step = Fraction(str(price_step))
    cap = min(cap, max_batches * buy_volume, max_batches * sell_volume)
    units = cost = revenue = 0
    while units < cap:
        pay = math.ceil(buy_price * (1 + step * (units // buy_volume)))
        get = math.floor(sell_price * (1 - step * (units // sell_volume)))
        if get <= pay or cost + pay > budget:
            break
        units, cost, revenue = units + 1, cost + pay, revenue + get
    return units, cost, revenue


def _leg(coords: Mapping[str, tuple[int, int]], a: str, b: str, speed: int, fuel_capacity: int) -> tuple[int, int]:
    """(fuel, seconds) of a direct CRUISE flight; 0 if a == b or `a` is unknown (the ship's start, see plan_trades)."""
    if a == b or a not in coords:
        return 0, 0
    d = distance(coords[a], coords[b])
    return fuel_cost(d, fuel_capacity=fuel_capacity), travel_seconds(d, speed)


def plan_trades(quotes: Iterable[Quote], coords: Mapping[str, tuple[int, int]], start: str, *, free_cargo: int,
                credits: int | None, speed: int, fuel_capacity: int, credit_reserve: int = 0, min_profit: int = 0,
                since: datetime | None = None, fuel_price: int | None = None, max_batches: int = MAX_BATCHES,
                price_step: float = PRICE_STEP) -> list[TradePlan]:
    """
    Every profitable trade route for a ship at `start`, best first (profit per hour, then profit).

    Model and assumptions:
    - Prices: quotes seen at or after `since`; one per (market, good) (use `merge_quotes`). A good is bought where it
      is an EXPORT or EXCHANGE, and sold anywhere it is listed.
    - Units: at most `free_cargo`, at most `max_batches` transactions of `tradeVolume` on each side, and what the
      credits above `credit_reserve` buy after paying for fuel (`credits` None: no limit). Prices move as we trade:
      each transaction of `tradeVolume` units is assumed to move the price by `price_step` against us (purchase price
      up, sell price down; `trade_units`), and units are added only while the next one still earns something. This
      is deliberately conservative: real markets move by supply and activity, often less within a few transactions.
    - Fuel: the CRUISE fuel of the direct flights start -> buy -> sell (routing.py formulas; a route with fuel stops
      burns about as much) at `fuel_price` per 100 tank units (default: the cheapest known FUEL price). The return
      trip is not counted: the next round starts where this one ends. A `start` without coordinates counts as the
      buy market (first leg free).
    - Time: the flight seconds of those two legs plus ROUND_OVERHEAD_SECONDS; fuel stops are not counted.
    - Only routes with `profit >= min_profit` (and at least one unit) are returned.
    """
    quotes = [q for q in quotes if since is None or q.at >= since]
    if fuel_price is None:
        fuel_price = fuel_price_of(quotes)
    by_good: dict[str, list[Quote]] = {}
    for q in quotes:
        by_good.setdefault(q.good, []).append(q)
    funds = math.inf if credits is None else credits - credit_reserve
    plans: list[TradePlan] = []
    for good, offers in sorted(by_good.items()):
        for buy in offers:
            if buy.listing not in BUYABLE or buy.market not in coords:
                continue
            fuel1, secs1 = _leg(coords, start, buy.market, speed, fuel_capacity)
            for sell in offers:
                if sell.market == buy.market or sell.market not in coords or sell.sell_price <= buy.purchase_price:
                    continue
                fuel2, secs2 = _leg(coords, buy.market, sell.market, speed, fuel_capacity)
                fuel = fuel1 + fuel2
                fuel_credits = math.ceil(fuel * fuel_price / 100)
                units, cost, revenue = trade_units(buy.purchase_price, buy.trade_volume, sell.sell_price,
                                                   sell.trade_volume, free_cargo, funds - fuel_credits, max_batches,
                                                   price_step)
                profit = revenue - cost - fuel_credits
                if units <= 0 or profit < min_profit:
                    continue
                seconds = secs1 + secs2 + ROUND_OVERHEAD_SECONDS
                plans.append(TradePlan(good=good, buy_market=buy.market, sell_market=sell.market, units=units,
                                       buy_price=buy.purchase_price, sell_price=sell.sell_price,
                                       buy_volume=buy.trade_volume, sell_volume=sell.trade_volume, cost=cost,
                                       revenue=revenue, fuel=fuel, fuel_cost=fuel_credits, seconds=seconds,
                                       profit=profit, profit_per_hour=profit * 3600 / seconds))
    plans.sort(key=lambda p: (-p.profit_per_hour, -p.profit, p.good, p.buy_market, p.sell_market))
    return plans


def market_quotes(market: Market, at: datetime) -> list[Quote]:
    """The quotes of a market read (none if it was read without a ship there)."""
    return [Quote(market=market.symbol, good=g.symbol, listing=g.type, purchase_price=g.purchasePrice,
                  sell_price=g.sellPrice, trade_volume=g.tradeVolume, at=at) for g in market.tradeGoods or []]


def cached_quotes(reader: Any, system: str, since: datetime | None) -> list[Quote]:
    """Known prices of `system` from a CacheReader (runtime/cache.py); [] without one."""
    if reader is None or not hasattr(reader, "system_prices"):
        return []
    return [Quote(market=p.market, good=p.good, listing=p.listing, purchase_price=p.purchase_price,
                  sell_price=p.sell_price, trade_volume=p.trade_volume, at=p.prices_at)
            for p in reader.system_prices(system, since=since) if p.trade_volume]


def cached_coords(reader: Any, system: str) -> dict[str, tuple[int, int]]:
    """Waypoint coordinates of `system` from the cache: every waypoint if the full list is cached, else markets."""
    full = reader.waypoints(system)
    waypoints = full.value if full is not None else reader.waypoints_with_trait(system, "MARKETPLACE")
    return {w.symbol: (w.x, w.y) for w in waypoints}


# --- the actor ----------------------------------------------------------------------------------------------------

class TradePhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    PLAN = "PLAN"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    BUY = "BUY"
    SELL = "SELL"


MUTATING = frozenset({TradePhase.BUY, TradePhase.SELL})


class TradeState(BaseState):
    kind: Literal["trade"] = "trade"
    phase: TradePhase = TradePhase.SHIP

    ship: str
    min_profit: int = DEFAULT_MIN_PROFIT  # per round, estimated, fuel included
    credit_reserve: int = 0  # never spend credits below this
    price_max_age: timedelta = PRICE_MAX_AGE
    rounds: int | None = 1  # None: trade until no route clears min_profit
    max_batches: int = MAX_BATCHES
    price_step: float = PRICE_STEP

    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    fuel: int = 0
    fuel_capacity: int = 0
    speed: int = DEFAULT_SPEED
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}
    coords: dict[str, tuple[int, int]] | None = None
    quotes: dict[str, dict[str, Quote]] = {}  # market -> good -> prices this actor read (overlay on the cache)

    # This round.
    plan: TradePlan | None = None
    target_units: int = 0  # units of the good to hold before selling (held at planning + plan.units)
    selling: bool = False
    replans: int = 0

    # This visit to a market: valid while docked where they were read, cleared on every move and re-read.
    price: int | None = None  # the good's current purchase price (buying) or sell price (selling), estimated after
    trade_volume: int | None = None  # a transaction
    credits: int | None = None

    rounds_done: int = 0
    reason: str | None = None  # why the actor stopped or last dropped a plan

    # Bookkeeping for observability. Lost for a transaction whose response a crash lost; fuel not included.
    bought: int = 0
    spent: int = 0
    sold: int = 0
    earned: int = 0
    profit: int = 0  # earned - spent

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


# --- ships that found nothing to trade (process memory, for the job factory) ----------------------------------------

@dataclass
class _Idle:
    until: datetime
    clock: Clock
    reason: str


_IDLE: dict[str, _Idle] = {}  # ship -> why its last run found nothing to trade, and until when to decline


def recently_idle(ship: str) -> str | None:
    """Why `ship`'s last trade run ended without a round, if within NO_TRADE_COOLDOWN; else None. Not persisted."""
    entry = _IDLE.get(ship)
    if entry is not None and entry.clock.now() >= entry.until:
        del _IDLE[ship]
        entry = None
    return None if entry is None else entry.reason


# --- pure helpers -------------------------------------------------------------------------------------------------

def _see_ship(s: TradeState, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    s.fuel, s.fuel_capacity, s.speed = ship.fuel.current, ship.fuel.capacity, ship.engine.speed
    _see_cargo(s, ship.cargo)
    s.price = s.trade_volume = s.credits = None


def _see_cargo(s: TradeState, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def _free(s: TradeState) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def _docked_at(s: TradeState, waypoint: str) -> bool:
    return s.location == waypoint and s.nav_status == "DOCKED"


def _travel(s: TradeState, dest: str) -> Outcome:
    s.price = s.trade_volume = s.credits = None
    return Call(TravelState(ship=s.ship, dest=dest, dock=True), then=TradePhase.ARRIVED)


def _drop_plan(s: TradeState, why: str) -> None:
    """Give up this plan (nothing of it bought); PLAN chooses again, with what was just learnt."""
    s.plan, s.target_units, s.selling, s.reason = None, 0, False, why
    s.replans += 1


def _start_selling(s: TradeState) -> None:
    s.selling, s.price, s.trade_volume = True, None, None


def _next(s: TradeState) -> Outcome:
    """What to do next, from the ship's cargo as last seen, the target and whether the round is selling."""
    if s.plan is None:
        if s.rounds is not None and s.rounds_done >= s.rounds:
            return None
        return TradePhase.CREDITS if s.credits is None else TradePhase.PLAN
    plan, held = s.plan, s.cargo.get(s.plan.good, 0)
    if s.selling:
        if held == 0:  # round done
            s.rounds_done += 1
            s.plan, s.target_units, s.selling, s.replans = None, 0, False, 0
            s.price = s.trade_volume = None
            return _next(s)
        if not _docked_at(s, plan.sell_market):
            return _travel(s, plan.sell_market)
        return TradePhase.MARKET if s.price is None else TradePhase.SELL
    if held >= s.target_units or _free(s) <= 0:
        _start_selling(s)
        return _next(s)
    if not _docked_at(s, plan.buy_market):
        return _travel(s, plan.buy_market)
    if s.price is None:
        return TradePhase.MARKET
    if s.credits is None:
        return TradePhase.CREDITS
    if s.price >= plan.sell_price:  # the next unit would earn nothing
        if held:
            _start_selling(s)
        else:
            _drop_plan(s, f"{plan.good} at {plan.buy_market} costs {s.price}, no less than {plan.sell_price}")
        return _next(s)
    if _units_to_buy(s) <= 0:  # out of credits above the reserve
        if held:
            _start_selling(s)
        else:
            _drop_plan(s, f"{s.credits} credits buy no {plan.good} at {s.price} above the reserve {s.credit_reserve}")
        return _next(s)
    return TradePhase.BUY


def _units_to_buy(s: TradeState) -> int:
    affordable = max(0, s.credits - s.credit_reserve) // s.price
    return min(s.trade_volume, s.target_units - s.cargo.get(s.plan.good, 0), _free(s), affordable)


def _learn(s: TradeState, market: Market, at: datetime) -> None:
    quotes = market_quotes(market, at)
    if quotes:
        s.quotes[market.symbol] = {q.good: q for q in quotes}


def _known_quotes(s: TradeState, ctx: StepContext, since: datetime) -> list[Quote]:
    own = [q for goods in s.quotes.values() for q in goods.values() if q.at >= since]
    s.quotes = {m: {g: q for g, q in goods.items() if q.at >= since} for m, goods in s.quotes.items()}
    s.quotes = {m: goods for m, goods in s.quotes.items() if goods}
    return merge_quotes(cached_quotes(getattr(ctx.cache, "reader", None), s.system, since), own)


def _stop(s: TradeState, ctx: StepContext, why: str) -> Outcome:
    s.reason = why
    if s.rounds_done == 0:
        _IDLE[s.ship] = _Idle(ctx.clock.now() + NO_TRADE_COOLDOWN, ctx.clock, why)
    return None


# --- steps --------------------------------------------------------------------------------------------------------

async def fetch_ship(s: TradeState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=TradePhase.SAW_SHIP)


async def saw_ship(s: TradeState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    if s.coords is None:
        return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=TradePhase.SAW_WAYPOINTS)
    return _next(s)


async def saw_waypoints(s: TradeState, ctx: StepContext) -> Outcome:
    s.coords = {w.symbol: (w.x, w.y) for w in finished_sub(s, FetchWaypointsState).result}
    return _next(s)


async def fetch_credits(s: TradeState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=TradePhase.SAW_CREDITS)


async def saw_credits(s: TradeState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    return _next(s)


async def plan(s: TradeState, ctx: StepContext) -> Outcome:
    if s.replans > MAX_REPLANS:
        return _stop(s, ctx, f"gave up after {MAX_REPLANS} vanished margins; last: {s.reason}")
    now = ctx.clock.now()
    plans = plan_trades(_known_quotes(s, ctx, now - s.price_max_age), s.coords, s.location, free_cargo=_free(s),
                        credits=s.credits, speed=s.speed, fuel_capacity=s.fuel_capacity,
                        credit_reserve=s.credit_reserve, min_profit=s.min_profit, max_batches=s.max_batches,
                        price_step=s.price_step)
    if not plans:
        return _stop(s, ctx, f"no trade route in {s.system} clears {s.min_profit} credits with prices from the "
                             f"last {s.price_max_age}")
    s.plan, s.selling = plans[0], False
    s.target_units = s.cargo.get(s.plan.good, 0) + s.plan.units
    return _next(s)


async def arrived(s: TradeState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status = trip.dest, "DOCKED"
    if trip.fuel is not None:
        s.fuel = trip.fuel
    return _next(s)


async def fetch_market(s: TradeState, ctx: StepContext) -> Outcome:
    # Fresh: the prices here, now that the ship is here.
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=TradePhase.SAW_MARKET)


async def saw_market(s: TradeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market, plan = fetched.result, s.plan
    _learn(s, market, fetched.fetched_at)
    trade = next((g for g in market.tradeGoods or [] if g.symbol == plan.good), None)
    held = s.cargo.get(plan.good, 0)
    if s.selling:
        if trade is None:
            raise TradeError(f"{plan.good} is not traded at {s.location}; {held} units stay aboard {s.ship}")
        s.price, s.trade_volume = trade.sellPrice, trade.tradeVolume
        return _next(s)
    if trade is None or trade.type not in BUYABLE:
        if held:
            _start_selling(s)
        else:
            _drop_plan(s, f"{plan.good} is not for sale at {s.location}")
        return _next(s)
    if not held:  # re-check the whole round with the fresh price; the trip here is sunk
        units, cost, revenue = trade_units(trade.purchasePrice, trade.tradeVolume, plan.sell_price, plan.sell_volume,
                                           s.target_units, math.inf, s.max_batches, s.price_step)
        fuel_cost = math.ceil(plan.fuel_cost * _share_of_second_leg(s, plan))
        if revenue - cost - fuel_cost < s.min_profit:
            _drop_plan(s, f"margin gone: {plan.good} costs {trade.purchasePrice} at {s.location} "
                          f"(planned {plan.buy_price}), sells for about {plan.sell_price} at {plan.sell_market}")
            return _next(s)
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


def _share_of_second_leg(s: TradeState, plan: TradePlan) -> float:
    """The part of the plan's fuel the buy -> sell flight burns (the first leg is flown by now)."""
    if plan.fuel <= 0:
        return 0.0
    fuel, _ = _leg(s.coords, plan.buy_market, plan.sell_market, s.speed, s.fuel_capacity)
    return min(1.0, fuel / plan.fuel)


async def buy(s: TradeState, ctx: StepContext) -> Outcome:
    good = s.plan.good
    result = await ctx.api.fleet.purchase(s.ship, good, _units_to_buy(s))
    note_response(ctx, s.ship, result)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    # The next transaction's price is unknown until read: assume it moved by price_step.
    s.price = math.ceil(result.transaction.pricePerUnit * (1 + Fraction(str(s.price_step))))
    return _next(s)


async def sell(s: TradeState, ctx: StepContext) -> Outcome:
    good = s.plan.good
    units = min(s.trade_volume, s.cargo.get(good, 0))
    result = await ctx.api.fleet.sell(s.ship, good, units)
    note_response(ctx, s.ship, result)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.sold += result.transaction.units
    s.earned += result.transaction.totalPrice
    s.profit = s.earned - s.spent
    s.price = result.transaction.pricePerUnit
    return _next(s)


class TradeRoute(Actor[TradeState]):
    State = TradeState
    steps = {
        TradePhase.SHIP: fetch_ship,
        TradePhase.SAW_SHIP: saw_ship,
        TradePhase.SAW_WAYPOINTS: saw_waypoints,
        TradePhase.CREDITS: fetch_credits,
        TradePhase.SAW_CREDITS: saw_credits,
        TradePhase.PLAN: plan,
        TradePhase.ARRIVED: arrived,
        TradePhase.MARKET: fetch_market,
        TradePhase.SAW_MARKET: saw_market,
        TradePhase.BUY: buy,
        TradePhase.SELL: sell,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, TradeError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: TradeState, ctx: StepContext) -> None:
        """
        A finished sub-actor (a fetch or a trip) waiting to be consumed is the truth already, and the read-only phases
        change nothing (this actor holds the ship). After a purchase or sale the server may have applied it unseen:
        start over from SHIP, which re-reads the ship (and forgets the market price and credits, so both are read
        again before the next transaction); `_next` continues from the cargo.
        """
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = TradePhase.SHIP


# --- the `trade` job (actors/jobs.py) -------------------------------------------------------------------------------

def trade_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> TradeState | None:
    """
    Trade with this ship. Params (all optional): `min_profit` (DEFAULT_MIN_PROFIT), `credit_reserve` (0),
    `price_max_age` (seconds, default 1 h), `rounds` (1; null: until no route clears min_profit).
    Declines ships without a hold, without a cache to plan from, when the cache knows no route that clears
    `min_profit` for this ship (its free hold, the cached agent's credits, prices within `price_max_age`), and for
    NO_TRADE_COOLDOWN after a run of this ship found nothing to trade.
    """
    if ship.cargo_capacity <= 0 or recently_idle(ship.symbol) is not None:
        return None
    reader = context.reader
    if reader is None or not hasattr(reader, "system_prices"):
        return None
    state = TradeState(ship=ship.symbol, **{k: params[k] for k in ("min_profit", "credit_reserve", "price_max_age",
                                                                   "rounds") if k in params})
    agent = reader.agent()
    cached = reader.ship(ship.symbol)
    plans = plan_trades(cached_quotes(reader, ship.system, context.now - state.price_max_age),
                        cached_coords(reader, ship.system), ship.waypoint,
                        free_cargo=ship.cargo_capacity - ship.cargo_units,
                        credits=None if agent is None else agent.value.credits,
                        speed=DEFAULT_SPEED if cached is None else cached.value.engine.speed,
                        fuel_capacity=ship.fuel_capacity, credit_reserve=state.credit_reserve,
                        min_profit=state.min_profit)
    return state if plans else None


JOBS.register("trade", trade_job, "buy low, sell high in the ship's system from known prices "
                                  "(params: min_profit, credit_reserve, price_max_age, rounds)", wants_context=True)
