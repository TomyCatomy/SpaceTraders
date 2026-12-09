"""BuildGate's setup reads: the system's waypoints (the gate), its markets (who sells what), the ships' holds."""
from actors.build_gate.rounds import absorb
from actors.build_gate.state import BuildGateError, BuildGateState, GatePhase
from actors.fetch import FetchMarketState, FetchShipState, FetchWaypointsState
from actors.travel import STATIC_MAX_AGE
from runtime.actor import Call, Outcome, StepContext
from runtime.cache import system_of
from runtime.state import finished_sub


async def fetch_waypoints(s: BuildGateState, ctx: StepContext) -> Outcome:
    if s.system is None:
        if s.gate is None:
            raise BuildGateError("give the gate or its system")
        s.system = system_of(s.gate)
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=GatePhase.SAW_WAYPOINTS)


async def saw_waypoints(s: BuildGateState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    if s.gate is None:
        s.gate = next((w.symbol for w in waypoints if w.type == "JUMP_GATE"), None)
    if s.gate is None or s.gate not in s.coords:
        raise BuildGateError(f"no construction site {s.gate or '(JUMP_GATE)'} in {s.system}")
    s.marketplaces = sorted(w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    s.market_cursor = 0
    return GatePhase.MARKET if s.marketplaces else GatePhase.HOLD


async def fetch_market(s: BuildGateState, ctx: StepContext) -> Outcome:
    market = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(market, then=GatePhase.SAW_MARKET)


async def saw_market(s: BuildGateState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market = fetched.result
    s.sells[fetched.waypoint] = ({item.symbol: "EXCHANGE" for item in market.exchange}
                                 | {item.symbol: "EXPORT" for item in market.exports})
    s.market_cursor += 1
    return GatePhase.MARKET if s.market_cursor < len(s.marketplaces) else GatePhase.HOLD


def _unknown_hold(s: BuildGateState) -> str | None:
    return next((ship for ship in s.all_ships() if ship not in s.holds), None)


async def fetch_hold(s: BuildGateState, ctx: StepContext) -> Outcome:
    absorb(s)  # batches may be running (a borrowed ship joined): every step takes over the finished ones
    ship = _unknown_hold(s)
    if ship is None:
        s.busy_until = ctx.clock.now()
        return GatePhase.PLAN
    return Call(FetchShipState(ship=ship, max_age=STATIC_MAX_AGE), then=GatePhase.SAW_HOLD)  # a hold's size is static


async def saw_hold(s: BuildGateState, ctx: StepContext) -> Outcome:
    absorb(s)
    fetched = finished_sub(s, FetchShipState)
    s.holds[fetched.ship] = fetched.result.cargo.capacity
    s.busy_until = ctx.clock.now()  # go on at once: after a spawn, steps otherwise wait for a batch to finish
    return GatePhase.HOLD if _unknown_hold(s) else GatePhase.PLAN
