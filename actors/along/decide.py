"""What a stop should do now, from the known prices (pure but for reading the cache, the ledger and the plans)."""
from actors.along.legs import riding, route
from actors.along.plan import PRICE_MAX_AGE, Deal
from actors.along.state import RouteStopState
from actors.along.stops import worthwhile
from actors.trade import PRICE_STEP, Quote, adjusted, cached_quotes, ledger_flows, merge_quotes, pending_flows
from actors.travel.lots import Lot
from runtime.actor import StepContext


def known_quotes(s: RouteStopState, ctx: StepContext) -> dict[tuple[str, str], Quote]:
    reader = getattr(ctx.cache, "reader", None)
    since = ctx.clock.now() - PRICE_MAX_AGE
    quotes = merge_quotes(cached_quotes(reader, s.system, since), s.quotes.values())
    running = ctx.supervisor.running() if ctx.supervisor is not None else []
    nodes = [node for state in running for node in state.walk() if node.actor_id != s.actor_id]
    flows = ledger_flows(reader, since) + pending_flows(nodes, s.actor_id)
    return {(q.market, q.good): q for q in adjusted(quotes, flows, PRICE_STEP) if q.at >= since}


def due(s: RouteStopState) -> list[Lot]:
    """Lots to sell here: planned here, or whose market is no longer ahead."""
    ahead = {hop.waypoint for hop in s.ahead} - {s.here}
    return [lot for lot in s.lots if lot.sell_at == s.here or lot.sell_at not in ahead]


def deals(s: RouteStopState, ctx: StepContext) -> tuple[list[str], list[Deal]]:
    """(stops, the deals worth making from here on)."""
    stops, room = route(s.here, s.ahead, s.fuel, s.capacity, s.others)
    quotes = known_quotes(s, ctx)
    quotes = {(m, g): q for (m, g), q in quotes.items() if m in s.markets or m == s.here}
    settings = ctx.trade_settings
    threshold = 1 if settings is None else settings.min_stop_profit()
    fixed = {lot.sell_at for lot in s.lots} | ({s.here} if s.bought else set())
    sold: dict[tuple[str, str], int] = {}
    for lot in s.lots:
        sold[(lot.sell_at, lot.good)] = sold.get((lot.sell_at, lot.good), 0) + lot.units
    return stops, worthwhile(threshold, fixed, quotes=quotes, stops=stops, room=riding(room, stops, s.lots),
                             exclude=set(s.foreign) | set(s.unfunded), bought=s.bought, sold=sold)
