"""The refresh tiers the explore state carries for its probes (set live by scripts/expand/tiers/)."""
from pydantic import BaseModel

from actors.scout.tiers import Tiers


class ExploreTiers(BaseModel):
    market_ages: dict[str, float] = {}  # market -> the seconds its prices may age ...
    market_age_default: float = 0  # ... and one not listed (0: no tiers, every market `reread_age`'s)

    def refresh_tiers(self) -> Tiers | None:
        return Tiers(self.market_age_default, self.market_ages) if self.market_age_default else None
