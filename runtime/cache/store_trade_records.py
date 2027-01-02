"""Appending the transactions of market and shipyard reads to `trade_records`, and seeding it from cached reads."""
import json
from itertools import chain

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from models.systems.market import Transaction
from models.systems.shipyard import ShipyardTransaction
from runtime.cache.views import system_of
from runtime.cache_tables import MarketRow, ShipyardRow, TradeRecordRow


def _market_record(t: Transaction) -> dict:
    """The agent is the ship symbol without its final -suffix."""
    return dict(waypoint=t.waypointSymbol, system=system_of(t.waypointSymbol), at=t.timestamp,
                agent=t.shipSymbol.rsplit("-", 1)[0], ship=t.shipSymbol, good=t.tradeSymbol, type=t.type,
                units=t.units, price_per_unit=t.pricePerUnit, total_price=t.totalPrice)


def _shipyard_record(t: ShipyardTransaction) -> dict:
    return dict(waypoint=t.waypointSymbol, system=system_of(t.waypointSymbol), at=t.timestamp, agent=t.agentSymbol,
                ship="", good=t.shipType, type="SHIP_PURCHASE", units=1, price_per_unit=t.price, total_price=t.price)


def _append(session: Session, records: list[dict]) -> None:
    """One INSERT for all of them; records already there are ignored. No queries."""
    if not records:
        return
    dialect = sqlite if session.get_bind().dialect.name == "sqlite" else postgresql
    session.execute(dialect.insert(TradeRecordRow.__table__).on_conflict_do_nothing(), records)


def _cached(session: Session, table: type, model: type, record) -> list[dict]:
    """The records of every cached read in `table`."""
    reads = (json.loads(data).get("transactions") or [] for data in session.scalars(select(table.data)))
    return [record(model.model_validate(t)) for t in chain.from_iterable(reads)]


def seed_trade_records(engine: Engine) -> None:
    """While the table is empty (a database from before it), fill it from the reads already cached."""
    with Session(engine) as session, session.begin():
        if session.execute(select(TradeRecordRow.at).limit(1)).first() is not None:
            return
        _append(session, _cached(session, MarketRow, Transaction, _market_record))
        _append(session, _cached(session, ShipyardRow, ShipyardTransaction, _shipyard_record))
