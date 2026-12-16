"""The `Supervisor.update` changes that move extractors of a running Extraction and change a site's settings."""
from dataclasses import dataclass, field

from actors.extraction.changes import AddRole, Remove, _look_now, running_extraction
from actors.extraction.site import SiteSpec
from actors.multi_ship import AllocationError, ShipNotHeld
from runtime.state import BaseState


@dataclass
class MoveExtractors:
    """Extractors go to the site at `waypoint` (made with `mode` and `sale`, without a store, if new; here and auto
    sell at `sell_at`; `drift`: a far site) once their cycle ends."""
    ships: list[str]
    waypoint: str
    mode: str | None = None
    sale: str | None = None
    sell_at: list[str] = field(default_factory=list)
    drift: bool = False  # the site's trips need it (reach.py): set on the site, new or not

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        wrong = sorted(set(self.ships) - set(s.extractors()) | set(self.ships) & set(s.leaving))
        if wrong:
            raise ShipNotHeld(f"not extractors staying in extraction {s.actor_id}: {wrong}")
        target = AddRole(lambda *_: None, "extractor", [], self.waypoint, self.mode, self.sale, self.sell_at,
                         self.drift)._site(s)
        if any(ship in target.extractors for ship in self.ships):
            raise AllocationError(f"already extracting at {self.waypoint}")
        target.drift = target.drift or self.drift
        if target not in s.sites:
            s.sites = [*s.sites, target]
        s.leaving.update({ship: self.waypoint for ship in self.ships})
        _look_now(s)


@dataclass
class SetSale:
    """The site's `sale` from each extractor's next cycle (a running leg ends as it was built, a sale included).
    Here and auto need `sell_at` (found by the caller where the site has none); a site with a store cannot sell
    itself (remove the store first). Extractors waiting for a transport at a site that now sells itself are released
    (the actor's next step) and sell what they hold in their next cycle."""
    waypoint: str
    sale: str
    sell_at: list[str] = field(default_factory=list)

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        site = s.site_of(self.waypoint)
        if site is None:
            raise AllocationError(f"no site {self.waypoint} in extraction {s.actor_id}")
        try:
            new = SiteSpec.model_validate(site.model_dump() | {"sale": self.sale.lower(),
                                                                "sell_at": site.sell_at or list(self.sell_at)})
        except ValueError as error:
            raise AllocationError(str(error)) from error
        site.sale, site.sell_at, site.want_store = new.sale, new.sell_at, new.want_store
        _look_now(s)


@dataclass
class SetSite:
    """The site's `keep` (goods held in its store, not sold) and `prefer_goods` (the surveyor's goods), as given;
    each takes effect from the next leg that reads it (the extractors' next cycle, the surveyor's next survey)."""
    waypoint: str
    keep: list[str] | None = None
    prefer_goods: list[str] | None = None

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        site = s.site_of(self.waypoint)
        if site is None:
            raise AllocationError(f"no site {self.waypoint} in extraction {s.actor_id}")
        if self.keep is not None:
            site.keep = list(dict.fromkeys(g.upper() for g in self.keep))
        if self.prefer_goods is not None:
            site.prefer_goods = list(dict.fromkeys(g.upper() for g in self.prefer_goods))
        _look_now(s)


@dataclass
class RemoveSite:
    """Wind the site at `waypoint` down: its extractors are removed (each finishes its cycle), then its store gives
    its cargo away and leaves with the surveyor, and the site is dropped (closing.py). `finishing`: extractors still
    in a cycle."""
    waypoint: str
    finishing: list[str] = field(default_factory=list)

    def __call__(self, state: BaseState) -> None:
        s = running_extraction(state)
        site = s.site_of(self.waypoint)
        if site is None:
            raise AllocationError(f"no site {self.waypoint} in extraction {s.actor_id}")
        if self.waypoint in s.leaving.values():
            raise AllocationError(f"extractors are moving to {self.waypoint}: remove them first")
        ships = [e for e in site.extractors if e not in s.leaving]
        if not ships:
            raise AllocationError(f"site {self.waypoint} is already being wound down")
        Remove(ships, self.finishing)(s)
