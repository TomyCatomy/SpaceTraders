"""Cache tables of our own things: ships, the agent, contracts, and list snapshots."""
from datetime import datetime

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class ShipRow(CacheBase):
    """
    One of our ships as best known: the last full read, with its nav, fuel, cargo and cooldown replaced by newer
    action responses (write-back, `SqlFetchCache.note_ship_parts`). Each of those four parts has its own timestamp;
    `fetched_at` is the oldest of them, so a `max_age` read of the whole ship is never fresher than its stalest part.
    The other parts (registration, crew, frame, reactor, engine, modules, mounts) are as of `read_at`.
    Ships move: callers decide how old a copy they accept (`max_age`).
    """
    __tablename__ = "ships"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)  # nav.systemSymbol as last known
    waypoint: Mapped[str] = mapped_column(String, index=True)  # nav.waypointSymbol (the destination while in transit)
    status: Mapped[str] = mapped_column(String)  # nav.status: IN_TRANSIT / IN_ORBIT / DOCKED
    data: Mapped[str] = mapped_column(Text)  # models.fleet.ship.Ship as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)  # min(nav_at, fuel_at, cargo_at, cooldown_at)
    read_at: Mapped[datetime] = mapped_column(UTCDateTime)  # the last full read (GET ship or ships)
    nav_at: Mapped[datetime] = mapped_column(UTCDateTime)
    fuel_at: Mapped[datetime] = mapped_column(UTCDateTime)
    cargo_at: Mapped[datetime] = mapped_column(UTCDateTime)
    cooldown_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ListSnapshotRow(CacheBase):
    """
    A complete read of a list query (every page, nothing cut off): which items it had, in API order. Only these
    make a list fetch answerable from the cache; item rows alone never do (other items may exist). A partial read
    records none.
    """
    __tablename__ = "list_snapshots"

    key: Mapped[str] = mapped_column(String, primary_key=True)  # the query, e.g. "waypoints:X1-AB12?traits=MARKETPLACE"
    base: Mapped[str] = mapped_column(String, index=True)  # the unfiltered query, e.g. "waypoints:X1-AB12"
    total: Mapped[int] = mapped_column(Integer)  # meta.total of the read
    members: Mapped[str] = mapped_column(Text)  # JSON list of the items' keys (symbols), in API order
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class AgentRow(CacheBase):
    """The last read of an agent (ours)."""
    __tablename__ = "agents"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    headquarters: Mapped[str] = mapped_column(String)
    credits: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)  # models.agents.agent.Agent as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ContractRow(CacheBase):
    """
    One of our contracts as last returned in full: by a read, or by an accept / deliver / fulfill / negotiate
    response (each carries the whole contract).
    """
    __tablename__ = "contracts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String)
    accepted: Mapped[bool] = mapped_column(Boolean)
    fulfilled: Mapped[bool] = mapped_column(Boolean)
    data: Mapped[str] = mapped_column(Text)  # models.contracts.contract.Contract as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
