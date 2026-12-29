"""
A probe never leaves a waypoint without reading it: before any trip, the market where it is (and the shipyard, where
there is one) is read unless the cache shows a read less than `HERE_FRESH` ago, by this probe or any other. Whether
the waypoint is in the probe's share does not matter. With refresh tiers (`tiers.py`) a market not due yet is left.
Where the ship is comes from a ship read when not known (a probe just started, or after a failed trip); while it is in
transit the probe waits for the arrival.
"""
from datetime import datetime, timedelta
from typing import Any

from actors.fetch import FetchMarketState, FetchShipState, FetchShipyardState
from actors.scout import ranked
from actors.scout.assign import MAX_FAILURES_IN_ROW, ScoutError, _is_marketplace, _is_shipyard
from actors.scout.probe_state import ProbePhase, ScoutProbeState
from actors.scout.tiers import tiers_of
from runtime.actor import Call, Outcome, StepContext
from runtime.state import Status, finished_sub

HERE_FRESH = timedelta(minutes=1)  # a waypoint read this recently (cache time) may be left without a read
YARD_FRESH = timedelta(hours=12)  # ship prices move with purchases only: a probe reads a shipyard again after this


def _reader(ctx: StepContext) -> Any:
    return getattr(ctx.cache, "reader", None)


def _stale(view: Any, now: datetime) -> bool:
    return view is None or view.prices_at is None or now - view.prices_at >= HERE_FRESH


def _wanted(s: ScoutProbeState, ctx: StepContext, view: Any, market: str) -> bool:
    """Stale, and with refresh tiers also due against its own target."""
    now = ctx.clock.now()
    if ranked.rules(s, ctx):  # the ranking says when a market is due again: only a never-read one is read here
        return view is None or view.prices_at is None
    if not _stale(view, now):
        return False
    tiers = None if s.reread is None else tiers_of(ctx.supervisor)
    return tiers is None or view is None or view.prices_at is None or tiers.due(market, now - view.prices_at, s.refresh)


def _here(s: ScoutProbeState, reader: Any) -> Any:
    """The cached waypoint the probe is at, or None (unknown, not cached, or nothing to read before leaving)."""
    if reader is None or s.position is None or s.checked == s.position:
        return None
    known = reader.waypoints(s.system)
    return next((w for w in known.value if w.symbol == s.position), None) if known is not None else None


def yard_stale(reader: Any, market: str, now: datetime) -> bool:
    """Whether the ship prices of `market` are unknown or older than YARD_FRESH."""
    view = None if reader is None else reader.shipyard(market)
    return view is None or view.prices_at is None or now - view.prices_at >= YARD_FRESH


def yard_due(s: ScoutProbeState, ctx: StepContext) -> bool:
    reader = _reader(ctx)
    here = _here(s, reader)
    return here is not None and _is_shipyard(here) and yard_stale(reader, here.symbol, ctx.clock.now())


def here_due(s: ScoutProbeState, ctx: StepContext) -> ProbePhase | None:
    """What to read where the probe is before it leaves (HERE, HERE_SHIPYARD), or None."""
    reader = _reader(ctx)
    here = _here(s, reader)
    if here is not None and _is_marketplace(here) and _wanted(s, ctx, reader.market(here.symbol), here.symbol):
        return ProbePhase.HERE
    return ProbePhase.HERE_SHIPYARD if yard_due(s, ctx) else None


async def located(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    nav = finished_sub(s, FetchShipState).result.nav
    in_transit = nav.status == "IN_TRANSIT"
    s.position = nav.route.destination.symbol if in_transit else nav.waypointSymbol
    if in_transit and nav.route.arrival > ctx.clock.now():
        s.busy_until = nav.route.arrival  # read the destination once there
    return ProbePhase.TRAVEL


async def read_here(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.position, max_age=None), then=ProbePhase.HERE_DONE)


def _tried(s: ScoutProbeState, what: str, fetched: Any) -> bool:
    """Count a failed read before leaving (it is not retried at this stop); True if it succeeded."""
    if fetched.status is not Status.FAILED:
        s.failures_in_row = 0
        return True
    s.failures_in_row += 1
    s.last_problem = f"{what} {s.position} before leaving failed: {fetched.last_error}"
    if s.failures_in_row >= MAX_FAILURES_IN_ROW:
        raise ScoutError(f"{s.failures_in_row} failures in a row, last: {s.last_problem}")
    return False


async def here_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState, allow_failed=True)
    if _tried(s, "read of", fetched):
        s.reads += 1
        s.last_market, s.last_read_at = fetched.waypoint, fetched.fetched_at
        s.last_goods_priced = len(fetched.result.tradeGoods or [])
    if yard_due(s, ctx):
        return ProbePhase.HERE_SHIPYARD
    s.checked = s.position
    return ProbePhase.TRAVEL


async def read_here_shipyard(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    return Call(FetchShipyardState(system=s.system, waypoint=s.position, max_age=None),
                then=ProbePhase.HERE_SHIPYARD_DONE)


async def here_shipyard_done(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchShipyardState, allow_failed=True)
    if _tried(s, "shipyard read of", fetched):
        s.shipyard_reads += 1
        s.last_ships_priced = len(fetched.result.ships or [])
    s.checked = s.position
    return ProbePhase.TRAVEL
