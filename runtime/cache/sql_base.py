"""SqlFetchCache's base: lookup and store for the fetch actors."""
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import delete, or_
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from models.fleet.ship import Ship
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from runtime.cache.keys import SHIPS_LIST_KEY
from runtime.cache.reader import CacheReader
from runtime.cache.store_fleet import (
    _join_read_since,
    _join_snapshot,
    _leave_snapshot,
    _store_agent,
    _store_contract,
    _store_ship,
    _store_snapshot,
)
from runtime.cache.store_markets import _store_market, _store_shipyard
from runtime.cache.store_supply import _store_supply_chain
from runtime.cache.store_systems import _store_construction, _store_jump_gate, _store_waypoint, _store_waypoints
from runtime.cache.store_trade_records import seed_trade_records
from runtime.cache_tables import (
    ListSnapshotRow,
    MarketRow,
    ShipRow,
    ShipyardRow,
)
from runtime.clock import Clock


class _SqlCacheBase:
    """Answers and stores the fetch actors' reads, and drops list snapshots."""

    def __init__(self, engine: Engine, agent_symbol: str | None = None):
        """`agent_symbol` pins which agent a `FetchAgentState` gets when the database holds several."""
        self.engine = engine
        self.agent_symbol = agent_symbol
        self.reader = CacheReader(engine)
        self.fleet_changes = 0  # times the fleet's membership changed (a fleet read in flight checks it)
        seed_trade_records(engine)

    def bind_clock(self, clock: Clock, margin: timedelta) -> None:
        """The clock ships are served as of (`StepContext` binds it)."""
        self.reader.bind_clock(clock, margin)

    def lookup(self, request: Any) -> tuple[Any, datetime] | None:
        if request.kind in ("fetch_market", "fetch_shipyard"):
            return self._lookup_place(request)
        hit = self._reader_hit(request)
        return None if hit is None else (hit.value, hit.fetched_at)

    def _reader_hit(self, request: Any):
        read = _READS.get(request.kind)
        return None if read is None else read(self, request)

    def _lookup_place(self, request: Any) -> tuple[Any, datetime] | None:
        if request.kind == "fetch_market":
            return self._lookup_market(request.waypoint)
        return self._lookup_shipyard(request.waypoint)

    def store(self, request: Any) -> None:
        if request.result is None or request.fetched_at is None:
            return
        store = _STORES.get(request.kind)
        if store is not None:
            with Session(self.engine) as session, session.begin():
                store(session, request, request.result, request.fetched_at)

    def invalidate_list(self, key: str) -> None:
        """
        Drop the list snapshot `key` and every filtered snapshot of the same base query (`waypoints_list_key(s)`
        drops the system's filtered ones too), so the next list fetch asks the API. Call it after an action that
        changes a list's membership in a way that cannot be applied to it. Item rows stay.
        """
        self.fleet_changes += key == SHIPS_LIST_KEY
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ListSnapshotRow).where(or_(ListSnapshotRow.key == key,
                                                              ListSnapshotRow.base == key)))

    def note_bought(self, ship: Ship, at: datetime) -> None:
        """A ship just bought, whole: stored, and added to the complete fleet list if there is one."""
        with Session(self.engine) as session, session.begin():
            _store_ship(session, ship, at)
            _join_snapshot(session, SHIPS_LIST_KEY, [ship.symbol])

    def forget_ship(self, symbol: str) -> None:
        """Drop a ship that is gone (scrapped), also from the fleet list, which stays complete without a reload."""
        self.fleet_changes += 1  # a list read in flight may still have it: it then drops its snapshot
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ShipRow).where(ShipRow.symbol == symbol))
            _leave_snapshot(session, SHIPS_LIST_KEY, symbol)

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


def _store_ships(session: Session, request: Any, ships: list, at: datetime) -> None:
    for ship in ships:
        _store_ship(session, ship, at)
    if request.complete:
        _store_snapshot(session, SHIPS_LIST_KEY, SHIPS_LIST_KEY, request)
        _join_read_since(session, SHIPS_LIST_KEY, at)


def _store_contracts(session: Session, request: Any, contracts: list, at: datetime) -> None:
    for contract in contracts:
        _store_contract(session, contract, at)


_READS: dict[str, Callable[[_SqlCacheBase, Any], Any]] = {
    "fetch_ship": lambda cache, request: (cache.reader.ship_written_back(request.ship) if request.written_back
                                          else cache.reader.ship(request.ship)),
    "fetch_ships": lambda cache, request: cache.reader.fleet(),
    "fetch_waypoints": lambda cache, request: cache.reader.waypoints(request.system, request.traits),
    "fetch_agent": lambda cache, request: cache.reader.agent(cache.agent_symbol),
    "fetch_contract": lambda cache, request: cache.reader.contract(request.contract_id),
    "fetch_jump_gate": lambda cache, request: cache.reader.jump_gate(request.waypoint),
    "fetch_supply_chain": lambda cache, request: cache.reader.supply_chain(),
}

_STORES: dict[str, Callable[[Session, Any, Any, datetime], None]] = {
    "fetch_ship": lambda session, request, ship, at: _store_ship(session, ship, at),
    "fetch_ships": _store_ships,
    "fetch_waypoints": lambda session, request, _, at: _store_waypoints(session, request),
    "fetch_waypoint": _store_waypoint,
    "fetch_market": lambda session, request, market, at: _store_market(session, request.system, market, at),
    "fetch_shipyard": lambda session, request, yard, at: _store_shipyard(session, request.system, yard, at),
    "fetch_agent": lambda session, request, agent, at: _store_agent(session, agent, at),
    "fetch_contract": lambda session, request, contract, at: _store_contract(session, contract, at),
    "fetch_contracts": _store_contracts,
    "fetch_jump_gate": lambda session, request, _, at: _store_jump_gate(session, request),
    "fetch_supply_chain": lambda session, request, chain, at: _store_supply_chain(session, chain, at),
    "fetch_construction": lambda session, request, site, at: _store_construction(session, site, at),  # not read
}
