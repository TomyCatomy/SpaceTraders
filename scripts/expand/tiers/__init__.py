"""
How often each market is re-read (docs/design/expand.md, "Refresh tiers").

Every few minutes `Tiers.step` works out each market's tier: fast (a
shuttle, a haul leg or a rich freighter pair uses it), middle (a freighter pair), slow (any other). The values come
from last known prices of any age (`freight.py`, `classes.py`); the targets are set on the running exploration
(`market_ages`, `market_age_default`), whose probes read what is due and, when behind, what is most overdue against
its tier (`actors/scout/lean.py`). Submodules: `freight`, `classes`, `keeper`; settings:
`../tier_settings.py`.
"""
from scripts.expand.tier_settings import TierSettings
from scripts.expand.tiers.classes import Hold, Targets, intra_markets, targets
from scripts.expand.tiers.freight import pair_values
from scripts.expand.tiers.keeper import Tiers

__all__ = ["Hold", "Targets", "TierSettings", "Tiers", "intra_markets", "pair_values", "targets"]
