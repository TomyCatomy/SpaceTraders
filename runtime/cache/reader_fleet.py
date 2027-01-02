"""CacheReader's first layer: our ships, agent and contracts, and list snapshots."""
import json
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Ship
from runtime.cache.keys import SHIPS_LIST_KEY, ListSnapshot
from runtime.cache.present import as_of
from runtime.cache.views import Cached
from runtime.cache_tables import (
    AgentRow,
    ContractRow,
    ListSnapshotRow,
    ShipRow,
)
from runtime.clock import Clock


class _FleetReader:
    """Queries over our own things (ships, the agent, contracts) and the list snapshots."""

    def __init__(self, engine: Engine):
        self.engine = engine  # must come from runtime/db.py (it maps the cache schema)
        self._clock: Clock | None = None  # None (an offline reader): ships are served as stored
        self._margin = timedelta()

    def bind_clock(self, clock: Clock, margin: timedelta) -> None:
        """From now on ships are served as of `clock` (present.py), `margin` late: the server's clock may lag ours."""
        self._clock, self._margin = clock, margin

    def _ship(self, data: str) -> Ship:
        return self._now(Ship.model_validate_json(data))

    def _now(self, ship: Ship) -> Ship:
        return ship if self._clock is None else as_of(ship, self._clock.now() - self._margin)

    def ship(self, symbol: str) -> Cached[Ship] | None:
        with Session(self.engine) as session:
            row = session.get(ShipRow, symbol)
            return None if row is None else Cached(self._ship(row.data), row.fetched_at)

    def ship_written_back(self, symbol: str) -> Cached[Ship] | None:
        """The ship with every write-back applied, dated by its last full read (`fetched_at` is that of its stalest
        part, which an action that never touches a part, e.g. a probe's cargo, leaves old)."""
        with Session(self.engine) as session:
            row = session.get(ShipRow, symbol)
            return None if row is None else Cached(self._ship(row.data), row.read_at)

    def ships(self, system: str | None = None, waypoint: str | None = None) -> list[Cached[Ship]]:
        """Cached ships, optionally only those last seen in `system` / at (or flying to) `waypoint`."""
        query = select(ShipRow).order_by(ShipRow.symbol)
        if system is not None:
            query = query.where(ShipRow.system == system)
        if waypoint is not None:
            query = query.where(ShipRow.waypoint == waypoint)
        with Session(self.engine) as session:
            return [Cached(self._ship(r.data), r.fetched_at) for r in session.scalars(query)]

    def agent(self, symbol: str | None = None) -> Cached[Agent] | None:
        """The agent `symbol`, or with None the most recently read agent."""
        query = select(AgentRow).order_by(AgentRow.fetched_at.desc()).limit(1)
        if symbol is not None:
            query = query.where(AgentRow.symbol == symbol)
        with Session(self.engine) as session:
            row = session.scalars(query).first()
            return None if row is None else Cached(Agent.model_validate_json(row.data), row.fetched_at)

    def contract(self, contract_id: str) -> Cached[Contract] | None:
        with Session(self.engine) as session:
            row = session.get(ContractRow, contract_id)
            return None if row is None else Cached(Contract.model_validate_json(row.data), row.fetched_at)

    def contracts(self) -> list[Cached[Contract]]:
        """Every cached contract (no completeness: contracts never read may exist), by id."""
        with Session(self.engine) as session:
            return [Cached(Contract.model_validate_json(r.data), r.fetched_at)
                    for r in session.scalars(select(ContractRow).order_by(ContractRow.id))]

    def fleet(self) -> Cached[list[Ship]] | None:
        """All our ships from the complete ships snapshot (`FetchShipsState`), or None if there is none."""
        hit = self._from_snapshot(SHIPS_LIST_KEY, ShipRow, Ship)
        return None if hit is None else Cached([self._now(ship) for ship in hit.value], hit.fetched_at)

    def list_snapshot(self, key: str) -> ListSnapshot | None:
        with Session(self.engine) as session:
            row = session.get(ListSnapshotRow, key)
            return None if row is None else ListSnapshot(row.key, row.total, json.loads(row.members), row.fetched_at)

    def _from_snapshot(self, key: str, row_type, model) -> Cached[list] | None:
        """The snapshot's items in API order from their item rows; None if there is no snapshot or an item is gone."""
        snapshot = self.list_snapshot(key)
        if snapshot is None:
            return None
        with Session(self.engine) as session:
            rows = {r.symbol: r.data for r in session.scalars(
                select(row_type).where(row_type.symbol.in_(snapshot.members)))}
        if len(rows) < len(set(snapshot.members)):
            return None
        return Cached([model.model_validate_json(rows[m]) for m in snapshot.members], snapshot.fetched_at)
