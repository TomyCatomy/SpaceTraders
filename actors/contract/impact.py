"""The price-impact cap: how many units limited buyers may still be sent for at a market (actors/supply/impact.py).

A supplier with a `price_limit` buys at one market and stops once the price is above its limit; each lot we buy
raises that price. So a round sends at most `units_under(...)` units per market and good, at the step our own recent
purchases there showed, less what the running batches there will still buy (their pipelines). Without a recent price
(at most PRICE_MAX_AGE old) one batch at a time goes there first: its buyer reads the price, and the next round caps
the rest. The units held back wait (`ContractState.waiting`) for a later round: the price recovers slowly.

A soft limit (`SupplierState.soft_limit`, a contract's default `pace_above`) never holds units back: its buyers never
stop on price, and the contract pipeline is worth more than one contract's loss, so a soft-limited good gets every
batch it needs in each round, whatever the price. It is still spread over as few ships as can carry it (hold-sized
batches), and its buyers still take turns at the market and re-read the price per lot.
"""
import math
from datetime import timedelta

from actors.contract.state import Batch, ContractState
from actors.supply import IMPACT_MEMORY, SupplierState, observed_step, price_now, trade_lease, units_under
from runtime.actor import StepContext

PRICE_MAX_AGE = timedelta(hours=1)  # an older price may have recovered (or climbed): it does not cap


def note_pipeline(s: ContractState, info: Batch, pipeline: int) -> None:
    """Count a running batch's pipeline at its market (`sampled_at`), if it buys under a limit."""
    limit = s.suppliers[info.supplier].price_limit()
    if limit is not None:
        key = trade_lease(limit[0], info.good)
        s.sampled_at[key] = s.sampled_at.get(key, 0) + pipeline


def share(s: ContractState, idle: list[int], uncovered: int, room: "BuyingRoom") -> int:
    """Units per batch for the idle suppliers of a good: `uncovered` shared over all of them; for limited buyers, what
    their markets' room lets buy of it over as few of them as can carry it (they buy in turns there anyway, and a lot
    split over two ships moves the price twice)."""
    if not idle:
        return 0
    suppliers = [s.suppliers[i] for i in idle]
    want = min(uncovered, room.available(suppliers))
    if any(supplier.price_limit() is None for supplier in suppliers) or want <= 0:
        return math.ceil(uncovered / len(idle))
    hold = max(s.suppliers[i].capacity(s.holds) for i in idle)
    return math.ceil(want / (len(idle) if hold <= 0 else min(len(idle), math.ceil(want / hold))))


class BuyingRoom:
    """The units each limited market still sells us under its limit in this round, used up as batches are sized."""

    def __init__(self, s: ContractState, ctx: StepContext):
        self.s, self.ctx = s, ctx
        self.room: dict[str, float] = {}  # market and good (`trade_lease`) -> units at the start of the round
        self.left: dict[str, float] = {}
        self.unpriced: set[str] = set()  # no recent price: one batch goes first

    def cap(self, supplier: SupplierState, wanted: int) -> int:
        """At most `wanted` units for a batch of `supplier`; if fewer, the rest of the good waits (`waiting`)."""
        limit = supplier.price_limit()
        if limit is None or wanted <= 0:
            return wanted
        key = self._key(supplier)
        units = int(min(wanted, self.left[key]))
        if supplier.soft_limit():
            units = wanted  # paces nothing away: the good never waits on price
        if units < wanted:
            self.s.waiting[supplier.good] = self._why(key, supplier.good, *limit)
        self.left[key] = 0 if key in self.unpriced else max(0, self.left[key] - units)
        return units

    def available(self, suppliers: list[SupplierState]) -> float:
        """The units these suppliers may buy in all, in this round (without a limit: no bound)."""
        if any(supplier.price_limit() is None for supplier in suppliers):
            return math.inf
        groups: dict[str, list[SupplierState]] = {}
        for supplier in suppliers:
            groups.setdefault(self._key(supplier), []).append(supplier)
        return sum(math.inf if all(s.soft_limit() for s in group) else self.left[key] for key, group in groups.items())

    def _key(self, supplier: SupplierState) -> str:
        market, unit = supplier.price_limit()
        key = trade_lease(market, supplier.good)
        if key not in self.left:
            self.room[key] = self.left[key] = self._room(key, supplier.good, market, unit)
        return key

    def _room(self, key: str, good: str, market: str, unit: int) -> float:
        reader = getattr(self.ctx.cache, "reader", None)
        if reader is None or not hasattr(reader, "prices"):
            return math.inf  # nothing to measure with
        now = self.ctx.clock.now()
        known = [p for p in reader.prices(good, since=now - PRICE_MAX_AGE) if p.market == market and p.trade_volume]
        running = self.s.sampled_at.get(key, 0)
        if not known:
            self.unpriced.add(key)
            return 0 if running > 0 else math.inf
        price, since = known[0], now - IMPACT_MEMORY
        step = observed_step(reader, market, good, price.trade_volume, since)
        current = price_now(reader, market, good, price.purchase_price, price.purchase_at or price.prices_at, step,
                            price.trade_volume, since)
        return max(0, units_under(current, unit, step, price.trade_volume) - running)

    def _why(self, key: str, good: str, market: str, unit: int) -> str:
        if key in self.unpriced:
            return f"{good}: no recent price at {market}; one buyer goes first and reads it"
        return f"{good} would pass {unit}/unit at {market} after {self.room[key]} more units: the rest waits"
