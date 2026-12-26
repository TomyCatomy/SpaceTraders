"""The thresholds and ages of the refresh tiers and the claim rule; the file `tiers.json` next to the report overrides
them and is read again every tick."""
import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

NAME = "tiers.json"
NEVER = 1e9  # a target no price reaches: not read again (never-priced markets still are)
log = logging.getLogger("expand")


@dataclass(frozen=True)
class TierSettings:
    enabled: bool = True  # false: every market at `reread_age` again (HQ's tiers are cleared)
    claim_rule: bool = True  # false: claim without limit
    fast_age: float = 3000.0  # seconds: a market a shuttle, a haul leg or a rich freighter pair uses
    middle_age: float = 7200.0  # ... a market of a freighter pair
    slow_age: float = 14400.0  # ... any other (haul reads prices up to 6 h old)
    intra_profit: int = 2_000  # credits 40 units make inside a system for a shuttle to trade a market
    fast_pair: int = 150_000  # a freighter pair's profit for the fast tier ...
    middle_pair: int = 60_000  # ... and the middle one (haul's `min_profit`)
    good_route: int = 100_000  # credits/h of a system's best route for it to be worth a shuttle
    idle_spare: int = 5  # claim while the good systems without a ship number under idle shuttles + this
    candidates_extra: int = 10  # ... of those, the best idle + `idle_spare` + this have their markets kept fast
    idle_seconds: float = 1800.0  # a shuttle with no sale this long is idle
    claim_min_hours: float = 12.0  # no new claims under this many hours to the reset
    fast_only_hours: float = 3.0  # under this: only the fast tier is read
    stop_hours: float = 1.0  # under this: nothing is read again
    compute_seconds: float = 300.0  # the tiers are worked out this often
    demote_seconds: float = 900.0  # a market moves to a slower tier only after this long in it
    read_per_tick: int = 60  # systems whose markets are read from HQ each tick
    cargo: int = 490  # the freighter a pair is valued for

    def __post_init__(self) -> None:
        ages = (self.fast_age, self.middle_age, self.slow_age)
        if not 0 < ages[0] <= ages[1] <= ages[2]:
            raise ValueError(f"tier ages must rise: fast, middle, slow, not {ages}")
        if self.middle_pair > self.fast_pair or self.cargo <= 0 or self.read_per_tick <= 0:
            raise ValueError("middle_pair above fast_pair, or cargo or read_per_tick not positive")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "TierSettings":
        known = {f.name: type(f.default) for f in fields(cls)}
        if unknown := sorted(set(values) - set(known)):
            raise ValueError(f"unknown tier settings {unknown}")
        for name, value in values.items():
            if (known[name] is bool) != isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"tier setting {name} must be a {known[name].__name__}, not {value!r}")
        return cls(**values)


class Settings:
    """`base` (the run's `--config` `tiers`) under the file; a bad file keeps what was last good."""

    def __init__(self, base: dict[str, Any], path: Path | None):
        self.base, self.path = base, path
        self.current = TierSettings.from_dict(base)

    def read(self) -> TierSettings:
        try:
            found = json.loads(self.path.read_text()) if self.path is not None and self.path.is_file() else {}
            self.current = TierSettings.from_dict({**self.base, **found})
        except (OSError, ValueError, TypeError) as error:
            log.warning("%s is not used: %s", self.path, error)
        return self.current
