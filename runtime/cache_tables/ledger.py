"""The ledger: every credit we earned or spent, as action responses showed it, with the ship and the actor."""
from datetime import datetime

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class LedgerRow(CacheBase):
    """
    One credit movement (runtime/ledger.py): a market purchase or sale (refuels included), a ship purchase, or a
    contract payment. `actor_id` / `actor_kind` are the top-level actor that held the ship then (the job or pool it
    worked for), when known. Unlike other cache rows it is not rebuildable from the API: deleting `state.cache.db`
    loses the history. `key` makes a replayed write-back a no-op.
    """
    __tablename__ = "ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String, unique=True)  # what identifies the movement (e.g. its transaction)
    at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    kind: Mapped[str] = mapped_column(String, index=True)  # PURCHASE, SELL, SHIP_PURCHASE, CONTRACT
    amount: Mapped[int] = mapped_column(Integer)  # credits: + earned, - spent
    ship: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    good: Mapped[str | None] = mapped_column(String, nullable=True)  # trade good, ship type or contract id
    units: Mapped[int] = mapped_column(Integer, default=0)
    waypoint: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    actor_kind: Mapped[str | None] = mapped_column(String, nullable=True)
