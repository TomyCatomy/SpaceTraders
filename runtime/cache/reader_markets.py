"""CacheReader's waypoint and market queries."""
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.systems.jump_gate import Construction, JumpGate
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache.keys import _TRADE_GOODS, waypoints_list_key
from runtime.cache.reader_fleet import _FleetReader
from runtime.cache.store_markets import _good_price
from runtime.cache.views import Cached, GoodPrice, MarketView
from runtime.cache_tables import (
    ConstructionRow,
    JumpGateRow,
    MarketGoodRow,
    MarketRow,
    WaypointRow,
    WaypointTraitRow,
)


class _MarketReader(_FleetReader):
    """Queries over waypoints and markets, with their last known prices."""

    def waypoints(self, system: str, traits: str | None = None) -> Cached[list[Waypoint]] | None:
        """
        The waypoints of `system` (with trait `traits`) as of the newest complete list snapshot that answers that
        query: the query's own, or the unfiltered one filtered here (if every cached waypoint lists its traits).
        None if neither exists.
        """
        hits = [self._from_snapshot(waypoints_list_key(system, traits), WaypointRow, Waypoint)]
        if traits is not None:
            everything = self._from_snapshot(waypoints_list_key(system), WaypointRow, Waypoint)
            if everything is not None and all(w.traits is not None for w in everything.value):
                hits.append(Cached([w for w in everything.value if any(t.symbol == traits for t in w.traits)],
                                   everything.fetched_at))
        hits = [hit for hit in hits if hit is not None]
        return max(hits, key=lambda hit: hit.fetched_at) if hits else None

    def waypoints_with_trait(self, system: str, trait: str) -> list[Waypoint]:
        """Every cached waypoint of `system` with `trait`, whether or not a complete list was read."""
        query = (select(WaypointRow.data)
                 .join(WaypointTraitRow, WaypointTraitRow.waypoint == WaypointRow.symbol)
                 .where(WaypointRow.system == system, WaypointTraitRow.trait == trait)
                 .order_by(WaypointRow.symbol))
        with Session(self.engine) as session:
            return [Waypoint.model_validate_json(data) for data in session.scalars(query)]

    def jump_gate(self, waypoint: str) -> Cached[JumpGate] | None:
        with Session(self.engine) as session:
            row = session.get(JumpGateRow, waypoint)
            return None if row is None else Cached(JumpGate.model_validate_json(row.data), row.fetched_at)

    def construction(self, waypoint: str) -> Cached[Construction] | None:
        """A construction site as last seen (a fresh read or a supply response); None if never seen."""
        with Session(self.engine) as session:
            row = session.get(ConstructionRow, waypoint)
            return None if row is None else Cached(Construction.model_validate_json(row.data), row.fetched_at)

    def market(self, waypoint: str) -> MarketView | None:
        with Session(self.engine) as session:
            row = session.get(MarketRow, waypoint)
            if row is None:
                return None
            market = Market.model_validate_json(row.data)
            if market.tradeGoods is None and row.trade_goods is not None:
                market.tradeGoods = _TRADE_GOODS.validate_json(row.trade_goods)
            return MarketView(market, row.fetched_at, row.prices_at)

    def known_systems(self) -> list[str]:
        """Every system the cache holds a waypoint or a market of, sorted."""
        with Session(self.engine) as session:
            found = set(session.scalars(select(WaypointRow.system).distinct()))
            return sorted(found | set(session.scalars(select(MarketRow.system).distinct())))

    def markets(self, system: str) -> list[str]:
        """Symbols of the cached markets of a system."""
        with Session(self.engine) as session:
            return list(session.scalars(select(MarketRow.symbol).where(MarketRow.system == system)
                                        .order_by(MarketRow.symbol)))

    def markets_trading(self, good: str, system: str | None = None, listing: str | None = None) -> list[str]:
        """Markets listing `good` (optionally only as EXPORT / IMPORT / EXCHANGE); needs no prices."""
        query = select(MarketGoodRow.market).where(MarketGoodRow.good == good).order_by(MarketGoodRow.market)
        if system is not None:
            query = query.where(MarketGoodRow.system == system)
        if listing is not None:
            query = query.where(MarketGoodRow.listing == listing)
        with Session(self.engine) as session:
            return list(session.scalars(query))

    def good_rows(self) -> list[tuple]:
        """(market, system, good, listing, purchase price, sell price, trade volume) of every cached listing."""
        row = MarketGoodRow
        query = select(row.market, row.system, row.good, row.listing, row.purchase_price, row.sell_price,
                       row.trade_volume)
        with Session(self.engine) as session:
            return [tuple(found) for found in session.execute(query)]

    def prices(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Every known price of `good` (optionally in `system`, seen at or after `since`), by market."""
        query = (select(MarketGoodRow).where(MarketGoodRow.good == good, MarketGoodRow.prices_at.is_not(None))
                 .order_by(MarketGoodRow.market))
        if system is not None:
            query = query.where(MarketGoodRow.system == system)
        if since is not None:
            query = query.where(MarketGoodRow.prices_at >= since)
        with Session(self.engine) as session:
            return [_good_price(r) for r in session.scalars(query)]

    def system_prices(self, system: str, since: datetime | None = None) -> list[GoodPrice]:
        """Every known price of every good in `system` (seen at or after `since`), by market then good."""
        query = (select(MarketGoodRow).where(MarketGoodRow.system == system, MarketGoodRow.prices_at.is_not(None))
                 .order_by(MarketGoodRow.market, MarketGoodRow.good))
        if since is not None:
            query = query.where(MarketGoodRow.prices_at >= since)
        with Session(self.engine) as session:
            return [_good_price(r) for r in session.scalars(query)]

    def cheapest(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Where to buy `good`: known prices, cheapest purchase price first."""
        return sorted(self.prices(good, system, since), key=lambda p: (p.purchase_price, p.market))

    def best_sale(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Where to sell `good`: known prices, highest sell price first."""
        return sorted(self.prices(good, system, since), key=lambda p: (-p.sell_price, p.market))
