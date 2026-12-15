"""Borrowed ships: lent ships become stores (sites that want one and have none first), then transports."""
from actors.extraction.state import ExtractionState
from runtime.actor import StepContext
from runtime.leases import ship_lease


def take_offered(s: ExtractionState, ctx: StepContext) -> bool:
    """The lent ships that are free join (leased with this step's commit); ones still leased by their lender's
    ending copy wait for a later step. True if any joined (their holds are then read)."""
    leases = getattr(ctx.supervisor, "leases", None)
    free = [ship for ship in s.offered
            if leases is None or not leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)})]
    for ship in free:
        site = next((site for site in s.sites if site.store is None and site.want_store), None)
        if site is not None:
            site.store = ship
        else:
            s.transports = [*s.transports, ship]
    s.offered = [ship for ship in s.offered if ship not in free]
    s.borrowed = [*s.borrowed, *free]
    return bool(free)
