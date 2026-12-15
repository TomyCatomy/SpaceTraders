"""Which transfer to make next at a site, and which waiting transports to send off: from the legs' live nodes."""
from typing import Any

from actors.extraction.site import SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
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
    """The site's ready nodes: the store, extractors giving and retiring stores with cargo (givers), transports
    taking (by role)."""
    takers = [n for t in s.transports if s.heading.get(t) == site.waypoint
              and (n := stand_node(s, ctx, t)) is not None and n.role is SiteRole.TAKE and free_room(n) > 0]
    givers = [n for e in site.extractors if (n := stand_node(s, ctx, e)) is not None and n.role is SiteRole.GIVE]
    givers += [n for r in site.retiring if (n := stand_node(s, ctx, r)) is not None and n.role is SiteRole.STORE
               and n.goods()]
    store = stand_node(s, ctx, site.store)
    return {"store": store if store is not None and store.role is SiteRole.STORE else None,
            "givers": givers, "takers": takers}


def pick_transfer(s: ExtractionState, ctx: StepContext) -> dict[str, Any] | None:
    for site in s.sites:
        if (t := _site_transfer(site_nodes(s, ctx, site))) is not None:
            return t
    return None


def _site_transfer(nodes: dict[str, Any]) -> dict[str, Any] | None:
    """Store -> transport first, then extractor -> transport, then extractor -> store. The transport with the least
    room left is filled first, so it leaves soonest."""
    store, givers, takers = nodes["store"], nodes["givers"], nodes["takers"]
    taker = min(takers, key=lambda n: (free_room(n), n.ship), default=None)
    if taker is not None and store is not None and store.goods():
        return _move(store, taker)
    if taker is not None and givers:
        return _move(givers[0], taker)
    if store is not None and givers and free_room(store) > 0:
        return _move(givers[0], store)
    return None


def _move(giver: SiteStandState, receiver: SiteStandState) -> dict[str, Any]:
    goods = giver.goods()
    good = max(goods, key=lambda g: (goods[g], g))
    return {"giver": giver.ship, "receiver": receiver.ship, "good": good,
            "units": min(goods[good], free_room(receiver))}


def idle_takers(s: ExtractionState, ctx: StepContext) -> list[str]:
    """Transports waiting at a site where nothing is left to give them and nothing more will come (no extractor of
    the site has a running leg): they go with what they hold. Otherwise they wait until full."""
    out = []
    for site in s.sites:
        nodes = site_nodes(s, ctx, site)
        store = nodes["store"]
        if (store is None or not store.goods()) and not nodes["givers"] and not _producing(s, site):
            out += [n.ship for n in nodes["takers"]]
    return out


def _producing(s: ExtractionState, site: SiteSpec) -> bool:
    return any(e in s.legs for e in site.extractors)


def drained_retirees(s: ExtractionState, ctx: StepContext) -> list[str]:
    """Retiring stores standing by with nothing left to give: released, so their leg ends."""
    return [r for site in s.sites for r in site.retiring
            if (n := stand_node(s, ctx, r, ready=False)) is not None and n.role is SiteRole.STORE and not n.goods()]
