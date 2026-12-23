"""Planning a round: where each material is bought, at what unit budget, and how much each idle ship buys."""
import math
from uuid import uuid4

from actors.build_gate.order import by_price_ratio
from actors.build_gate.state import PRICE_MARGIN, BuildGateState, GateBatch
from actors.construction import SupplyConstructionState
from actors.cyclical import Prepare
from actors.routing import distance
from actors.sell import SellCargoState
from actors.sequence import SequenceState
from actors.supply import IMPACT_MEMORY, DirectTradeSupplierState, observed_step, units_under
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.budget import BudgetTag, ClaimKind


def choose_seller(s: BuildGateState, ctx: StepContext, good: str) -> tuple[str, int | None, int | None, str] | None:
    """Where to buy `good` now: (market, price, trade volume, rule). Rules: `fresh` (the cheapest known price at most
    `price_max_age` old), `stale` (no fresh price: the cheapest older known price, any age: the first buyer re-reads
    the market before every lot, so the trip refreshes it), `nearest` (no price known at all: the market selling it
    nearest the gate). None if no market of the system sells it."""
    candidates = sorted(m for m in s.marketplaces if good in s.sells.get(m, {}))
    if not candidates:
        return None
    reader = getattr(ctx.cache, "reader", None)
    if reader is not None and hasattr(reader, "cheapest"):
        for rule, since in (("fresh", ctx.clock.now() - s.price_max_age), ("stale", None)):
            for price in reader.cheapest(good, system=s.system, since=since):
                if price.market in candidates and price.listing != "IMPORT":
                    return price.market, price.purchase_price, price.trade_volume, rule
    gate = s.coords[s.gate]
    return min(candidates, key=lambda m: (distance(s.coords.get(m, gate), gate), m)), None, None, "nearest"


def unit_budget(s: BuildGateState, good: str, price: int | None) -> int | str:
    """What a unit may cost in this round's batches (their `stop_above`), or why none is bought."""
    limit = s.limit(good)
    if limit is not None and limit <= 0:
        return f"{good}: max_unit_price {limit}, buying it is paused"
    if price is not None and limit is not None and price > limit:
        return f"{good} costs {price}, above max_unit_price {limit}: waiting for a lower price"
    if limit is not None:
        return limit if price is None else min(limit, math.ceil(price * PRICE_MARGIN))
    if price is None:
        return (f"no known price for {good} (it is sold nowhere we have read: scout its market, "
                "or give a max_unit_price)")
    return math.ceil(price * PRICE_MARGIN)


def plan_batches(s: BuildGateState, ctx: StepContext) -> list[DirectTradeSupplierState]:
    """This round's new batches: per material still uncovered (cheapest against its base price first, order.py), the
    idle ships each buy up to a hold, within the credits and `max_spend`. Sets `waiting` (why a material is
    not bought) and `borrow_wanted`."""
    budget = s.credits - s.committed
    if s.max_spend is not None:
        budget = min(budget, s.max_spend - s.spent - s.committed)
    busy = {batch.ship for batch in s.batches.values()}
    idle = [ship for ship in s.all_ships() if ship not in busy and ship not in s.given_up and s.holds.get(ship)
            and ship not in s.leaving]
    new, wanted, s.waiting, s.price_rules = [], 0, {}, {}
    for good, remaining in by_price_ratio(s, ctx, choose_seller):
        uncovered = remaining - s.sampled.get(good, 0)
        if uncovered <= 0:
            continue
        batches, unsent, budget = _batches_for(s, ctx, good, uncovered, budget, idle)
        new += batches
        wanted += math.ceil(unsent / max([*s.holds.values(), 1]))
    s.borrow_wanted = max(0, min(wanted, s.borrow - len(s.borrowed)))
    for good, rule in s.price_rules.items():  # nothing at all is bought: say why for the stale-priced goods too
        if not new and good not in s.waiting and rule in ("stale", "nearest"):
            s.waiting[good] = f"no fresh price for {good}: nothing is bought until a ship reads it at its seller"
    return new


def _batches_for(s: BuildGateState, ctx: StepContext, good: str, uncovered: int, budget: int,
                 idle: list[str]) -> tuple[list[DirectTradeSupplierState], int, int]:
    """The batches of `good` for the idle ships, the units buyable now that have no ship (worth borrowing one for,
    also when the price limit lets only part of `uncovered` be bought) and the budget left."""
    seller = choose_seller(s, ctx, good)
    unit = unit_budget(s, good, seller[1]) if seller else f"no market in {s.system} sells {good}"
    if seller:
        s.price_rules[good] = seller[3]
    if isinstance(unit, str):
        s.waiting[good] = unit
        return [], 0, budget
    new, buyable = [], min(uncovered, _under_limit(s, ctx, good, seller, unit))
    if buyable < uncovered:
        s.waiting[good] = f"{good} would pass {unit}/unit after {buyable} more units: the rest waits for a lower price"
    while idle and buyable > 0:
        units = min(buyable, s.holds[idle[0]], max(0, budget) // unit)
        if units <= 0:
            s.waiting[good] = f"{budget} credits left beside the running batches; {good} needs {unit}/unit"
            break
        new.append(_batch(s, GateBatch(ship=idle.pop(0), good=good, market=seller[0], unit_price=unit), units))
        buyable, budget = buyable - units, budget - units * unit
    return new, buyable if not idle and budget >= unit else 0, budget


def _under_limit(s: BuildGateState, ctx: StepContext, good: str, seller: tuple, unit: int) -> int | float:
    """Units more the seller sells us before our own buying lifts its price past `unit` (actors/supply/impact.py),
    less what the running batches will still buy; unlimited without a known price and trade volume."""
    market, price, volume, rule = seller
    if rule == "stale":
        return math.inf  # the old price says nothing of the price now: the buyer's own read decides
    if price is None or not volume:
        return math.inf
    since = ctx.clock.now() - IMPACT_MEMORY
    step = observed_step(getattr(ctx.cache, "reader", None), market, good, volume, since)
    return max(0, units_under(price, unit, step, volume) - s.sampled.get(good, 0))


def _go(s: BuildGateState, dest: str) -> TravelState:
    return TravelState(ship="", dest=dest, dock=False, allow_burn=s.burn, time_value=s.time_value)


def _first_trip(s: BuildGateState, batch: GateBatch) -> SequenceState:
    """`init` on a ship's first use: sell the foreign cargo aboard (all but FUEL and the good), then go to market."""
    clear = SellCargoState(ship="", keep=["FUEL", batch.good], burn=s.burn, time_value=s.time_value)
    return SequenceState(steps=[clear, _go(s, batch.market)])


def _batch(s: BuildGateState, batch: GateBatch, units: int, prepare: Prepare | None = None) -> DirectTradeSupplierState:
    """A DirectTradeSupplier for `batch`: `init` and `reset` go to the market, `terminate` sells what is left; it
    stops buying above the batch's unit price and supplies the site."""
    if prepare is None:
        prepare = Prepare.RESET if batch.ship in s.last_batch else Prepare.INIT
    dropoff = SupplyConstructionState(site=s.gate, good=batch.good, burn=s.burn, time_value=s.time_value)
    return DirectTradeSupplierState(
        actor_id=uuid4().hex, good=batch.good, ship=batch.ship, market=batch.market, stop_above=batch.unit_price,
        units=units, pipeline=units, holds={batch.ship: s.holds.get(batch.ship, 0)}, dropoff=dropoff,
        prepare=prepare, init=_first_trip(s, batch), reset=_go(s, batch.market), burn=s.burn, time_value=s.time_value,
        budget=BudgetTag(kind=ClaimKind.GATE, ref=s.gate or "", reason=f"gate {batch.good}"),
        terminate=SellCargoState(ship="", burn=s.burn, time_value=s.time_value))


def wind_down(s: BuildGateState) -> list[DirectTradeSupplierState]:
    """One TERMINATE batch per ship that ran one: each sells what it has left."""
    return [_batch(s, batch, 0, Prepare.TERMINATE) for batch in s.last_batch.values()]
