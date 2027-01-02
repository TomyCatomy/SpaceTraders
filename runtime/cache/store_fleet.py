"""Writing ships (part by part), the agent, contracts and list snapshots (and ships joining the fleet's)."""
import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Ship
from runtime.cache_tables import (
    AgentRow,
    ContractRow,
    ListSnapshotRow,
    ShipRow,
)

SHIP_PARTS = ("nav", "fuel", "cargo", "cooldown")  # the parts of a ship that action responses carry


def _older(a: datetime | None, b: datetime | None) -> datetime | None:
    return None if a is None or b is None else min(a, b)


def _store_ship(session: Session, ship: Ship, at: datetime) -> None:
    _upsert_ship(session, ship.symbol, at, ship, {})


def _upsert_ship(session: Session, symbol: str, at: datetime, full: Ship | None, parts: dict[str, Any]) -> bool:
    """
    Merge a full read (`full`) and/or some parts (`parts`) seen at `at` into the cached ship: every part, and the
    rest of the ship, is replaced only by data at least as new as what is stored. Without a row, only a full read
    is stored (False otherwise).
    """
    row = session.get(ShipRow, symbol)
    if row is None and full is None:
        return False
    row, ship = (_new_ship_row(session, symbol, at), full) if row is None else (row, _merged_ship(row, at, full, parts))
    row.system, row.waypoint, row.status = ship.nav.systemSymbol, ship.nav.waypointSymbol, ship.nav.status
    row.data = ship.model_dump_json()
    row.fetched_at = min(getattr(row, f"{p}_at") for p in SHIP_PARTS)
    return True


def _new_ship_row(session: Session, symbol: str, at: datetime) -> ShipRow:
    row = ShipRow(symbol=symbol, read_at=at, **{f"{p}_at": at for p in SHIP_PARTS})
    session.add(row)
    return row


def _merged_ship(row: ShipRow, at: datetime, full: Ship | None, parts: dict[str, Any]) -> Ship:
    """The stored ship with what is at least as new as it in `full` and `parts`; updates the row's part times."""
    ship = Ship.model_validate_json(row.data)
    if full is not None:
        if at >= row.read_at:  # the static parts; parts known newer than this read are kept
            ship = full.model_copy(update={p: getattr(ship, p) for p in SHIP_PARTS if getattr(row, f"{p}_at") > at})
            row.read_at = at
        parts = {p: getattr(full, p) for p in SHIP_PARTS}
    newer = {part: value for part, value in parts.items() if at >= getattr(row, f"{part}_at")}
    for part in newer:
        setattr(row, f"{part}_at", at)
    return ship.model_copy(update=newer)


def _store_agent(session: Session, agent: Agent, at: datetime) -> None:
    row = session.get(AgentRow, agent.symbol)
    if row is not None and row.fetched_at > at:
        return
    session.merge(AgentRow(symbol=agent.symbol, headquarters=agent.headquarters, credits=agent.credits,
                           data=agent.model_dump_json(), fetched_at=at))


def _store_contract(session: Session, contract: Contract, at: datetime) -> None:
    row = session.get(ContractRow, contract.id)
    if row is not None and row.fetched_at > at:
        return
    session.merge(ContractRow(id=contract.id, type=contract.type, accepted=contract.accepted,
                              fulfilled=contract.fulfilled, data=contract.model_dump_json(), fetched_at=at))


def _store_snapshot(session: Session, key: str, base: str, request: Any) -> None:
    """Record a complete list read (unless a newer snapshot of the same query is stored)."""
    row = session.get(ListSnapshotRow, key)
    if row is not None and row.fetched_at > request.fetched_at:
        return
    session.merge(ListSnapshotRow(key=key, base=base, total=request.total, fetched_at=request.fetched_at,
                                  members=json.dumps([item.symbol for item in request.result])))


def _join_snapshot(session: Session, key: str, symbols: list[str]) -> None:
    """Add new members (a ship bought) to the snapshot `key`, if there is one; it stays as old as its read."""
    row = session.get(ListSnapshotRow, key)
    if row is None:
        return
    members = json.loads(row.members)
    if new := [symbol for symbol in symbols if symbol not in members]:
        row.members, row.total = json.dumps(members + new), row.total + len(new)


def _leave_snapshot(session: Session, key: str, symbol: str) -> None:
    """Take a member that is gone (a ship scrapped) out of the snapshot `key`; it stays as old as its read."""
    row = session.get(ListSnapshotRow, key)
    if row is not None and symbol in (members := json.loads(row.members)):
        row.members, row.total = json.dumps([m for m in members if m != symbol]), row.total - 1


def _join_read_since(session: Session, key: str, since: datetime) -> None:
    """A fleet list read that began at `since` may lack a ship bought while its pages were read: every ship read in
    full since then exists, so it joins the snapshot."""
    _join_snapshot(session, key, list(session.scalars(
        select(ShipRow.symbol).where(ShipRow.read_at >= since).order_by(ShipRow.symbol))))
