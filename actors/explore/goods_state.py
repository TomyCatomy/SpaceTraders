"""What the explore state carries to claim by tradeable goods (`goods_round.py` keeps it up to date)."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

ClaimOrder = Literal["goods", "markets"]
GOODS_READS_PER_MINUTE = 6.0  # market listing reads of unclaimed systems: 5% of the request limit


class ExploreGoods(BaseModel):
    claim_order: ClaimOrder = "goods"  # "markets": most markets per jump, and no listings are read
    goods_reads_per_minute: float = GOODS_READS_PER_MINUTE  # 0: read none (claims go by what is cached)
    goods_scores: dict[str, float] = {}  # unclaimed system with all its markets listed -> its goods within reach
    goods_per_market: float = 0  # their average a market, for a system not listed yet (0: by markets)
    goods_at: datetime | None = None  # when the scores were worked out
    listing_child: str | None = None  # the running `ListingsState`
    unlisted: list[str] = []  # markets whose read failed: not asked for again

    def worth(self, system: str, markets: int) -> float:
        """What claiming `system` is worth: its goods within reach, else its markets (at the average of the listed
        systems, so one not listed yet neither waits for ever nor goes first)."""
        if self.claim_order != "goods" or not self.goods_per_market:
            return markets
        return self.goods_scores.get(system, markets * self.goods_per_market)
