"""Writing markets and shipyards, keeping their last known prices."""
import json
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.systems.market import Market, TradeGood
from models.systems.shipyard import Shipyard
from runtime.cache.keys import _LISTINGS
from runtime.cache.store_fleet import _older
from runtime.cache.store_trade_records import _append, _market_record, _shipyard_record
from runtime.cache.views import GoodPrice
from runtime.cache_tables import (
    MarketGoodRow,
    MarketRow,
    PriceHistoryRow,
    ShipyardRow,
    ShipyardShipRow,
)


def _fresh_row(session: Session, table: type, symbol: str, at: datetime):
    """The row of `symbol` (added if missing), or None when it holds a read newer than `at` (a retried step)."""
    row = session.get(table, symbol)
    if row is not None and row.fetched_at > at:
        return None
    if row is None:
        row = table(symbol=symbol)
        session.add(row)
    return row


def _sync_rows(session: Session, existing: dict, listed, make) -> dict:
    """Delete the rows no longer listed, add the missing ones (`make(key)`); every listed key's row."""
    for key, r in existing.items():
        if key not in listed:
            session.delete(r)
    rows = {key: existing.get(key) or make(key) for key in listed}
    session.add_all(r for key, r in rows.items() if key not in existing)
    return rows


def _store_market(session: Session, system: str, market: Market, at: datetime) -> None:
    """
    Listings always come from this read; prices only if it has trade goods, else the known ones are kept. A read
    older than the one stored (a retried step) changes nothing.
    """
    _append(session, [_market_record(t) for t in market.transactions or []])
    row = _fresh_row(session, MarketRow, market.symbol, at)
    if row is None:
        return
    row.system, row.data, row.fetched_at = system, market.model_dump_json(), at
    if market.tradeGoods is not None:
        row.trade_goods = json.dumps([g.model_dump(mode="json") for g in market.tradeGoods])
        row.prices_at = at
    _store_market_goods(session, system, market, at)


def _store_market_goods(session: Session, system: str, market: Market, at: datetime) -> None:
    prices = {g.symbol: g for g in market.tradeGoods or []}
    listed = {good: g.type for good, g in prices.items()} | {
        item.symbol: listing for field, listing in _LISTINGS for item in getattr(market, field)}
    query = select(MarketGoodRow).where(MarketGoodRow.market == market.symbol)
    existing = {r.good: r for r in session.scalars(query)}
    rows = _sync_rows(session, existing, listed, lambda good: MarketGoodRow(market=market.symbol, good=good))
    for good, r in rows.items():
        r.system, r.listing, r.listed_at = system, listed[good], at
        if good in prices:
            _store_good_price(r, prices[good], at)
    session.execute(delete(PriceHistoryRow).where(PriceHistoryRow.market == market.symbol, PriceHistoryRow.at == at))
    session.add_all(_history_row(system, market.symbol, g, at) for g in prices.values())  # one INSERT, no SELECTs


def _history_row(system: str, market: str, g: TradeGood, at: datetime) -> PriceHistoryRow:
    return PriceHistoryRow(market=market, good=g.symbol, at=at, system=system, purchase_price=g.purchasePrice,
                           sell_price=g.sellPrice, trade_volume=g.tradeVolume, supply=g.supply, activity=g.activity)


def _store_good_price(r: MarketGoodRow, g: TradeGood, at: datetime) -> None:
    """Each side's price, unless one of our transactions there saw a newer one."""
    r.trade_volume, r.supply, r.activity = g.tradeVolume, g.supply, g.activity
    if r.purchase_at is None or r.purchase_at <= at:
        r.purchase_price, r.purchase_at = g.purchasePrice, at
    if r.sell_at is None or r.sell_at <= at:
        r.sell_price, r.sell_at = g.sellPrice, at
    r.prices_at = _older(r.purchase_at, r.sell_at)


def _good_price(r: MarketGoodRow) -> GoodPrice:
    return GoodPrice(r.market, r.system, r.good, r.listing, r.purchase_price, r.sell_price, r.trade_volume, r.supply,
                     r.activity, r.prices_at, r.purchase_at, r.sell_at)


def _store_shipyard(session: Session, system: str, shipyard: Shipyard, at: datetime) -> None:
    """
    Ship types always come from this read; prices and specs only if it has `ships`, else the known ones are kept. A
    read older than the one stored (a retried step) changes nothing.
    """
    _append(session, [_shipyard_record(t) for t in shipyard.transactions or []])
    row = _fresh_row(session, ShipyardRow, shipyard.symbol, at)
    if row is None:
        return
    row.system, row.data, row.fetched_at = system, shipyard.model_dump_json(), at
    if shipyard.ships is not None:
        row.ships = json.dumps([ship.model_dump(mode="json") for ship in shipyard.ships])
        row.prices_at = at
    _store_shipyard_ships(session, system, shipyard, at)


def _store_shipyard_ships(session: Session, system: str, shipyard: Shipyard, at: datetime) -> None:
    priced = {ship.type: ship for ship in shipyard.ships or []}
    listed = {t.type for t in shipyard.shipTypes} | set(priced)
    query = select(ShipyardShipRow).where(ShipyardShipRow.shipyard == shipyard.symbol)
    existing = {r.ship_type: r for r in session.scalars(query)}
    rows = _sync_rows(session, existing, listed, lambda t: ShipyardShipRow(shipyard=shipyard.symbol, ship_type=t))
    for ship_type, r in rows.items():
        r.system, r.listed_at = system, at
        if (ship := priced.get(ship_type)) is not None:
            r.purchase_price, r.supply, r.activity, r.prices_at = ship.purchasePrice, ship.supply, ship.activity, at
