"""The `Supervisor.update` changes ExtractionControl applies to a running Extraction: add, remove and move ships."""
from collections.abc import Callable
from dataclasses import dataclass, field

from actors.extract import MINE, SIPHON
from actors.extraction.refusals import StoreNeedsTransport
from actors.extraction.site import TRANSPORT, SiteSpec
from actors.extraction.state import ExtractionState
from actors.multi_ship import AllocationError, NotAPool, ShipAlreadyHeld, ShipNotHeld
from actors.supply import WAKE
from runtime.leases import ship_lease
from runtime.state import BaseState

ROLES = ("extractor", "transport", "store", "surveyor")


class NotAnExtraction(NotAPool):
    """The actor is not a running extraction (or is winding down)."""


def running_extraction(state: BaseState) -> ExtractionState:
    if not isinstance(state, ExtractionState):
        raise NotAnExtraction(f"actor {state.actor_id} is a {state.kind}, not an extraction")
    if state.finished or state.stopping:
        raise NotAnExtraction(f"extraction {state.actor_id} has finished or is stopping")
    return state


def _look_now(s: ExtractionState) -> None:
    if s.sub is None:
        s.busy_until, s.awaiting_nudge = WAKE, False


@dataclass
class AddRole:
    """Lease `ships` for the extraction and give them `role` (at `site`; an extractor's new site is made with
    `mode` and `sale` (default transport; here and auto sell at `sell_at`, found by the caller) and `drift` (a far
    site: set on the site, new or not). A new store or surveyor replaces the site's one, which retires: gives its
    cargo away, then leaves. An existing site keeps its `sale` (SetSale changes it)."""
    leases: Callable[[ExtractionState, set[str]], None]
    role: str
    ships: list[str]
    site: str | None = None
    mode: str | None = None
    sale: str | None = None
    sell_at: list[str] = field(default_factory=list)
    drift: bool = False  # the site's trips need it (reach.py); an existing site gets it too

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        site = self.check(s)
        self.leases(s, s.tree_claims() | {ship_lease(x) for x in self.ships})
        if site is not None and site not in s.sites:
            s.sites = [*s.sites, site]
        self.apply(s, site)
        s.unread = [*s.unread, *self.ships]
        _look_now(s)

    def check(self, s: ExtractionState) -> SiteSpec | None:
        if self.role not in ROLES:
            raise AllocationError(f"role must be one of {ROLES}, not {self.role!r}")
        taken = sorted(set(self.ships) & set(s.all_ships() + s.offered))
        if taken:
            raise ShipAlreadyHeld(f"already in extraction {s.actor_id}: {taken}")
        if self.role == "transport":
            return None
        if self.site is None:
            raise AllocationError(f"a {self.role} needs a site")
        if self.role != "extractor" and len(self.ships) != 1:
            raise AllocationError(f"a site has one {self.role}: give one ship")
        return self._site(s)

    def _site(self, s: ExtractionState) -> SiteSpec:
        site = s.site_of(self.site)
        if site is None and self.role != "extractor":
            raise AllocationError(f"no site {self.site} in extraction {s.actor_id} (add an extractor there first)")
        if site is None:
            return new_site(self.site, _mode(self.mode or MINE), self.sale or TRANSPORT, self.sell_at, self.drift)
        if self.mode is not None and _mode(self.mode) != site.mode:
            raise AllocationError(f"site {site.waypoint} is a {site.mode} site")
        if self.sale is not None and self.sale != site.sale:
            raise AllocationError(f"site {site.waypoint} sells {site.sale} (change it with the site's sale)")
        if self.role == "surveyor" and site.mode != MINE:
            raise AllocationError("only MINE sites have a surveyor")
        if self.role == "store" and site.self_selling():
            raise StoreNeedsTransport(s.actor_id, site, self.ships)
        return site

    def apply(self, s: ExtractionState, site: SiteSpec | None) -> None:
        if site is not None:
            site.drift = site.drift or self.drift
        if site is None:
            s.transports = [*s.transports, *self.ships]
        elif self.role == "extractor":
            site.extractors = [*site.extractors, *self.ships]
        else:
            old = getattr(site, self.role)
            if old is not None:
                retire(s, site, old)
            setattr(site, self.role, self.ships[0])
            site.want_store = site.want_store or self.role == "store"


def new_site(waypoint: str, mode: str, sale: str, sell_at: list[str], drift: bool = False) -> SiteSpec:
    try:
        return SiteSpec(waypoint=waypoint, mode=mode, want_store=False, sale=sale.lower(), sell_at=list(sell_at),
                        drift=drift)
    except ValueError as error:
        raise AllocationError(str(error)) from error


def _mode(mode: str) -> str:
    if mode.upper() not in (MINE, SIPHON):
        raise AllocationError(f"mode must be MINE or SIPHON, not {mode!r}")
    return mode.upper()


def retire(s: ExtractionState, site: SiteSpec, ship: str) -> None:
    """A store or surveyor leaves its role: retiring (a store gives its cargo away first), then it leaves."""
    if site.store == ship:
        site.store, site.want_store = None, False
    if site.surveyor == ship:
        site.surveyor = None
    site.retiring = [*site.retiring, ship]
    s.leaving[ship] = None


@dataclass
class Remove:
    """Take `ships` out: each finishes its cycle (a transport sells what it holds, a store gives its cargo away),
    then leaves. `finishing`: those with a running leg."""
    ships: list[str]
    finishing: list[str] = field(default_factory=list)

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        missing = sorted(set(self.ships) - set(s.all_ships()))
        if missing:
            raise ShipNotHeld(f"not in extraction {s.actor_id}: {missing}")
        for ship in self.ships:
            site = next((x for x in s.sites if ship in (x.store, x.surveyor)), None)
            if site is not None:
                retire(s, site, ship)
            s.leaving[ship] = None
        self.finishing[:] = [ship for ship in self.ships if ship in s.legs]
        _look_now(s)
