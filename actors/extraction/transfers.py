"""Which transfer to make next at a site, and which waiting transports to send off: from the legs' live nodes."""
from typing import Any

from actors.extraction.holding import kept_of, pick, wanted
from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState, set_keeping
from actors.extraction.state import ExtractionState
from actors.multi_step import StandPhase
from actors.supply import free_room
from runtime.actor import StepContext


def stand_node(s: ExtractionState, ctx: StepContext, ship: str | None, ready: bool = True) -> SiteStandState | None:
    """The ship's running leg's active stand-by node, if it is one (and, with `ready`, waiting at the site)."""
    leg = s.legs.get(ship) if ship else None
    state = ctx.supervisor.get(leg) if leg and ctx.supervisor is not None else None
    if state is None or state.finished:
        return None
    node = state.active_path()[-1]
    if not isinstance(node, SiteStandState) or node.over():
        return None
    return node if not ready or (node.ready and node.phase is StandPhase.WAIT) else None


def site_nodes(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> dict[str, Any]:
    """The site's ready nodes: extractors giving and transports taking (by role)."""
    takers = [n for t in s.transports if s.heading.get(t) == site.waypoint
              and (n := stand_node(s, ctx, t)) is not None and n.role is SiteRole.TAKE and free_room(n) > 0]
    givers = [n for e in site.extractors if (n := stand_node(s, ctx, e)) is not None and n.role is SiteRole.GIVE]
    return {"givers": givers, "takers": takers}


def pick_transfer(s: ExtractionState, ctx: StepContext) -> dict[str, Any] | None:
    for site in s.sites:
        if (t := _site_transfer(s, site, site_nodes(s, ctx, site))) is not None:
            return t
    return None


def _site_transfer(s: ExtractionState, site: SiteSpec, nodes: dict[str, Any]) -> dict[str, Any] | None:
    """Extractor -> transport, the transport with the least room left first, so it leaves soonest. Kept goods
    (holding.py) stay with their extractor, but for one that carries them to a diversion or has no room for them
    (backup transport)."""
    taker = min(nodes["takers"], key=lambda n: (free_room(n), n.ship), default=None)
    if taker is None:
        return None
    want = wanted(s.diversions, taker)
    for giver in nodes["givers"]:
        if p := pick(giver.goods(), want, bound_to(giver, kept_of(site))):
            return _move(giver, taker, *p)
    return None


def bound_to(giver: SiteStandState, kept: set[str]) -> set[str]:
    """Kept goods a giver does not hand over although it offers them (a leg built before it was told to hold them)."""
    return kept - set(giver.keeping)


async def hold_kept(ctx: StepContext, s: ExtractionState) -> None:
    """Extractors hold their kept goods themselves (up to the room they keep for one more extraction; what is
    beyond goes by the good's backup). Writes the legs' stand-bys; no request."""
    for site in s.sites:
        for giver in site_nodes(s, ctx, site)["givers"]:
            held = [g for g in site.keep if giver.cargo.get(g, 0) > 0 and g not in giver.keeping]
            if held:
                keeping = [g for g in site.keep if g in {*giver.keeping, *held}]
                await ctx.supervisor.update(s.legs[giver.ship], set_keeping(giver.ship, keeping))


def _move(giver: SiteStandState, receiver: SiteStandState, good: str, units: int) -> dict[str, Any]:
    return {"giver": giver.ship, "receiver": receiver.ship, "good": good, "units": min(units, free_room(receiver))}


def idle_takers(s: ExtractionState, ctx: StepContext) -> list[str]:
    """Transports waiting at a site where nothing is left to give them and nothing more will come (no extractor of
    the site has a running leg): they go with what they hold. Otherwise they wait until full."""
    out = []
    for site in s.sites:
        nodes = site_nodes(s, ctx, site)
        if not nodes["givers"] and not any(e in s.legs for e in site.extractors):
            out += [n.ship for n in nodes["takers"]]
    return out
