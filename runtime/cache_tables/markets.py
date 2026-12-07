"""Cache tables of markets and shipyards, with their goods and ship types and last known prices."""
from datetime import datetime

from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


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
