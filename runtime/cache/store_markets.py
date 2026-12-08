"""Writing markets and shipyards, keeping their last known prices."""
import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.systems.market import Market
from models.systems.shipyard import Shipyard
from runtime.cache.keys import _LISTINGS
from runtime.cache.store_fleet import _older
from runtime.cache.views import GoodPrice
from runtime.cache_tables import (
    MarketGoodRow,
    MarketRow,
    ShipyardRow,
    ShipyardShipRow,
)


def _store_market(session: Session, system: str, market: Market, at: datetime) -> None:
    """
    Listings always come from this read; prices only if it has trade goods, else the known ones are kept. A read
    older than the one stored (a retried step) changes nothing.
    """
    row = session.get(MarketRow, market.symbol)
    if row is not None and row.fetched_at > at:
        return
    priced = market.tradeGoods is not None
    if row is None:
        row = MarketRow(symbol=market.symbol)
        session.add(row)
    row.system, row.data, row.fetched_at = system, market.model_dump_json(), at
    if priced:
        row.trade_goods = json.dumps([g.model_dump(mode="json") for g in market.tradeGoods])
        row.prices_at = at

    listed = {item.symbol: listing for field, listing in _LISTINGS for item in getattr(market, field)}
    prices = {g.symbol: g for g in market.tradeGoods or []}
    for good, g in prices.items():
        listed.setdefault(good, g.type)
    existing = {r.good: r for r in session.scalars(select(MarketGoodRow).where(MarketGoodRow.market == market.symbol))}
    for good, r in existing.items():
        if good not in listed:
            session.delete(r)
    for good, listing in listed.items():
        r = existing.get(good)
        if r is None:
            r = MarketGoodRow(market=market.symbol, good=good)
            session.add(r)
        r.system, r.listing, r.listed_at = system, listing, at
        if good in prices:  # each side unless one of our transactions there saw a newer price
            g = prices[good]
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
    row = session.get(ShipyardRow, shipyard.symbol)
    if row is not None and row.fetched_at > at:
        return
    if row is None:
        row = ShipyardRow(symbol=shipyard.symbol)
        session.add(row)
    row.system, row.data, row.fetched_at = system, shipyard.model_dump_json(), at
    if shipyard.ships is not None:
        row.ships = json.dumps([ship.model_dump(mode="json") for ship in shipyard.ships])
        row.prices_at = at

    listed = {t.type for t in shipyard.shipTypes} | {ship.type for ship in shipyard.ships or []}
    priced = {ship.type: ship for ship in shipyard.ships or []}
    existing = {r.ship_type: r for r in session.scalars(
        select(ShipyardShipRow).where(ShipyardShipRow.shipyard == shipyard.symbol))}
    for ship_type, r in existing.items():
        if ship_type not in listed:
            session.delete(r)
    for ship_type in listed:
        r = existing.get(ship_type)
        if r is None:
            r = ShipyardShipRow(shipyard=shipyard.symbol, ship_type=ship_type)
            session.add(r)
        r.system, r.listed_at = system, at
        if ship_type in priced:
            ship = priced[ship_type]
            r.purchase_price, r.supply, r.activity, r.prices_at = (ship.purchasePrice, ship.supply, ship.activity,
                                                                   at)
