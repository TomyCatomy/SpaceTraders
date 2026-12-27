"""CacheReader: queries over the cache (and its shipyard queries)."""
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.systems.shipyard import Shipyard, ShipyardShip
from runtime.cache.keys import _SHIPYARD_SHIPS
from runtime.cache.reader_trade_records import _TradeRecordReader
from runtime.cache.views import FirstRead, ShipPrice, ShipyardView
from runtime.cache_tables import (
    ShipyardRow,
    ShipyardShipRow,
)


class CacheReader(_TradeRecordReader):
    """Read-only queries over the cache tables. Cheap to construct; every call opens its own session."""

    def shipyard(self, waypoint: str) -> ShipyardView | None:
        with Session(self.engine) as session:
            row = session.get(ShipyardRow, waypoint)
            if row is None:
                return None
            shipyard = Shipyard.model_validate_json(row.data)
            if shipyard.ships is None and row.ships is not None:
                shipyard.ships = _SHIPYARD_SHIPS.validate_json(row.ships)
            return ShipyardView(shipyard, row.fetched_at, row.prices_at)

    def shipyards(self, system: str) -> list[str]:
        """Symbols of the cached shipyards of a system."""
        with Session(self.engine) as session:
            return list(session.scalars(select(ShipyardRow.symbol).where(ShipyardRow.system == system)
                                        .order_by(ShipyardRow.symbol)))

    def shipyards_selling(self, ship_type: str, system: str | None = None) -> list[str]:
        """Cached shipyards whose `shipTypes` include `ship_type` (static: needs no prices)."""
        query = (select(ShipyardShipRow.shipyard).where(ShipyardShipRow.ship_type == ship_type)
                 .order_by(ShipyardShipRow.shipyard))
        if system is not None:
            query = query.where(ShipyardShipRow.system == system)
        with Session(self.engine) as session:
            return list(session.scalars(query))

    def ship_prices(self, ship_type: str | None, system: str | None = None,
                    since: datetime | None = None) -> list[ShipPrice]:
        """Known prices of `ship_type` (None: every type; optionally in `system`, seen at or after `since`): cheapest
        first."""
        query = select(ShipyardShipRow).where(ShipyardShipRow.prices_at.is_not(None))
        if ship_type is not None:
            query = query.where(ShipyardShipRow.ship_type == ship_type)
        if system is not None:
            query = query.where(ShipyardShipRow.system == system)
        if since is not None:
            query = query.where(ShipyardShipRow.prices_at >= since)
        with Session(self.engine) as session:
            rows = [ShipPrice(r.shipyard, r.system, r.ship_type, r.purchase_price, r.supply, r.activity, r.prices_at)
                    for r in session.scalars(query)]
        return sorted(rows, key=lambda p: (p.purchase_price, p.shipyard))

    def ship_specs(self, system: str | None = None) -> dict[str, ShipyardShip]:
        """What a ship of each type comes with (frame, reactor, engine, modules, mounts), from the last priced read
        of any cached shipyard (optionally in `system`); the newest read wins. Types never seen priced are missing."""
        query = select(ShipyardRow).where(ShipyardRow.ships.is_not(None)).order_by(ShipyardRow.prices_at)
        if system is not None:
            query = query.where(ShipyardRow.system == system)
        specs: dict[str, ShipyardShip] = {}
        with Session(self.engine) as session:
            for row in session.scalars(query):
                specs.update({ship.type: ship for ship in _SHIPYARD_SHIPS.validate_json(row.ships)})
        return specs

    def first_read(self, system: str) -> FirstRead | None:
        """Whether every marketplace of `system` has been read with prices and every shipyard with ship prices (the
        system's first full read, e.g. by scout probes); None while its waypoint list is not cached."""
        known = self.waypoints(system)
        if known is None:
            return None
        traits = {w.symbol: {t.symbol for t in w.traits or []} for w in known.value}
        markets = sorted(w for w, t in traits.items() if "MARKETPLACE" in t)
        yards = sorted(w for w, t in traits.items() if "SHIPYARD" in t)
        unread = [m for m in markets if (view := self.market(m)) is None or view.prices_at is None]
        unread_yards = [y for y in yards if (view := self.shipyard(y)) is None or view.prices_at is None]
        return FirstRead(markets=len(markets), markets_priced=len(markets) - len(unread), shipyards=len(yards),
                         shipyards_priced=len(yards) - len(unread_yards), unread_markets=unread,
                         unread_shipyards=unread_yards)
