"""SiteSpec: one extraction site, its ships by role, and what the site keeps."""
from datetime import timedelta

from pydantic import BaseModel, field_validator, model_validator

from actors.extract import MINE

DEFAULT_SURVEYS = 3  # valid surveys a site's surveyor keeps in stock
SURVEY_VALIDITY = timedelta(minutes=10)  # a survey counts as in stock while valid this much longer

# Who sells a site's yield (sale.py): TRANSPORT, the store and the transports; the extractors themselves: HERE at
# `sell_at` (markets next to the site), BEST at the best known markets (a sale route, may travel), or AUTO (here
# unless the best route nets AUTO_MARGIN more per unit, sale.py).
TRANSPORT, HERE, BEST, AUTO = "transport", "here", "best", "auto"
SALE_MODES = (TRANSPORT, HERE, BEST, AUTO)
# A good's own mode (`SiteSpec.goods`, over the site's `sale`): who sells it, or KEEP it (in the store, else in its
# extractor's hold; what there is no room for goes by its `backup`) or JETTISON it right after extraction.
KEEP, JETTISON = "keep", "jettison"
GOOD_MODES = (*SALE_MODES, KEEP, JETTISON)
BACKUP_MODES = (TRANSPORT, HERE, BEST, JETTISON)  # a kept good's backup (default: the site's `sale`)


class SiteSpec(BaseModel):
    waypoint: str
    mode: str = MINE  # MINE (an asteroid) or SIPHON (a gas giant)
    extractors: list[str] = []  # empty only while ships are being moved in or out
    store: str | None = None  # the ship parked there that buffers the yield (None: borrowed, or none lent yet)
    want_store: bool = True  # without `store`, borrow one (false: the site runs without a store)
    surveyor: str | None = None  # keeps `surveys` valid surveys of the site in stock (MINE only)
    surveys: int = DEFAULT_SURVEYS
    prefer_goods: list[str] = []  # the surveyor keeps `surveys` valid surveys with one of these goods (empty: any)
    goods: dict[str, str] = {}  # good -> its own mode, GOOD_MODES (others: `sale`)
    backup: dict[str, str] = {}  # kept good -> BACKUP_MODES: with no room to keep it (default `sale`)
    drift: bool = False  # far site: its ships' trips there keep only the fuel to DRIFT out where no CRUISE escape fits
    min_value: float | None = None  # keep mined goods worth at least this per unit (None: from `min_value_share`)
    retiring: list[str] = []  # a replaced or removed store or surveyor: gives its cargo away, then leaves
    sale: str = TRANSPORT  # SALE_MODES; anything but TRANSPORT: no store, the extractors sell their own cargo
    sell_at: list[str] = []  # the markets next to the site (sell_here.py), checked when HERE or AUTO was set

    @model_validator(mode="before")
    @classmethod
    def _legacy_keep(cls, data):
        """A stored or given `keep` list means those goods are KEEP in `goods`."""
        if isinstance(data, dict) and "keep" in data:
            keep = data["keep"] or []
            data = {k: v for k, v in data.items() if k != "keep"}
            data["goods"] = {**{str(g).upper(): KEEP for g in keep}, **(data.get("goods") or {})}
        return data

    @field_validator("goods", "backup", mode="before")
    @classmethod
    def _normal(cls, value):
        return {str(g).upper(): str(m).lower() for g, m in value.items()} if isinstance(value, dict) else value

    @model_validator(mode="after")
    def _check(self) -> "SiteSpec":
        if self.sale not in SALE_MODES:
            raise ValueError(f"sale must be one of {SALE_MODES}, not {self.sale!r}")
        self._check_goods()
        if self.self_selling() and self.store is not None:
            raise ValueError(f"site {self.waypoint} sells {self.sale}: no store (its extractors sell themselves)")
        if (self.modes_used() | {self.sale}) & {HERE, AUTO} and not self.sell_at:
            raise ValueError(f"site {self.waypoint} sells here or auto: it needs the markets to sell at (sell_at)")
        if self.self_selling():
            self.want_store = False
        return self

    def _check_goods(self) -> None:
        for good, mode in self.goods.items():
            if good == "FUEL":
                raise ValueError("FUEL is never sold, kept or jettisoned by a site: its ships need it")
            if mode not in GOOD_MODES:
                raise ValueError(f"{good}: mode must be one of {GOOD_MODES}, not {mode!r}")
        for good, mode in self.backup.items():
            if self.goods.get(good) != KEEP or mode not in BACKUP_MODES:
                raise ValueError(f"{good}: a backup {BACKUP_MODES} is only for a kept good, not {mode!r}")

    def modes_used(self) -> set[str]:
        """Every mode a good or a backup selects (to see whether the site needs markets to sell at)."""
        return {*self.goods.values(), *self.backup.values()}

    @property
    def keep(self) -> list[str]:
        return [g for g, m in self.goods.items() if m == KEEP]

    @property
    def jettison(self) -> list[str]:
        return [g for g, m in self.goods.items() if m == JETTISON]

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
