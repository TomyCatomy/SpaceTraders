"""What a transport of the extraction is worth, measured from its ledger: the units its extractors dump at the markets
next to the site (the overflow), and what they would fetch where the transports sell."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from scripts.startup.api import LedgerEntry, RunningActor, ShipInfo
from scripts.startup.config import SHUTTLE, StartupConfig

HOUR = 3600.0


@dataclass(frozen=True)
class Haul:
    dumped: float  # units/h the extractors sell at their site's own markets
    hauled: float  # units/h the transports sell elsewhere
    margin: float  # credits a unit fetches more there
    throughput: float  # units/h the best transport carries
    fuel: float  # credits/h of fuel per transport
    ships: float  # transports, in shuttle holds
    impact: float  # the share of the price lost by doubling the units sold there

    def add(self) -> float:
        """Credits/h one more transport would make: what it takes of the dumped units, at prices our extra units
        lower, less its fuel."""
        extra = min(self.dumped, self.throughput)
        if extra <= 0:
            return 0.0
        price_kept = 1 - self.impact * extra / (self.hauled + extra)
        return max(0.0, extra * self.margin * price_kept - self.fuel)

    def drop(self) -> float:
        """Credits/h lost with one transport less: what the others could not carry, net of the fuel saved."""
        lost = max(0.0, self.hauled + self.dumped - (self.ships - 1) * self.throughput)
        return max(0.0, min(lost, self.throughput) * self.margin - self.fuel)


def measure(entries: list[LedgerEntry], op: RunningActor, ships: dict[str, ShipInfo], now: datetime,
            cfg: StartupConfig) -> Haul | None:
    """Over the last `size_window`; None until the transports sold over `min_rate_span` of it."""
    since = now - timedelta(seconds=cfg.size_window)
    mine = [e for e in entries if e.at >= since]
    local = {m for site in op.sites for m in site.sell_at}
    dumped = [e for e in mine if e.kind == "SELL" and e.waypoint in local]
    hauled = [e for e in mine if e.kind == "SELL" and e.waypoint not in local and e.ship in op.transports]
    if not hauled or (now - min(e.at for e in hauled)).total_seconds() < cfg.min_rate_span:
        return None
    hours = min(cfg.size_window, (now - min(e.at for e in mine)).total_seconds()) / HOUR
    carried = defaultdict(int)
    for e in hauled:
        carried[e.ship] += e.units
    hold = cfg.cargo_estimates[SHUTTLE]
    holds = sum(ships[s].cargo_capacity for s in op.transports if s in ships) / hold
    fuel = -sum(e.amount for e in mine if e.kind != "SELL" and e.ship in op.transports)
    return Haul(sum(e.units for e in dumped) / hours, sum(carried.values()) / hours, _margin(dumped, hauled),
                max(carried.values()) / hours, max(0.0, fuel / hours / max(1.0, holds)), holds,
                cfg.haul_price_impact)


def _margin(dumped: list[LedgerEntry], hauled: list[LedgerEntry]) -> float:
    """What a dumped unit would have fetched more where transports sell that good, on average."""
    far = _prices(hauled)
    known = [e for e in dumped if e.good in far]
    units = sum(e.units for e in known)
    return 0.0 if not units else sum(e.units * far[e.good] - e.amount for e in known) / units


def _prices(sales: list[LedgerEntry]) -> dict[str, float]:
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for e in sales:
        totals[e.good][0] += e.amount
        totals[e.good][1] += e.units
    return {good: amount / units for good, (amount, units) in totals.items() if units}
