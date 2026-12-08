"""SiteSpec: one extraction site, its ships by role, and what the site keeps."""
from datetime import timedelta

from pydantic import BaseModel

from actors.extract import MINE

DEFAULT_SURVEYS = 3  # valid surveys a site's surveyor keeps in stock
SURVEY_VALIDITY = timedelta(minutes=10)  # a survey counts as in stock while valid this much longer


class SiteSpec(BaseModel):
    waypoint: str
    mode: str = MINE  # MINE (an asteroid) or SIPHON (a gas giant)
    extractors: list[str] = []  # empty only while ships are being moved in or out
    store: str | None = None  # the ship parked there that buffers the yield (None: borrowed, or none lent yet)
    want_store: bool = True  # without `store`, borrow one (false: the site runs without a store)
    surveyor: str | None = None  # keeps `surveys` valid surveys of the site in stock (MINE only)
    surveys: int = DEFAULT_SURVEYS
    drift: bool = False  # far site: its ships' trips there keep only the fuel to DRIFT out where no CRUISE escape fits
    min_value: float | None = None  # keep mined goods worth at least this per unit (None: from `min_value_share`)
    retiring: list[str] = []  # a replaced or removed store or surveyor: gives its cargo away, then leaves

    def ships(self) -> list[str]:
        return [*self.extractors, *([self.store] if self.store else []), *([self.surveyor] if self.surveyor else []),
                *self.retiring]

    def keep_above(self, values: dict[str, float], share: float) -> float:
        """The least net value per unit worth keeping: `min_value`, else `share` x the best good's value."""
        if self.min_value is not None:
            return self.min_value
        return share * max(values.values(), default=0.0)
