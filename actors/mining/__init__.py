"""
MineGood: the mining acquisition. One ship with a mining laser extracts `good` at the asteroid `at` until it has
gained `units` of it, or its hold is full (`AcquireState`, actors/supply.py).

`MineGoodState` (kind `acquire_mine`):
1. Read the ship (fresh): no laser or no hold fails (MiningError). The first read fixes `start_held` and `baseline`,
   the other goods it already carries (never jettisoned).
2. Travel to `at` (`dock=False`; FUEL in the hold where the trip needs it, kept), read the ship again, orbit if needed.
3. Loop: jettison the yields nobody wants (any good above its baseline but the good and `keep`, one good per step);
   survey when the ship has a surveyor, a cache keeps surveys and no valid cached survey has the good (after a survey
   without it, extract `SURVEY_MISS_EXTRACTIONS` times before surveying again); extract once the reactor cooldown is
   over (waited out with `busy_until`), with the best valid cached survey for the good, if any. A survey the server
   refuses as unusable (`SURVEY_UNUSABLE_CODES`, or of another waypoint) is dropped from the cache and the next best
   one is used.
4. DONE in orbit at `at` once it gained `units` (`cut_supply` may lower it meanwhile), or the hold is full.

Crash safety: every decision comes from the hold as last read, `start_held` and `baseline` (fixed), never a counter;
after a failed or lost orbit, jettison, survey or extraction reconcile re-reads the ship (cargo, position, cooldown),
so an extraction applied unseen shows as cargo and its cooldown is waited out. Surveys are never stored on the state:
it keeps a signature and loads the survey from the cache.

MultiStepSupplier (actors/multi_step.py) uses it as the first step of a mining supply line: miners extract, then hand
the good to haulers at the asteroid.
"""
from actors.mining.actor import MineGood
from actors.mining.state import MineGoodState, MiningError, can_mine

__all__ = [
    "MineGood", "MineGoodState", "MiningError", "can_mine",
]
