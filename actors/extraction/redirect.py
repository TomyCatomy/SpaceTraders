"""Sending a waiting transport over from a site with nothing to take to one whose cargo waits for a transport."""
from actors.extraction.departure import leg_node
from actors.extraction.sale import hauls
from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import ExtractionState
from actors.extraction.transfers import _bound, kept_of, site_nodes
from actors.sell import SellCargoState
from actors.sequence import SequenceState
from actors.supply import free_room
from runtime.actor import StepContext
from runtime.parts import apply_to_parts, wake
from runtime.state import BaseState


def follow_takers(s: ExtractionState, ctx: StepContext) -> None:
    """A transport's stand-by says which site it serves: after a restart between a redirect and this actor's commit,
    `heading` follows it."""
    for ship in s.transports:
        node = leg_node(s, ctx, ship)
        if isinstance(node, SiteStandState) and node.role is SiteRole.TAKE:
            s.heading[ship] = node.at


async def send_over(ctx: StepContext, s: ExtractionState) -> None:
    """One transport per step goes, keeping its cargo, to another site, the emptiest first: from a site with nothing
    to give it to the one with the most cargo no transport on its way covers (enough to fill it, or blocking the
    site: a full store, or givers without one). Failing that, a blocked site with no transport coming gets one from a
    site that is not blocked, even one waiting there for a diverted good."""
    nodes = {site.waypoint: site_nodes(s, ctx, site) for site in s.sites}
    takers = [(n, wp) for wp, at in nodes.items() for n in at["takers"] if n.ship not in s.leaving]
    reserved = {ship for d in s.diversions for ship in d.reserved}  # loads a particular good where it is
    idle = [(n, wp) for n, wp in takers if n.ship not in reserved and not _waiting(nodes[wp], s.site_of(wp))]
    spare = [(n, wp) for n, wp in takers if not _blocked(nodes[wp], s.site_of(wp))]
    for movable, wanted in ((idle, _due), (spare, _starved)):
        for taker, here in sorted(movable, key=lambda i: (-free_room(i[0]), i[0].ship)):
            due = [(units, site.waypoint, site) for site in s.sites if site.waypoint != here and hauls(s, site)
                   and (units := wanted(s, ctx, site, nodes[site.waypoint], free_room(taker)))]
            if due:
                _, waypoint, site = max(due, key=lambda d: d[:2])
                await ctx.supervisor.update(s.legs[taker.ship], _go_to(taker.ship, site))
                s.heading[taker.ship] = waypoint
                return


def _waiting(nodes: dict, site: SiteSpec) -> int:
    """Units the site's ready store and givers have for a transport now."""
    store = nodes["store"]
    goods = [(store.goods(), kept_of(site))] if store is not None else []
    goods += [(g.goods(), _bound(g, kept_of(site))) for g in nodes["givers"]]
    return sum(n for held, kept in goods for good, n in held.items() if good not in kept)


def _blocked(nodes: dict, site: SiteSpec) -> int:
    """The site's waiting units if it cannot take more until a transport comes, else 0."""
    store = nodes["store"]
    full = free_room(store) <= 0 if store is not None else bool(nodes["givers"])
    return _waiting(nodes, site) if full else 0


def _committed(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> int:
    return sum(_coming(s, ctx, t) for t in s.transports if s.heading.get(t) == site.waypoint)


def _due(s: ExtractionState, ctx: StepContext, site: SiteSpec, nodes: dict, room: int) -> int:
    """The site's uncovered waiting units if they call for a transport with `room`, else 0."""
    committed = _committed(s, ctx, site)
    units = _waiting(nodes, site) - committed
    return units if units > 0 and (units >= room or (_blocked(nodes, site) and not committed)) else 0


def _starved(s: ExtractionState, ctx: StepContext, site: SiteSpec, nodes: dict, room: int) -> int:
    """The waiting units of a blocked site with extractors and no transport coming, else 0."""
    units = _blocked(nodes, site) if site.extractors else 0
    return units if units and room > 0 and not _committed(s, ctx, site) else 0


def _coming(s: ExtractionState, ctx: StepContext, ship: str) -> int:
    """The room of a transport still on its way to load, or loading (not one that left to sell)."""
    leg = s.legs.get(ship)
    state = ctx.supervisor.get(leg) if leg else None
    if state is None or state.finished or any(isinstance(n, (SellCargoState, SequenceState))
                                              for n in state.active_path()):
        return 0
    node = leg_node(s, ctx, ship)
    if isinstance(node, SiteStandState) and node.cargo_capacity:
        return max(0, free_room(node))
    return max(0, s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values()))


def _go_to(ship: str, site: SiteSpec):
    """A `Supervisor.update` change: the waiting transport's stand-by moves to `site` (it flies there, holding what
    it has)."""
    def change(node: BaseState) -> None:
        if isinstance(node, SiteStandState) and node.ship == ship and node.sub is None and not node.finished:
            node.at, node.drift_escape, node.ready = site.waypoint, site.drift, False
            wake(node)
    return apply_to_parts(SiteStandState, change)
