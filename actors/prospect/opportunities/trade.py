"""Trade routes within and between every known system, from known prices (pure over a CacheReader)."""
from datetime import datetime, timedelta
from typing import Any, Iterable

from actors.jump import DEFAULT_JUMP_COOLDOWN, JumpLink, known_links, link_between, multi_jump_links, system_of
from actors.prospect.opportunities.cycle import Cycle, route_cycle
from actors.prospect.opportunities.models import TradeProspect
from actors.prospect.opportunities.reach import ship_reach, with_reach
from actors.prospect.score import ShipSpec, plan_routes
from actors.trade import (
    PRICE_STEP,
    Quote,
    TradePlan,
    adjusted,
    cached_quotes,
    ledger_flows,
    pending_flows,
    trade_coords,
)

DEFAULT_MAX_JUMPS = 2  # gate paths priced between two systems: one jump, or two through a middle system


def trade_links(reader: Any, cooldown: int = DEFAULT_JUMP_COOLDOWN,
                max_jumps: int = DEFAULT_MAX_JUMPS) -> list[JumpLink]:
    """Every known built link of every known system, plus paths of up to `max_jumps` jumps."""
    return multi_jump_links(known_links(reader, reader.known_systems(), cooldown), max_jumps)


def trade_prospects(reader: Any, now: datetime, ship: ShipSpec, system: str | None = None,
                    max_age: timedelta | None = None, kind: str | None = None, links: list[JumpLink] | None = None,
                    running: Iterable[Any] = (), at_ship: str | None = None,
                    rank: str = "cycle") -> list[TradeProspect]:
    """Every paying route, best per hour first: within each system, and between systems our cached gates link
    (`links`, default `trade_links`), net of ANTIMATTER and with cooldowns as time. Quotes are moved by our own
    trades since they were read and by the `running` trade actors' pending plans (actors/trade/impact.py), then
    priced by `plan_routes` (volume limits and our price impact as plan_trades models them). `system`: only routes
    buying or selling there; `kind`: intra / inter. `at_ship`: a cached ship of ours; each route then has the
    one-off trip from its position to the buy market (`reach_seconds`, `reach_cost`, flown with that ship's own
    speed and tank) and `first_cycle_per_hour`; rank "first_cycle" orders by that instead of the repeating rate
    (UnknownShip / NoShipPosition from reach.py for a ship the cache cannot place)."""
    reach = None if at_ship is None else ship_reach(reader, at_ship)
    links = trade_links(reader) if links is None else links
    systems = _systems(reader, system, links)
    since = None if max_age is None else now - max_age
    quotes = [q for s in systems for q in cached_quotes(reader, s, since)]
    if not quotes:
        return []
    flows = ledger_flows(reader, min(q.at for q in quotes)) + pending_flows(running, "")
    quotes = adjusted(quotes, flows, PRICE_STEP)
    plans = plan_routes(quotes, trade_coords(reader, systems, {}), ship, links or None)
    coords = trade_coords(reader, systems, {})
    cycles = [(p, route_cycle(p, coords, ship.speed, ship.fuel_capacity, links or None)) for p in plans]
    found = [_prospect(p, c, _ages(quotes), links, now) for p, c in cycles if c is not None]
    if reach is not None:
        found = with_reach(reader, reach, found, systems, links)
    found.sort(key=first_cycle_key if rank == "first_cycle" else cycle_key)
    return [t for t in found if (system is None or system in (t.buy_system, t.sell_system))
            and (kind is None or t.kind == kind)]


def cycle_key(t: TradeProspect) -> tuple[float, int]:
    """By the repeating cycle, not the leg."""
    return -t.credits_per_hour, -t.credits_per_trip


def first_cycle_key(t: TradeProspect) -> tuple:
    """By the first cycle from the ship; routes it cannot reach last, in the repeating order."""
    return (t.first_cycle_per_hour is None, -(t.first_cycle_per_hour or 0), *cycle_key(t))


def _systems(reader: Any, system: str | None, links: list[JumpLink]) -> list[str]:
    """Every known system, or `system` and those its links reach."""
    if system is None:
        return reader.known_systems()
    return sorted({system, *(link.systems[1] for link in links if link.systems[0] == system),
                   *(link.systems[0] for link in links if link.systems[1] == system)})


def _ages(quotes: list[Quote]) -> dict[tuple[str, str], datetime]:
    return {(q.market, q.good): q.at for q in quotes}


def _prospect(plan: TradePlan, cycle: Cycle, ages: dict[tuple[str, str], datetime], links: list[JumpLink],
              now: datetime) -> TradeProspect:
    a, b = system_of(plan.buy_market), system_of(plan.sell_market)
    link = None if a == b else link_between(links, a, b)
    jumps = 0 if link is None else link.jumps
    oldest = min(ages[(plan.buy_market, plan.good)], ages[(plan.sell_market, plan.good)])
    return TradeProspect(kind="intra" if a == b else "inter", buy_system=a, sell_system=b, jumps=jumps,
                         description=_describe(plan, cycle, jumps), credits_per_trip=cycle.credits_per_cycle,
                         leg_profit=plan.profit, return_cost=cycle.return_cost, trip_seconds=cycle.cycle_seconds,
                         leg_seconds=cycle.leg_seconds, return_seconds=cycle.return_seconds,
                         cycle_seconds=cycle.cycle_seconds, credits_per_hour=cycle.credits_per_hour,
                         oldest_price_at=oldest, data_age_seconds=round((now - oldest).total_seconds(), 1), plan=plan)


def _describe(plan: TradePlan, cycle: Cycle, jumps: int) -> str:
    text = (f"{plan.units} {plan.good}: buy at {plan.buy_market} for {plan.buy_price}, sell at {plan.sell_market} "
            f"for {plan.sell_price}")
    if jumps:
        text += f", {jumps} jump{'s' if jumps > 1 else ''} ({plan.jump_cost} ANTIMATTER)"
    return (f"{text}: {cycle.credits_per_cycle} per round trip of {cycle.cycle_seconds / 60:.1f} min "
            f"(back {cycle.return_seconds / 60:.1f} min, {cycle.return_cost} to return)")
