"""
ExtractCargo: one ship mines an asteroid or siphons a gas giant until its hold could overflow with one more yield.

`ExtractCargoState` (kind `extract_cargo`): `ship`, `at`, `mode` (MINE or SIPHON), `values` (good -> value per unit
of the goods worth keeping; anything else aboard but `keep` is jettisoned; empty: keep everything), `min_value`
(goods in `values` worth less per unit are jettisoned too, right after the extraction that brought them, and count 0
when choosing a survey: `kept_values()`), `min_room`.
1. Read the ship (fresh): no laser (MINE) / siphon (SIPHON) mount, no hold, or another system fails (ExtractError).
   `guess` is the most one extraction may yield from its mounts (YIELD_GUESS per mount tier).
2. Travel to `at` (`dock=False`), read the ship again, orbit if needed.
3. Loop: jettison what no market buys or is worth less than `min_value` (one good per step); wait out the reactor
   cooldown (`busy_until`); siphon, or mine with the valid cached survey of the highest expected value
   (`best_by_value`: deposit shares x `values`), else plainly. A survey the server refuses as unusable is dropped
   from the cache (`drop_survey`) and the next one used.
   It never surveys: a surveyor keeps the surveys fresh (actors/extraction).
4. DONE in orbit at `at` once the free room is below `room_needed()`: `min_room`, else the largest yield seen
   (`max_yield`) or guessed. So the next extraction could not overflow the hold, and the cargo goes on to a store.

Crash safety: decisions come from the hold as last read; after a failed or lost orbit, jettison or extraction
reconcile re-reads the ship, so an extraction applied unseen shows as cargo and its cooldown is waited out.
For the site's yield rate it reports `kept_units()` and `first_extract_at` (with the last `cooldown_until`: the
seconds spent extracting).
`value.py` (pure): `survey_value`, `best_by_value` and `weighted_value`, also used to rank extraction sites.
"""
from actors.extract.actor import ExtractCargo
from actors.extract.state import MINE, SIPHON, ExtractCargoState, ExtractError, extractor_mounts, yield_guess
from actors.extract.value import SIZE_WEIGHT, best_by_value, survey_value, weighted_value

__all__ = [
    "MINE", "SIPHON", "SIZE_WEIGHT", "ExtractCargo", "ExtractCargoState", "ExtractError", "best_by_value",
    "extractor_mounts", "survey_value", "weighted_value", "yield_guess",
]
