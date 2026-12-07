"""
Tables of the `cache` schema (runtime/db.py): copies of game data, rebuildable from the API at any time.

Filled by `SqlFetchCache` and read by `CacheReader` (runtime/cache.py); nothing else should write them. Every row
keeps the API payload as JSON (`data`, for fidelity: it is what `lookup` returns) plus the columns queries need,
indexed. Timestamps are clock times of the API read, stored as UTC.

No migrations: after changing a column here, delete `state.cache.db` (it is rebuilt from the API).

`runtime.leases` joins `ships` by symbol (`StateStore.lease_holders_with_ships()`): keep `ShipRow.symbol`.
"""
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from runtime.db import CacheBase


class UTCDateTime(TypeDecorator):
    """A timezone-aware UTC datetime, also on SQLite (which would hand back naive datetimes)."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("cache timestamps must be timezone-aware")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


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


class WaypointRow(CacheBase):
    """One waypoint, from the latest list read that included it."""
    __tablename__ = "waypoints"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    type: Mapped[str] = mapped_column(String)
    x: Mapped[int] = mapped_column(Integer)
    y: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)  # models.systems.waypoint.Waypoint as JSON
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class WaypointTraitRow(CacheBase):
    """One trait (e.g. MARKETPLACE, SHIPYARD) of a cached waypoint."""
    __tablename__ = "waypoint_traits"

    waypoint: Mapped[str] = mapped_column(String, primary_key=True)
    trait: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    system: Mapped[str] = mapped_column(String, index=True)


class MarketRow(CacheBase):
    """
    A market. `data` is the latest read exactly as returned; trade goods (prices) are only in reads made while one
    of our ships was there, so the latest read that had them is kept apart (`trade_goods`, `prices_at`) and a
    price-less read never erases them.
    """
    __tablename__ = "markets"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    data: Mapped[str] = mapped_column(Text)  # models.systems.market.Market as JSON (latest read)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)  # latest read, with or without prices
    trade_goods: Mapped[str | None] = mapped_column(Text, nullable=True)  # list[TradeGood] JSON of the last priced read
    prices_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # when that read was made


class MarketGoodRow(CacheBase):
    """
    One good a market trades: what it is listed as (static, from every read) and its last known prices (from the
    last read with trade goods; null until a ship has been there). `purchase_price` is what we pay to buy one unit
    there, `sell_price` what we get for selling one.

    Our own purchases and sales there also record the price they were made at (write-back,
    `SqlFetchCache.note_transaction`): only that side's price and timestamp (`purchase_at` / `sell_at`). `prices_at`
    is the older of the two, so the pair is never presented as fresher than its staler side.
    """
    __tablename__ = "market_goods"

    market: Mapped[str] = mapped_column(String, primary_key=True)
    good: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    system: Mapped[str] = mapped_column(String, index=True)
    listing: Mapped[str] = mapped_column(String)  # EXPORT / IMPORT / EXCHANGE
    listed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    purchase_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sell_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trade_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supply: Mapped[str | None] = mapped_column(String, nullable=True)
    activity: Mapped[str | None] = mapped_column(String, nullable=True)
    prices_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # min(purchase_at, sell_at)
    purchase_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    sell_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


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


class SurveyRow(CacheBase):
    """
    A survey of an asteroid-type waypoint (POST /my/ships/{ship}/survey). `data` is the survey object exactly as the
    API returned it: extracting with the survey must send it back verbatim. Valid until `expiration` (server time),
    or until extractions exhaust it (the API then answers 4224 and the row should be dropped).
    """
    __tablename__ = "surveys"

    signature: Mapped[str] = mapped_column(String, primary_key=True)
    waypoint: Mapped[str] = mapped_column(String, index=True)  # the survey's `symbol`
    system: Mapped[str] = mapped_column(String, index=True)
    size: Mapped[str] = mapped_column(String)  # SMALL / MODERATE / LARGE
    expiration: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    deposits: Mapped[str] = mapped_column(Text)  # JSON list of the deposit symbols, repeats included, API order
    data: Mapped[str] = mapped_column(Text)  # the raw survey JSON (models.fleet.survey.Survey.to_api())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)  # clock time of the survey request's answer


class SurveyDepositRow(CacheBase):
    """How many of a survey's deposits are one good: one row per (survey, good), for queries by good."""
    __tablename__ = "survey_deposits"

    signature: Mapped[str] = mapped_column(String, primary_key=True)
    good: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    waypoint: Mapped[str] = mapped_column(String, index=True)
    system: Mapped[str] = mapped_column(String, index=True)
    count: Mapped[int] = mapped_column(Integer)  # deposits of this good in the survey
    total: Mapped[int] = mapped_column(Integer)  # all deposits of the survey
    expiration: Mapped[datetime] = mapped_column(UTCDateTime)  # copied from the survey, to filter without a join


class ShipyardRow(CacheBase):
    """
    A shipyard. `data` is the latest read exactly as returned; prices and specs (`ships`) are only in reads made
    while one of our ships was there, so the latest read that had them is kept apart (`ships`, `prices_at`) and a
    price-less read never erases them (as for markets).
    """
    __tablename__ = "shipyards"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String, index=True)
    data: Mapped[str] = mapped_column(Text)  # models.systems.shipyard.Shipyard as JSON (latest read)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)  # latest read, with or without prices
    ships: Mapped[str | None] = mapped_column(Text, nullable=True)  # list[ShipyardShip] JSON of the last priced read
    prices_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)  # when that read was made


class ShipyardShipRow(CacheBase):
    """
    One ship type a shipyard sells (static, from every read: `shipTypes`) and its last known price (from the last
    read with `ships`; null until one of our ships has been there).
    """
    __tablename__ = "shipyard_ships"

    shipyard: Mapped[str] = mapped_column(String, primary_key=True)
    ship_type: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    system: Mapped[str] = mapped_column(String, index=True)
    listed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    purchase_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supply: Mapped[str | None] = mapped_column(String, nullable=True)
    activity: Mapped[str | None] = mapped_column(String, nullable=True)
    prices_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
