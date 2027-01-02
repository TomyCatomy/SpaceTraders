"""What a purchase is expected to lose for the age of its buy price: by the time the ship arrives the price may be
over the ceiling, and then nothing is bought.

Fitted on 437 buy lines of 288 live trips (2026-12-27 06:00-14:00), the age being that on arrival: the share of the
planned units bought stayed near 0.93 up to about an hour, then fell to 0.81 (1-2 h), 0.73 (2-3 h) and 0.69 (3-4 h),
as the share of lines with the price up over 7% rose from about 6% to 18-29%. The age of the sale price showed no
such effect."""
from collections.abc import Iterable

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.model import Lot


def share(cfg: HaulConfig, age: float) -> float:
    """The share of a lot's margin not expected, its buy price `age` seconds old on arrival."""
    return min(cfg.buy_age_loss_max, cfg.buy_age_loss * max(0.0, age - cfg.buy_age_grace) / 3600)


def discount(cfg: HaulConfig, lots: Iterable[Lot], read_at: dict[str, float], arrive: float) -> int:
    """Credits off `lots`, bought at `arrive` on prices read at `read_at[good]`."""
    return round(sum(max(0, lot.revenue - lot.cost) * share(cfg, arrive - read_at[lot.good]) for lot in lots))
