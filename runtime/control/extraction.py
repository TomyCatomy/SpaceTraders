"""The extraction site commands: who sells a site's yield, and winding a site down (the Dispatcher only)."""
from typing import Literal

from pydantic import BaseModel, model_validator

# Who sells a site's yield (actors/extraction/sale.py): transports, the extractors at a market next to the site
# (here), here or transports by price (auto), or the extractors on a sale route (best: manual only, discouraged).
Sale = Literal["transport", "here", "auto", "best"]


class RemoveExtractionSite(BaseModel):
    """Wind a site of a running extraction down: its extractors are removed (each finishes its cycle), the store gives
    its cargo away, then store and surveyor go back to the dispatcher (held unless `hold` is false) and the site is
    gone. An extraction left without sites ends."""
    type: Literal["remove_extraction_site"] = "remove_extraction_site"
    actor_id: str
    site: str
    hold: bool = True


class SetExtractionSale(BaseModel):
    """Change a site of a running extraction live, only what is given: `sale`, who sells its yield by default, from
    each extractor's next cycle (never mid-sale; here / auto need a market nearby in the cache; a site with a store
    cannot sell here, remove the store first); `goods`, a mode per good (transport, here, best, auto, keep, jettison;
    `null` or "default" clears it; only the modes available for the operation's ships at the site); `keep` and
    `jettison`, lists of the goods with that mode (a list replaces the old one, empty clears it; keep: held in the
    store, else in the extractors' holds, carried out only to a contract or supply diversion; jettison: dumped right
    after extraction, never FUEL); `backup`, per kept good what happens to it with no room to keep it (transport,
    here, best, jettison; default the site's sale); `prefer_goods`, the goods the surveyor keeps its surveys for."""
    type: Literal["set_extraction_sale"] = "set_extraction_sale"
    actor_id: str
    site: str
    sale: Sale | None = None
    keep: list[str] | None = None
    jettison: list[str] | None = None
    goods: dict[str, str | None] | None = None
    backup: dict[str, str | None] | None = None
    prefer_goods: list[str] | None = None

    @model_validator(mode="after")
    def _something(self) -> "SetExtractionSale":
        if all(v is None for k, v in self if k not in ("type", "actor_id", "site")):
            raise ValueError("give at least one of sale, keep, jettison, goods, backup, prefer_goods")
        return self


EXTRACTION_COMMANDS = (SetExtractionSale, RemoveExtractionSite)
