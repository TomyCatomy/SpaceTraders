"""What the expand script decides with: measuring windows and estimates, no caps on how far it goes."""
from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass(frozen=True)
class ExpandConfig:
    rate_window: float = 3600.0  # seconds of ledger the earning rate is measured over
    # The reserve is what earning spent on goods and fuel in this long (its working cash), or what the budget's claims
    # hold, if more. About one trade round.
    reserve_seconds: float = 1800.0
    require_earning: bool = True  # claim no further system while the measured earning is not positive
    probe_estimate: int = 25_000  # only while no probe price is cached (live: 23,000-27,000)
    antimatter_estimate: int = 5_000  # only while the ledger holds no jump (live: about 5,057)
    max_probe_price: int | None = None  # None: explore's own outlier rule
    max_depth: int = 1_000  # jumps from home; explore's default of 6 would be a cap, money decides instead
    max_probes: int = 1_000  # probes per order; the claim limit already bounds it
    settle_seconds: float = 900.0  # nothing left to do for this long (3 explore polls): everything reachable is read
    retry_seconds: float = 600.0  # before a start or a read is tried again
    tick_seconds: float = 60.0
    sample_every: float = 600.0  # a credits sample in the report this often
    survey_every: float = 1800.0  # what the systems hold is read again this often
    rescan_seconds: float = 600.0  # the dispatcher's rescan period, if the database has no dispatcher yet

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "ExpandConfig":
        unknown = sorted(set(values) - {f.name for f in fields(cls)})
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        return cls(**values)
