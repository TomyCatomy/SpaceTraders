"""The extraction commands: ships into and out of a running extraction actor, by role (the Dispatcher only)."""
from typing import Literal

from pydantic import BaseModel, Field

# Who sells a site's yield (actors/extraction/sale.py): transports, the extractors at a market next to the site
# (here), here or transports by price (auto), or the extractors on a sale route (best: manual only, discouraged).
Sale = Literal["transport", "here", "auto", "best"]


class AddExtractionShips(BaseModel):
    """Give free ships a role in a running extraction: `extractor` (at `site`; a new site is made with `mode`, without
    a store, selling by `sale`: here and auto only where the cache knows a market nearby buying its goods),
    `transport`, `store` or `surveyor` (one ship, at `site`; it replaces the site's one, which gives its
    cargo away and leaves). A hold on the ships is lifted."""
    type: Literal["add_extraction_ships"] = "add_extraction_ships"
    actor_id: str  # the extraction
    role: Literal["extractor", "transport", "store", "surveyor"]
    ships: list[str] = Field(min_length=1)
    site: str | None = None  # the site's waypoint (every role but transport)
    mode: Literal["MINE", "SIPHON"] | None = None  # a new site's mode (default MINE)
    sale: Sale | None = None  # a new site's sale mode (default transport); an existing site's must match
    drift: bool | None = None  # a far site (null: found from the ships' tanks and the fuel stations; false: refuse one)


class RemoveExtractionShips(BaseModel):
    """Take ships out of a running extraction: each finishes its cycle (a transport sells what it holds, a store gives
    its cargo away), then leaves. They are held (the dispatcher leaves them alone) unless `hold` is false. The last
    extractor of a site takes the site with it: its store and surveyor leave too (and are held likewise)."""
    type: Literal["remove_extraction_ships"] = "remove_extraction_ships"
    actor_id: str
    ships: list[str] = Field(min_length=1)
    hold: bool = True


class MoveExtractors(BaseModel):
    """Extractors of a running extraction go on to the site at `waypoint` (made with `mode`, without a store, if it
    is new) once their current cycle ends."""
    type: Literal["move_extractors"] = "move_extractors"
    actor_id: str
    ships: list[str] = Field(min_length=1)
    waypoint: str
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None  # as for AddExtractionShips
    drift: bool | None = None  # as for AddExtractionShips


class RemoveExtractionSite(BaseModel):
    """Wind a site of a running extraction down: its extractors are removed (each finishes its cycle), the store gives
    its cargo away, then store and surveyor go back to the dispatcher (held unless `hold` is false) and the site is
    gone. An extraction left without sites ends."""
    type: Literal["remove_extraction_site"] = "remove_extraction_site"
    actor_id: str
    site: str
    hold: bool = True


class SetExtractionSale(BaseModel):
    """Switch who sells a site's yield in a running extraction, from each extractor's next cycle (never mid-sale).
    here / auto need a market nearby in the cache; a site with a store cannot sell here (remove the store first)."""
    type: Literal["set_extraction_sale"] = "set_extraction_sale"
    actor_id: str
    site: str
    sale: Sale


EXTRACTION_COMMANDS = (AddExtractionShips, RemoveExtractionShips, MoveExtractors, SetExtractionSale,
                       RemoveExtractionSite)
