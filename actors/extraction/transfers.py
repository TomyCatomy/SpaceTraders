"""Which transfer to make next at a site, and which waiting transports to send off: from the legs' live nodes."""
from typing import Any

from actors.extraction.holding import kept_of, pick, to_store, wanted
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
        if (t := _site_transfer(s, site, site_nodes(s, ctx, site))) is not None:
            return t
    return None


def held_stock(s: ExtractionState, ctx: StepContext) -> dict[str, dict[str, int]]:
    """Site -> the goods its store holds now (kept goods and whatever buffers there), for the views and departures."""
    nodes = {site.waypoint: stand_node(s, ctx, site.store, ready=False) for site in s.sites if site.store}
    return {wp: node.goods() for wp, node in nodes.items() if node is not None and node.goods()}


def _site_transfer(s: ExtractionState, site: SiteSpec, nodes: dict[str, Any]) -> dict[str, Any] | None:
    """Store -> transport first, then extractor -> transport, then extractor -> store. The transport with the least
    room left is filled first, so it leaves soonest. Kept goods (holding.py) go to the store, and out of it only to
    a transport that carries them to a diversion; where the store is full the extractor holds them (`hold_kept`)
    and only what it has no room for goes to a transport (backup transport)."""
    store, givers, takers = nodes["store"], nodes["givers"], nodes["takers"]
    kept = kept_of(site)
    taker = min(takers, key=lambda n: (free_room(n), n.ship), default=None)
    want = wanted(s.diversions, taker) if taker is not None else {}
    if taker is not None and store is not None and (p := pick(store.goods(), want, kept)):
        return _move(store, taker, *p)
    if taker is not None:
        for giver in givers:
            if p := pick(giver.goods(), want, _bound(giver, kept)):
                return _move(giver, taker, *p)
    if store is not None and free_room(store) > 0:
        for giver in givers:
            if p := to_store(giver.goods(), _bound(giver, kept)):
                return _move(giver, store, *p)
    return None


def _bound(giver: SiteStandState, kept: set[str]) -> set[str]:
    """The kept goods a giver passes on to the store (not the ones its extractor holds itself)."""
    return kept - set(giver.keeping) if giver.role is SiteRole.GIVE else set()


async def hold_kept(ctx: StepContext, s: ExtractionState) -> None:
    """Where a site's store is full, its extractors hold their kept goods themselves (up to the room they keep for
    one more extraction; what is beyond goes by the good's backup). Writes the legs' stand-bys; no request."""
    for site in s.sites:
        nodes = site_nodes(s, ctx, site)
        if nodes["store"] is None or free_room(nodes["store"]) > 0:
            continue
        for giver in nodes["givers"]:
            held = [g for g in site.keep if giver.cargo.get(g, 0) > 0 and g not in giver.keeping]
            if giver.role is SiteRole.GIVE and held:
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
        store = nodes["store"]
        if (store is None or not _outgoing(store, site)) and not nodes["givers"] and not _producing(s, site):
            out += [n.ship for n in nodes["takers"]]
    return out


def _producing(s: ExtractionState, site: SiteSpec) -> bool:
    return any(e in s.legs for e in site.extractors)


def drained_retirees(s: ExtractionState, ctx: StepContext) -> list[str]:
    """Retiring stores standing by with nothing left to give: released, so their leg ends."""
    return [r for site in s.sites for r in site.retiring
            if (n := stand_node(s, ctx, r, ready=False)) is not None and n.role is SiteRole.STORE and not n.goods()]


def _outgoing(store: SiteStandState, site: SiteSpec) -> bool:
    """The store holds something a transport takes (not the goods the site keeps)."""
    return any(g not in kept_of(site) for g in store.goods())
