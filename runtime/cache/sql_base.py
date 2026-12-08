"""SqlFetchCache's base: lookup and store for the fetch actors."""
from datetime import datetime
from typing import Any

from sqlalchemy import delete, or_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from models.systems.market import Market
from models.systems.shipyard import Shipyard
from runtime.cache.keys import SHIPS_LIST_KEY
from runtime.cache.reader import CacheReader
from runtime.cache.store_fleet import _store_agent, _store_contract, _store_ship, _store_snapshot
from runtime.cache.store_markets import _store_market, _store_shipyard
from runtime.cache.store_systems import _store_waypoints
from runtime.cache_tables import (
    ListSnapshotRow,
    MarketRow,
    ShipyardRow,
)


class _SqlCacheBase:
    """Answers and stores the fetch actors' reads, and drops list snapshots."""

    def __init__(self, engine: Engine, agent_symbol: str | None = None):
        """`agent_symbol` pins which agent a `FetchAgentState` gets when the database holds several."""
        self.engine = engine
        self.agent_symbol = agent_symbol
        self.reader = CacheReader(engine)

    def lookup(self, request: Any) -> tuple[Any, datetime] | None:
        match request.kind:
            case "fetch_ship":
                hit = self.reader.ship(request.ship)
            case "fetch_ships":
                hit = self.reader.fleet()
            case "fetch_waypoints":
                hit = self.reader.waypoints(request.system, request.traits)
            case "fetch_market":
                return self._lookup_market(request.waypoint)
            case "fetch_shipyard":
                return self._lookup_shipyard(request.waypoint)
            case "fetch_agent":
                hit = self.reader.agent(self.agent_symbol)
            case "fetch_contract":
                hit = self.reader.contract(request.contract_id)
            case _:
                return None
        return None if hit is None else (hit.value, hit.fetched_at)

    def store(self, request: Any) -> None:
        if request.result is None or request.fetched_at is None:
            return
        with Session(self.engine) as session, session.begin():
            match request.kind:
                case "fetch_ship":
                    _store_ship(session, request.result, request.fetched_at)
                case "fetch_ships":
                    for ship in request.result:
                        _store_ship(session, ship, request.fetched_at)
                    if request.complete:
                        _store_snapshot(session, SHIPS_LIST_KEY, SHIPS_LIST_KEY, request)
                case "fetch_waypoints":
                    _store_waypoints(session, request)
                case "fetch_market":
                    _store_market(session, request.system, request.result, request.fetched_at)
                case "fetch_shipyard":
                    _store_shipyard(session, request.system, request.result, request.fetched_at)
                case "fetch_agent":
                    _store_agent(session, request.result, request.fetched_at)
                case "fetch_contract":
                    _store_contract(session, request.result, request.fetched_at)
                case "fetch_contracts":
                    for contract in request.result:
                        _store_contract(session, contract, request.fetched_at)

    def invalidate_list(self, key: str) -> None:
        """
        Drop the list snapshot `key` and every filtered snapshot of the same base query (`waypoints_list_key(s)`
        drops the system's filtered ones too), so the next list fetch asks the API. Call it after an action that
        changes a list's membership, e.g. `invalidate_list(SHIPS_LIST_KEY)` after buying a ship. Item rows stay.
        """
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ListSnapshotRow).where(or_(ListSnapshotRow.key == key,
                                                              ListSnapshotRow.base == key)))

    def _lookup_market(self, waypoint: str) -> tuple[Market, datetime] | None:
        """The latest read as it was (price-less if it was): a cached answer never mixes reads of different ages."""
        with Session(self.engine) as session:
            row = session.get(MarketRow, waypoint)
            return None if row is None else (Market.model_validate_json(row.data), row.fetched_at)

    def _lookup_shipyard(self, waypoint: str) -> tuple[Shipyard, datetime] | None:
        """The latest read as it was (without `ships` if it had none), like markets."""
        with Session(self.engine) as session:
            row = session.get(ShipyardRow, waypoint)
            return None if row is None else (Shipyard.model_validate_json(row.data), row.fetched_at)
