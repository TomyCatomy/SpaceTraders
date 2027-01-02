"""A ScoutProbe's way through its markets: the next market (here, then never-read ones), the end of a round, re-cuts."""
from typing import Any

from actors.scout import ranked
from actors.scout.assign import _is_shipyard
from actors.scout.lean import measure_pace, round_spacing, skipped_markets
from actors.scout.peers import system_shares
from actors.scout.probe_state import ProbePhase, ScoutProbeState
from actors.scout.tiers import Tiers, tiers_of
from actors.scout.worth import idle_markets
from runtime.actor import Outcome, StepContext


def _reader(ctx: StepContext) -> Any:
    return getattr(ctx.cache, "reader", None)


def tiers_for(s: ScoutProbeState, ctx: StepContext) -> Tiers | None:
    """The refresh tiers, for a probe that may leave markets out (`reread`)."""
    return None if s.reread is None else tiers_of(ctx.supervisor)


def never_read(reader: Any, market: str, shipyard: bool) -> bool:
    """No prices of `market` in the cache yet (or, at a shipyard, no ship prices)."""
    view = reader.market(market)
    return view is None or view.prices_at is None or (shipyard and yard_never_read(reader, market))


def yard_never_read(reader: Any, shipyard: str) -> bool:
    """No ship prices of `shipyard` in the cache yet."""
    yard = reader.shipyard(shipyard)
    return yard is None or yard.prices_at is None


def next_market(s: ScoutProbeState, ctx: StepContext) -> str | None:
    """The first market of the rotation not done this round, in this order: the one the probe is at, never-read
    shipyards (no ship prices cached), never-read markets (no prices cached), then the rest in rotation order; None
    when the round is done."""
    left = [market for market in s.markets if market not in s.visited and market not in s.skipped]
    reader = _reader(ctx)

    def key(market: str) -> tuple[bool, bool, bool]:
        if reader is None:
            return market != s.position, True, True
        yard = market in s.shipyards and yard_never_read(reader, market)
        return market != s.position, not yard, not never_read(reader, market, False)
    left.sort(key=key)  # stable
    return left[0] if left else None


def recut(s: ScoutProbeState, ctx: StepContext) -> bool:
    """A balanced probe takes its share of the system's current split (`system_shares`); False if it has none left.
    Needs a Supervisor (the live probes) and a cache reader (the waypoints); without them the rotation stays."""
    reader = _reader(ctx)
    known = reader.waypoints(s.system) if s.balanced and reader is not None and ctx.supervisor is not None else None
    if known is None:
        return True
    live = [state for state in ctx.supervisor.running() if state.actor_id != s.actor_id] + [s]
    share = system_shares(s.system, known.value, live, skip=idle_markets(reader, known.value)).get(s.ship, [])
    if not share or set(share) == set(s.markets):
        return bool(share)
    s.markets, s.recuts = share, s.recuts + 1
    s.shipyards = [w.symbol for w in known.value if _is_shipyard(w) and w.symbol in share]
    s.visited = [market for market in s.visited if market in share]
    s.skipped = skipped_markets(s, reader, ctx.clock.now(), tiers_for(s, ctx))
    return True


def move_on(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    """Done with the current market (read or skipped): re-cut, then the next market, or end the round and wait for
    the next one. Ends (DONE) after `max_rounds`, or when a re-cut leaves the probe nothing."""
    here = s.current if s.arrived else None
    if here is not None:
        s.position = here
    if ranked.rules(s, ctx):
        return _ranked_next(s, ctx)
    s.visited.append(s.current)
    if not recut(s, ctx):
        s.last_problem = "no share left: the system's other probes scout every market"
        return None
    s.current = next_market(s, ctx)
    if s.current is None:
        if not _next_round(s, ctx):
            return None
        s.current = next_market(s, ctx)
    if s.current is None:  # nothing due: sleep on a left-out market (code without tiers would just fly there)
        s.current, s.arrived = s.skipped[0], False
        return ProbePhase.TRAVEL
    s.arrived = s.current == here
    return ProbePhase.READ if s.arrived else ProbePhase.TRAVEL


def _ranked_next(s: ScoutProbeState, ctx: StepContext) -> Outcome:
    ranked.finish(s, ctx.clock.now())
    if not recut(s, ctx) and s.station is None:  # a stationed probe needs no share
        s.last_problem = "no share left: the system's other probes scout every market"
        return None
    return ProbePhase.TRAVEL


def _next_round(s: ScoutProbeState, ctx: StepContext) -> bool:
    """Count the round; False after the last one. Else the next one starts once `refresh` has passed (longer after a
    lean round: `round_spacing`), leaving out what does not fit (`lean.py`)."""
    reader = _reader(ctx)
    tiers = tiers_for(s, ctx)
    spacing = round_spacing(s, reader, tiers)
    measure_pace(s, reader, ctx.clock.now())
    s.visited, s.rounds = [], s.rounds + 1
    if s.max_rounds is not None and s.rounds >= s.max_rounds:
        return False
    s.round_started = max(ctx.clock.now(), s.round_started + spacing)
    s.skipped = skipped_markets(s, reader, s.round_started, tiers)
    if s.round_started > ctx.clock.now():
        s.busy_until = s.round_started
    return True


def due_now(s: ScoutProbeState, ctx: StepContext) -> bool:
    """With no market chosen, or one left out: choose the next of the round, else of a round starting now. False while
    the tiers leave every market for later: the probe sleeps a round (`current` stays a left-out one)."""
    found = next_market(s, ctx)
    if found is None:
        s.visited, s.skipped = [], skipped_markets(s, _reader(ctx), ctx.clock.now(), tiers_for(s, ctx))
        found = next_market(s, ctx)
    s.current = found if found is not None else s.skipped[0]
    if found is None:
        s.round_started = s.busy_until = ctx.clock.now() + s.refresh
    return found is not None
