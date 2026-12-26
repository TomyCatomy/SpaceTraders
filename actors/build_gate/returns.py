"""Ship loans of a gate build: asking for pool ships, and handing them back while nothing can be bought."""
from datetime import UTC, datetime, timedelta

from runtime.actor import StepContext
from runtime.state import ShipRequest

LOAN_GRACE = timedelta(minutes=10)  # nothing to buy this long: borrowed ships go back (no borrow/return flapping)
_NOW = datetime(1970, 1, 1, tzinfo=UTC)  # a `busy_until` that has passed


class GateLoans:
    """Mixed into BuildGateState."""

    def ship_request(self) -> ShipRequest | None:
        missing = min(self.borrow_wanted, self.borrow - len(self.borrowed)) - len(self.offered)
        if self.finished or self.complete or missing <= 0:
            return None
        return ShipRequest(count=missing, system=self.system)

    def offer_ships(self, ships: list[str]) -> list[str]:
        request = self.ship_request()
        if request is None:
            return []
        taken = [s for s in ships if s not in self.all_ships() and s not in self.offered][:request.count]
        self.offered = [*self.offered, *taken]
        self.returned = [s for s in self.returned if s not in taken]
        return taken

    def returned_loans(self) -> list[str]:
        return self.returned

    def params_changed(self) -> None:
        """Plan with the new prices, reserve or `borrow` now, not at the next poll (a failure's backoff stays)."""
        if self.phase == "PLAN" and not self.failures and not self.finished:
            self.busy_until = _NOW


def return_idle_loans(s, ctx: StepContext, bought: list) -> None:
    """After a round's planning: once nothing is bought, runs or is worth borrowing for during `return_after`, every
    borrowed ship without gate cargo aboard leaves the gate build, and the dispatcher gives it back to its pool. It
    is borrowed again as soon as material is affordable (`borrow_wanted`)."""
    if bought or s.batches or s.borrow_wanted or not s.borrowed:
        s.idle_since = None
        return
    now = ctx.clock.now()
    s.idle_since = s.idle_since or now
    if now - s.idle_since < s.return_after:
        return
    for ship in [x for x in s.borrowed if not _may_hold_cargo(s, ctx, x)]:
        s.forget_ship(ship)
        s.returned = [*s.returned, ship]


def _may_hold_cargo(s, ctx: StepContext, ship: str) -> bool:
    """Whether a ship that bought for the gate still has material aboard, or the cache cannot say it has none."""
    if ship not in s.last_batch:
        return False
    reader = getattr(ctx.cache, "reader", None)
    cached = reader.ship(ship) if reader is not None and hasattr(reader, "ship") else None
    return cached is None or any(item.units > 0 and item.symbol in s.remaining
                                 for item in cached.value.cargo.inventory)
