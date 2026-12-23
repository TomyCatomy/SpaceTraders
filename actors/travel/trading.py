"""Trading along a trip (opt-in, off by default): the fields, the call into actors/along at each stop, and the steps
that take its result back."""
from actors.sequence import SequenceBase, next_step
from actors.travel.lots import Lot, clamp_lots, lot_units
from runtime.actor import Call, Outcome, StepContext, current_actor
from runtime.state import BaseState, finished_sub


class TradingTrip(SequenceBase):
    trade: bool = False  # trade at the markets the trip visits anyway (actors/along); no detours
    lots: list[Lot] = []  # goods bought along the way and not sold yet
    stopped: int | None = None  # the cursor the last stop was handled at
    foreign: list[str] = []  # goods aboard that are not ours to trade
    capacity: int = 0  # the hold's size
    unloaded: bool = False  # what the destination did not take was sent to the sale logic

    def route_flows(self) -> list:
        """What our lots will still sell (actors/trade/impact.py); a running stop reports its own."""
        if self.sub is not None and not self.sub.finished:
            return []
        from actors.trade.impact import Flow  # late: actors.trade imports actors.travel
        return [Flow(lot.sell_at, lot.good, -lot.units) for lot in self.lots]

    def see_hold(self, cargo) -> None:
        held = {item.symbol: item.units for item in cargo.inventory}
        self.capacity, self.lots = cargo.capacity, clamp_lots(self.lots, held)
        ours = {lot.good for lot in self.lots}
        self.foreign = sorted(g for g in held if g != "FUEL" and g not in ours)

    def stop_call(self) -> Outcome:
        """Before the hop at the cursor (and after the last one): a stop, once, if trading is on."""
        if not self.trade or not self.capacity or self.stopped == self.cursor:
            return None
        from actors.along import RouteStopState  # late: actors.along imports actors.trade, which imports us
        last = self.cursor >= self.step_count()
        stop = RouteStopState(
            ship=self.ship, system=self.system, here=self.location, ahead=self.hops[self.cursor:],
            markets=self.marketplaces, capacity=self.capacity, lots=self.lots, foreign=self.foreign,
            fuel=self.cargo_fuel, others=max(0, self.capacity - self.cargo_room - self.cargo_fuel
                                             - lot_units(self.lots)),
            nav_status=self.nav_status, leave_orbit=last and not self.dock)
        return Call(stop, then=self.phase_named("STOPPED"))


async def stopped(s: TradingTrip, ctx: StepContext) -> Outcome:
    """Take back what the stop did (a failed one too: trading never fails a trip)."""
    done = finished_sub(s, BaseState, allow_failed=True)
    s.cargo_room -= lot_units(done.lots) - lot_units(s.lots)
    s.lots, s.nav_status, s.stopped = done.lots, done.nav_status, s.cursor
    if s.cursor < s.step_count() or not s.lots or s.unloaded:
        return next_step(s, ctx)
    from actors.sell import SellCargoState  # late: actors.sell imports actors.travel
    s.unloaded = True
    sale = SellCargoState(ship=s.ship, only=sorted({lot.good for lot in s.lots}), route=True, burn=s.allow_burn,
                          time_value=s.time_value)
    return Call(sale, then=s.phase_named("UNLOADED"))


async def unloaded(s: TradingTrip, ctx: StepContext) -> Outcome:
    finished_sub(s, BaseState, allow_failed=True)
    s.lots = []  # what no market took stays aboard, for the usual sell-aboard logic
    return s.phase_named("REPLAN")  # the sale may have moved the ship


def opted_in(ctx: StepContext, ship: str) -> bool:
    """Whether the operation (the top-level actor) this trip runs for has trading along trips on for `ship`."""
    supervisor = ctx.supervisor
    state = None if supervisor is None else supervisor.get(current_actor.get() or "")
    while state is not None and state.parent_id and supervisor.get(state.parent_id) is not None:
        state = supervisor.get(state.parent_id)
    if not getattr(state, "route_trade", False):
        return False
    only = getattr(state, "route_traders", None)
    return only is None or ship in only()
