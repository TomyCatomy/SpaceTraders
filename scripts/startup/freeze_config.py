"""The frozen-market detector's thresholds (a base of `StartupConfig`, so `--config` JSON sets them like any field)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class FreezeThresholds:
    """
    All three defaults are GUESSES, not measured: the live game's markets were frozen by a server bug for about two
    days and nobody timed how fast a healthy market's prices move. Too low a `freeze_reads`/`freeze_min_minutes` or
    too low a `freeze_share` gives false positives (quiet markets), too high ones a late or missing detection.

    - `freeze_reads` (guess): a market counts as frozen when its last this-many priced reads are identical.
    - `freeze_min_minutes` (guess): ... and those reads span at least this long.
    - `freeze_share` (guess): the world is frozen when at least this share of the markets we did not trade (and have
      enough reads of) are frozen.
    """
    freeze_reads: int = 6
    freeze_min_minutes: float = 45.0
    freeze_share: float = 0.8
