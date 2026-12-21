"""Asteroids and gas giants of every known system as extraction prospects (pure over a CacheReader)."""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from actors.extract import MINE, SIPHON
from actors.extraction import (
    DEFAULT_MIN_VALUE_SHARE,
    Hauler,
    SiteRank,
    nearby_markets,
    rank_sites,
    sale_values,
    site_goods,
    with_earnings,
)
from actors.prospect.opportunities.drones import drone_offer
from actors.prospect.opportunities.fleet import fleet_extractor
from actors.prospect.opportunities.models import ExtractionProspect, SpotGood, SpotMarket
from actors.prospect.opportunities.sale_model import (
    DEFAULT_HOLD,
    DEFAULT_SPEED,
    Spot,
    best_spots,
    deposit_shares,
    hauled_factor,
    spot_cycle,
)
from actors.prospect.opportunities.spots import describe_site, oldest_price, spot_goods
from actors.trade import cached_coords


def extraction_prospects(reader: Any, now: datetime, hauler: Hauler, system: str | None = None,
                         mode: str | None = None, measured: dict[str, float] | None = None,
                         max_age: timedelta | None = None,
                         measured_credits: dict[str, float] | None = None) -> list[ExtractionProspect]:
    """Every cached asteroid (MINE) and gas giant (SIPHON), best credits per hour per drone first, unknown values
    last. `measured`: site -> kept units/s per drone of our running extractions there (drones.measured_rates).
    `measured_credits`: site -> net credits per hour per drone
    of ours there (drones.measured_credits), which replace the model's. `max_age`: sites whose oldest price used is
    older are left out."""
    found = [p for s in ([system] if system else reader.known_systems()) for m in ([mode] if mode else [MINE, SIPHON])
             for p in _Sites(reader, now, s, m, measured or {}, measured_credits or {}).all(hauler)]
    if max_age is not None:
        found = [p for p in found if p.oldest_price_at is None or p.oldest_price_at >= now - max_age]
    return sorted(found, key=lambda p: (p.best_credits_per_hour is None, -(p.best_credits_per_hour or 0), p.waypoint))


@dataclass
class _Sites:
    """One system's sites of one mode."""
    reader: Any
    now: datetime
    system: str
    mode: str
    measured: dict[str, float]
    measured_credits: dict[str, float]
    extractor: Any = field(init=False)
    prices: list = field(init=False)
    hauler: Hauler = Hauler()
    coords: dict[str, tuple[int, int]] = field(init=False)

    def __post_init__(self) -> None:
        self.extractor = fleet_extractor(self.reader, self.mode)
        self.prices = self.reader.system_prices(self.system)
        self.coords = cached_coords(self.reader, self.system)

    def all(self, hauler: Hauler) -> list[ExtractionProspect]:
        self.hauler = hauler
        ranks = rank_sites(self.reader, self.system, self.now, self.mode, hauler)
        return [self.one(r) for r in self.earnings(ranks)]

    def earnings(self, ranks: list[SiteRank]) -> list[SiteRank]:
        return with_earnings(self.reader, ranks, self.now, DEFAULT_MIN_VALUE_SHARE, extractor=self.extractor)

    def one(self, r: SiteRank) -> ExtractionProspect:
        goods = site_goods(self.reader, r.waypoint, self.mode, self.now)
        spots = self.spots(r.waypoint, goods)
        here_values = self.here_values(spots, goods)
        here = self.earnings([replace(r, values=here_values)])[0] if here_values else None
        rate, source = self.rate(r)
        shares = self.shares(r)
        factor = hauled_factor(shares, self.spots_of(None, r.values), self.hauler.capacity)
        hauled = _per_hour(None if r.kept_value_per_unit is None else r.kept_value_per_unit * factor, rate)
        on_spot = self.on_spot(here, here_values, shares, spots, rate if source == "measured" else None)
        best = max((x for x in (hauled, on_spot) if x is not None), default=None)
        credits = self.measured_credits.get(r.waypoint)
        if credits is not None:
            best = credits
        drone = drone_offer(self.reader, self.mode, r.waypoint, self.coords)
        oldest = oldest_price(self.prices, r.values, spots)
        return ExtractionProspect(
            waypoint=r.waypoint, system=self.system, type=r.type, mode=self.mode,
            value_known=r.value_per_unit is not None, surveys=r.surveys, values=r.values,
            here_values={g: round(v, 2) for g, v in here_values.items()}, markets_here=spots,
            units_per_hour=round(rate * 3600, 1), rate_source=source,
            source="measured" if source == "measured" or credits is not None else "model",
            measured_credits_per_hour=credits, credits_per_hour=hauled,
            here_credits_per_hour=on_spot, best_credits_per_hour=best, drone=drone,
            payback_hours=None if not best or drone is None or drone.price is None else round(drone.price / best, 1),
            description=describe_site(r, spots, best, drone), oldest_price_at=oldest,
            data_age_seconds=None if oldest is None else round((self.now - oldest).total_seconds(), 1))

    def here_values(self, spots: list[SpotMarket], goods: list[str]) -> dict[str, float]:
        """good -> the spot markets' best sell price, for the goods the site yields."""
        found = sale_values(self.reader, self.system, [s.market for s in spots], goods) if goods and spots else {}
        return {g: v for g, v in found.items() if g in goods}

    def spots(self, waypoint: str, goods: list[str]) -> list[SpotMarket]:
        """The markets within SELL_HERE_DISTANCE (any market, for an asteroid whose yield is unknown)."""
        near = nearby_markets(self.reader, self.system, waypoint, goods or None)
        return [SpotMarket(market=m, distance=d, goods=self.goods_at(m, goods)) for m, d in near]

    def goods_at(self, market: str, goods: list[str]) -> list[SpotGood]:
        return spot_goods(self.reader.market(market), self.prices, goods)

    def shares(self, r: SiteRank) -> dict[str, float]:
        views = [] if self.mode == SIPHON else self.reader.surveys(waypoint=r.waypoint, valid_at=self.now)
        return deposit_shares(self.mode == SIPHON, views)

    def spots_of(self, markets: dict[str, float] | None, goods: dict[str, float]) -> dict[str, Spot]:
        return best_spots(self.prices, markets, goods)

    def on_spot(self, here: SiteRank | None, here_values: dict[str, float], shares: dict[str, float],
                markets: list[SpotMarket], rate: float | None) -> float | None:
        """One drone's credits per hour selling at the spot markets: sale_model's cycle (hold, sale time, impact)."""
        if here is None or not here_values:
            return None
        kept = {g: v for g, v in here_values.items() if v >= (here.min_value or 0)}
        spots = self.spots_of({m.market: m.distance for m in markets}, kept)
        e = self.extractor
        return spot_cycle(shares, spots, here.yield_units or 1, here.cooldown_seconds or 1,
                          e.cargo.capacity if e is not None else DEFAULT_HOLD,
                          e.engine.speed if e is not None else DEFAULT_SPEED, rate).credits_per_hour

    def rate(self, r: SiteRank) -> tuple[float, str]:
        """Kept units per second of one drone: measured by our extraction there, else from earnings.py's yield and
        cooldown (our drone's mounts and cooldown, else its defaults)."""
        if r.waypoint in self.measured:
            return self.measured[r.waypoint], "measured"
        return (r.yield_units or 0) / (r.cooldown_seconds or 1), "fleet" if self.extractor is not None else "default"


def _per_hour(unit: float | None, rate: float) -> float | None:
    return None if unit is None else round(unit * rate * 3600, 1)

