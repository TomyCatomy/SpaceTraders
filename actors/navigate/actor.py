"""The NavigateTo actor and its steps."""
from actors.navigate.state import (
    NavigatePhase,
    NavigateState,
    _after_arrival,
    _after_dock,
    _before_navigate,
    cargo_fuel,
)
from actors.routing import FUEL_UNIT
from client.errors import INSUFFICIENT_CREDITS, error_code
from models.fleet.ship import Ship
from runtime.actor import Actor, Outcome, StepContext
from runtime.state import Status
from runtime.writeback import note_market, note_response, note_ship


async def orbit(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.location == s.dest:
        return _after_arrival(s)
    if s.nav_status != "IN_ORBIT":
        result = await ctx.api.fleet.orbit(s.ship)
        note_response(ctx, s.ship, result)
        nav = result.nav
        s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
        if s.location == s.dest:
            return _after_arrival(s)
    return _before_navigate(s)


async def set_mode(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.set_flight_mode(s.ship, s.flight_mode)
    note_response(ctx, s.ship, result)
    s.ship_mode = result.nav.flightMode
    return NavigatePhase.NAVIGATE


async def navigate(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.navigate(s.ship, s.dest)
    note_response(ctx, s.ship, result)
    s.nav_status, s.ship_mode = result.nav.status, result.nav.flightMode
    s.arrival = result.nav.route.arrival
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    s.busy_until = s.arrival  # the runner sleeps until then; no polling
    return NavigatePhase.ARRIVE


async def arrive(s: NavigateState, ctx: StepContext) -> Outcome:
    s.nav_status, s.location = "IN_ORBIT", s.dest
    return _after_arrival(s)


async def dock(s: NavigateState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status, s.location = result.nav.status, result.nav.waypointSymbol
    return _after_dock(s)


async def refuel(s: NavigateState, ctx: StepContext) -> Outcome:
    try:
        result = await ctx.api.fleet.refuel(s.ship)
    except Exception as error:
        if error_code(error) != INSUFFICIENT_CREDITS:
            raise
        s.refuel, s.unpaid = False, True  # no money for fuel must not fail the trip: go on with what is in the tank
        return _after_dock(s)
    note_response(ctx, s.ship, result)
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    return _after_dock(s)


async def fuel_market(s: NavigateState, ctx: StepContext) -> Outcome:
    market = await ctx.api.systems.get_market(s.dest.rsplit("-", 1)[0], s.dest)
    note_market(ctx, s.dest.rsplit("-", 1)[0], market)
    fuel = next((g for g in market.tradeGoods or [] if g.symbol == "FUEL"), None)
    if fuel is None:
        raise RuntimeError(f"{s.dest} shows no FUEL price with the ship there")
    s.fuel_trade_volume = fuel.tradeVolume
    return _after_dock(s)


async def buy_fuel(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.cargo_fuel is None:  # only after a restart, and reconcile reads the cargo: not expected
        raise RuntimeError("the FUEL in the hold is unknown")
    units = min(s.buy_fuel_to - s.cargo_fuel, s.fuel_trade_volume)
    try:
        result = await ctx.api.fleet.purchase(s.ship, "FUEL", units)
    except Exception as error:
        if error_code(error) != INSUFFICIENT_CREDITS:
            raise
        s.buy_fuel_to, s.unpaid = None, True
        return _after_dock(s)
    note_response(ctx, s.ship, result)
    s.cargo_fuel = cargo_fuel(result.cargo)
    return _after_dock(s)


async def refuel_from_cargo(s: NavigateState, ctx: StepContext) -> Outcome:
    if s.cargo_fuel is None:
        raise RuntimeError("the FUEL in the hold is unknown")
    units = s.cargo_fuel - s.cargo_fuel_to
    result = await ctx.api.fleet.refuel(s.ship, units=units * FUEL_UNIT, from_cargo=True)
    note_response(ctx, s.ship, result)
    s.fuel, s.fuel_capacity = result.fuel.current, result.fuel.capacity
    s.cargo_fuel = s.cargo_fuel - units if result.cargo is None else cargo_fuel(result.cargo)
    return _after_dock(s)


class NavigateTo(Actor[NavigateState]):
    State = NavigateState
    steps = {
        NavigatePhase.ORBIT: orbit,
        NavigatePhase.MODE: set_mode,
        NavigatePhase.NAVIGATE: navigate,
        NavigatePhase.ARRIVE: arrive,
        NavigatePhase.DOCK: dock,
        NavigatePhase.REFUEL: refuel,
        NavigatePhase.FUEL_MARKET: fuel_market,
        NavigatePhase.BUY_FUEL: buy_fuel,
        NavigatePhase.CARGO_REFUEL: refuel_from_cargo,
    }

    @staticmethod
    async def reconcile(s: NavigateState, ctx: StepContext) -> None:
        """Re-derive the phase from the ship's real state (one GET)."""
        ship = await ctx.api.fleet.get_ship(s.ship)
        note_ship(ctx, ship)
        _see_read(s, ship)
        nxt = _resumed_phase(s, ship.nav)
        if nxt is None:
            s.status = Status.DONE
        else:
            s.phase = nxt


def _see_read(s: NavigateState, ship: Ship) -> None:
    nav = ship.nav
    s.nav_status, s.location, s.ship_mode = nav.status, nav.waypointSymbol, nav.flightMode
    s.fuel, s.fuel_capacity = ship.fuel.current, ship.fuel.capacity
    s.cargo_fuel = cargo_fuel(ship.cargo)
    if nav.status == "IN_TRANSIT":
        s.arrival = s.busy_until = nav.route.arrival


def _resumed_phase(s: NavigateState, nav) -> NavigatePhase | None:
    """The phase to resume in, from the ship as read; None when the trip is complete."""
    if nav.status == "IN_TRANSIT":
        # Heading to dest: just wait. Heading elsewhere: wait, then route from there.
        return NavigatePhase.ARRIVE if nav.route.destination.symbol == s.dest else NavigatePhase.ORBIT
    if s.location != s.dest:
        return _before_navigate(s) if nav.status == "IN_ORBIT" else NavigatePhase.ORBIT
    return _after_arrival(s)
