"""The thresholds and ages of the refresh tiers. The file `tiers.json` next to the report overrides them, and the claim
rule's (`claims.py`) `CLAIM_KEYS`, and is read again every tick."""
import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

NAME = "tiers.json"
CLAIM_KEYS = {"pause_claims": bool, "claim_min_hours": float, "claim_backlog_rate": float, "claim_spare": int,
              "idle_seconds": float}
RETIRED_KEYS = ("claim_window", "claim_drop", "claim_interval")  # removed: ignored, so an old file still counts
NEVER = 1e9  # a target no price reaches: not read again (never-priced markets still are)
log = logging.getLogger("expand")


@dataclass(frozen=True)
class TierSettings:
    enabled: bool = True  # false: every market at `reread_age` again (HQ's tiers are cleared)
    fast_age: float = 3000.0  # seconds: a market a shuttle, a haul leg or a rich freighter pair uses
    middle_age: float = 7200.0  # ... a market of a freighter pair
    slow_age: float = 14400.0  # ... any other (haul reads prices up to 6 h old)
    intra_profit: int = 2_000  # credits 40 units make inside a system for a shuttle to trade a market
    fast_pair: int = 150_000  # a freighter pair's profit for the fast tier ...
    middle_pair: int = 60_000  # ... and the middle one (haul's `min_profit`)
    # Of the systems waiting for a ship, the best idle traders + `claim_spare` + this have their markets kept fast.
    candidates_extra: int = 10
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
        _check(values, {f.name: type(f.default) for f in fields(cls)})
        return cls(**values)


def _check(values: dict[str, Any], known: dict[str, type]) -> None:
    if unknown := sorted(set(values) - set(known)):
        raise ValueError(f"unknown tier settings {unknown}")
    for name, value in values.items():
        if (known[name] is bool) != isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"tier setting {name} must be a {known[name].__name__}, not {value!r}")


class Settings:
    """`base` (the run's `--config` `tiers`) under the file; a bad file keeps what was last good."""

    def __init__(self, base: dict[str, Any], path: Path | None):
        self.base, self.path = base, path
        self.current = TierSettings.from_dict(base)
        self.claims: dict[str, Any] = {}  # the file's claim rule settings, over the run's config

    def read(self) -> TierSettings:
        try:
            found = json.loads(self.path.read_text()) if self.path is not None and self.path.is_file() else {}
            found = {k: v for k, v in found.items() if k not in RETIRED_KEYS}
            claims = {k: v for k, v in found.items() if k in CLAIM_KEYS}
            _check(claims, CLAIM_KEYS)
            tiers = {k: v for k, v in found.items() if k not in CLAIM_KEYS}
            self.current, self.claims = TierSettings.from_dict({**self.base, **tiers}), claims
        except (OSError, ValueError, TypeError) as error:
            log.warning("%s is not used: %s", self.path, error)
        return self.current
