"""CacheReader's first-read query: which markets and shipyards of systems are still unread."""
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from runtime.cache.keys import waypoints_list_key
from runtime.cache.reader_trade_records import _TradeRecordReader
from runtime.cache.views import FirstRead
from runtime.cache_tables import ListSnapshotRow, MarketRow, ShipyardRow, WaypointRow, WaypointTraitRow


class _FirstReadReader(_TradeRecordReader):
    """`first_read` without parsing a waypoint, market or shipyard: only which of them have a priced read."""

    def first_read(self, system: str) -> FirstRead | None:
        """Whether every marketplace of `system` has been read with prices and every shipyard with ship prices (the
        system's first full read, e.g. by scout probes); None while its waypoint list is not cached."""
        return self.first_reads([system]).get(system)

    def first_reads(self, systems: list[str]) -> dict[str, FirstRead]:
        """`first_read` of many systems in a few queries; systems whose waypoint list is not cached are left out."""
        keys = {waypoints_list_key(system): system for system in systems}
        with Session(self.engine) as session:
            members = {keys[key]: json.loads(found) for key, found in session.execute(
                select(ListSnapshotRow.key, ListSnapshotRow.members).where(ListSnapshotRow.key.in_(keys)))}
            cached = set(session.scalars(select(WaypointRow.symbol).where(WaypointRow.system.in_(members))))
            traits: dict[str, set[str]] = {}
            for waypoint, trait in session.execute(select(WaypointTraitRow.waypoint, WaypointTraitRow.trait).where(
                    WaypointTraitRow.system.in_(members), WaypointTraitRow.trait.in_(("MARKETPLACE", "SHIPYARD")))):
                traits.setdefault(waypoint, set()).add(trait)
            priced = {table: set(session.scalars(select(table.symbol).where(table.system.in_(members),
                                                                             table.prices_at.is_not(None))))
                      for table in (MarketRow, ShipyardRow)}
        return {system: _progress(found, traits, priced[MarketRow], priced[ShipyardRow])
                for system, found in members.items() if cached.issuperset(found)}


def _progress(waypoints: list[str], traits: dict[str, set[str]], markets_read: set[str],
              yards_read: set[str]) -> FirstRead:
    markets = sorted(w for w in waypoints if "MARKETPLACE" in traits.get(w, ()))
    yards = sorted(w for w in waypoints if "SHIPYARD" in traits.get(w, ()))
    unread = [m for m in markets if m not in markets_read]
    unread_yards = [y for y in yards if y not in yards_read]
    return FirstRead(markets=len(markets), markets_priced=len(markets) - len(unread), shipyards=len(yards),
                     shipyards_priced=len(yards) - len(unread_yards), unread_markets=unread,
                     unread_shipyards=unread_yards)
