"""SiteSpec: one extraction site, its ships by role, and what the site keeps."""
from datetime import timedelta

from pydantic import BaseModel, model_validator

from actors.extract import MINE

DEFAULT_SURVEYS = 3  # valid surveys a site's surveyor keeps in stock
SURVEY_VALIDITY = timedelta(minutes=10)  # a survey counts as in stock while valid this much longer

# Who sells a site's yield (sale.py): TRANSPORT, the store and the transports; the extractors themselves: HERE at
# `sell_at` (markets next to the site), BEST at the best known markets (a sale route, may travel), or AUTO (here
# unless the best route nets AUTO_MARGIN more per unit, sale.py).
TRANSPORT, HERE, BEST, AUTO = "transport", "here", "best", "auto"
SALE_MODES = (TRANSPORT, HERE, BEST, AUTO)


class SiteSpec(BaseModel):
    waypoint: str
    mode: str = MINE  # MINE (an asteroid) or SIPHON (a gas giant)
    extractors: list[str] = []  # empty only while ships are being moved in or out
    store: str | None = None  # the ship parked there that buffers the yield (None: borrowed, or none lent yet)
    want_store: bool = True  # without `store`, borrow one (false: the site runs without a store)
    surveyor: str | None = None  # keeps `surveys` valid surveys of the site in stock (MINE only)
    surveys: int = DEFAULT_SURVEYS
    prefer_goods: list[str] = []  # the surveyor keeps `surveys` valid surveys with one of these goods (empty: any)
    keep: list[str] = []  # goods held in the store, not sold (holding.py); sold again where the store is full
    drift: bool = False  # far site: its ships' trips there keep only the fuel to DRIFT out where no CRUISE escape fits
    min_value: float | None = None  # keep mined goods worth at least this per unit (None: from `min_value_share`)
    retiring: list[str] = []  # a replaced or removed store or surveyor: gives its cargo away, then leaves
    sale: str = TRANSPORT  # SALE_MODES; anything but TRANSPORT: no store, the extractors sell their own cargo
    sell_at: list[str] = []  # the markets next to the site (sell_here.py), checked when HERE or AUTO was set

    @model_validator(mode="after")
    def _check(self) -> "SiteSpec":
        if self.sale not in SALE_MODES:
            raise ValueError(f"sale must be one of {SALE_MODES}, not {self.sale!r}")
        if self.self_selling() and self.store is not None:
            raise ValueError(f"site {self.waypoint} sells {self.sale}: no store (its extractors sell themselves)")
        if self.sale in (HERE, AUTO) and not self.sell_at:
            raise ValueError(f"site {self.waypoint} sells {self.sale}: it needs the markets to sell at (sell_at)")
        if self.self_selling():
            self.want_store = False
        return self

    def self_selling(self) -> bool:
        """The extractors sell their own cargo (no store, no transport for the site)."""
        return self.sale != TRANSPORT

    def ships(self) -> list[str]:
        return [*self.extractors, *([self.store] if self.store else []), *([self.surveyor] if self.surveyor else []),
                *self.retiring]

    def crew(self) -> list[str]:
        """The ships that go when the site is wound down: extractors, store and surveyor (not the retiring)."""
        return [*self.extractors, *([self.store] if self.store else []), *([self.surveyor] if self.surveyor else [])]

    def keep_above(self, values: dict[str, float], share: float) -> float:
        """The least net value per unit worth keeping: `min_value`, else `share` x the best good's value."""
        if self.min_value is not None:
            return self.min_value
        return share * max(values.values(), default=0.0)
