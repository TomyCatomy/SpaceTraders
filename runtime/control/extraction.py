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
    """Change a site of a running extraction live, only what is given: `sale`, who sells its yield, from each
    extractor's next cycle (never mid-sale; here / auto need a market nearby in the cache; a site with a store cannot
    sell here, remove the store first); `keep`, goods held in the site's store instead of sold (carried out only to
    a contract or supply diversion; sold again where the store is full); `prefer_goods`, the goods the surveyor
    keeps its surveys for. A list replaces the old one (empty clears it)."""
    type: Literal["set_extraction_sale"] = "set_extraction_sale"
    actor_id: str
    site: str
    sale: Sale | None = None
    keep: list[str] | None = None
    prefer_goods: list[str] | None = None

    @model_validator(mode="after")
    def _something(self) -> "SetExtractionSale":
        if self.sale is None and self.keep is None and self.prefer_goods is None:
            raise ValueError("give at least one of sale, keep, prefer_goods")
        return self


EXTRACTION_COMMANDS = (SetExtractionSale, RemoveExtractionSite)
