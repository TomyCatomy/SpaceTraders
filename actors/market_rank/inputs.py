"""What the ranking reads from the cache: marketplaces and their last priced read, gates, trading ships. Plain SQL,
no model parsing but the ships'; what never changes (coordinates, traits, gates) is kept for `STATIC_FOR`."""
import json
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.engine import Engine

from actors.market_rank.frequent import visits
from actors.market_rank.score import Market
from actors.market_rank.weights import RankWeights
from actors.scout.worth import FUEL_GOODS
from runtime.cache_tables import (
    JumpGateRow,
    LedgerRow,
    MarketGoodRow,
    MarketRow,
    ShipRow,
    ShipyardRow,
    WaypointRow,
    WaypointTraitRow,
)

STATIC_FOR = timedelta(minutes=10)


class Price(NamedTuple):
    purchasePrice: int
    sellPrice: int
    tradeVolume: int


@dataclass
class Snapshot:
    markets: list[Market]
    coords: dict[str, tuple[int, int]]
    shipyards: set[str]
    links: dict[str, list[str]]
    unbuilt: set[str]  # systems whose gate is under construction
    traders: set[str]  # systems with a trading ship
    ships: dict[str, tuple[str, int]]  # ship -> (its waypoint, its speed)
    goods: dict[str, list]  # market -> (good, listing, price or None)
    visits: dict[str, int] = field(default_factory=dict)  # market -> recent trading visits (frequent.py)
    priced: set[str] = field(default_factory=set)  # markets whose goods' prices have been seen (ever)


class CacheSource:
    def __init__(self, engine: Engine, trading_cargo: int):
        self.engine, self.trading_cargo = engine, trading_cargo
        self._static: tuple | None = None
        self._at: datetime | None = None

    def read(self, now: datetime, w: RankWeights | None = None) -> Snapshot:
        """`w`: count the recent visits its frequent boost needs (None, or no boost: none)."""
        with self.engine.connect() as db:
            if self._static is None or now - self._at >= STATIC_FOR:
                self._static, self._at = _static(db), now
            coords, places, yards, links, unbuilt = self._static
            read = _read_at(db, places, yards)
            priced = set(db.scalars(select(MarketRow.symbol).where(MarketRow.prices_at.is_not(None))))
            goods = _goods(db)
            ships, traders, trading = _ships(db, self.trading_cargo)
            used = {}
            if w is not None and w.frequent_boost > 0:
                used = visits(_trades(db, now - timedelta(hours=w.frequent_hours), trading), w)
        idle = {m for m, listed in goods.items() if all(good in FUEL_GOODS for good, _, _ in listed)}
        markets = [Market(m, system, read[m], m in idle and read[m] is not None) for m, system in places.items()]
        return Snapshot(markets, coords, yards, links, unbuilt, traders, ships, goods, used, priced)

    def reread(self, snapshot: Snapshot) -> Snapshot:
        """`snapshot` with the last reads as they are now (the rest kept): for a pass that took a while."""
        with self.engine.connect() as db:
            read = _read_at(db, [m.symbol for m in snapshot.markets], snapshot.shipyards)
        return replace(snapshot, markets=[m._replace(read_at=read[m.symbol]) for m in snapshot.markets])


def _read_at(db, markets, yards: set[str]) -> dict[str, datetime | None]:
    """Market -> its last priced read (at a shipyard never priced: None, as never read)."""
    priced = dict(db.execute(select(MarketRow.symbol, MarketRow.prices_at)).all())
    yard_at = dict(db.execute(select(ShipyardRow.symbol, ShipyardRow.prices_at)).all())
    return {m: None if m in yards and yard_at.get(m) is None else priced.get(m) for m in markets}


def _static(db) -> tuple:
    traits = db.execute(select(WaypointTraitRow.waypoint, WaypointTraitRow.system, WaypointTraitRow.trait)
                        .where(WaypointTraitRow.trait.in_(["MARKETPLACE", "SHIPYARD"]))).all()
    places = {w: system for w, system, trait in traits if trait == "MARKETPLACE"}
    yards = {w for w, _, trait in traits if trait == "SHIPYARD"}
    coords = {w: (x, y) for w, x, y in db.execute(select(WaypointRow.symbol, WaypointRow.x, WaypointRow.y))}
    links = {system: [c.rsplit("-", 1)[0] for c in json.loads(data)["connections"]]
             for system, data in db.execute(select(JumpGateRow.system, JumpGateRow.data))}
    gates = db.execute(select(WaypointRow.system, WaypointRow.data).where(WaypointRow.type == "JUMP_GATE"))
    unbuilt = {system for system, data in gates if json.loads(data).get("isUnderConstruction")}
    return coords, places, yards, links, unbuilt


def _goods(db) -> dict[str, list]:
    listed: dict[str, list] = defaultdict(list)
    row = MarketGoodRow
    for market, good, listing, buy, sell, volume in db.execute(select(
            row.market, row.good, row.listing, row.purchase_price, row.sell_price, row.trade_volume)):
        price = None if None in (buy, sell, volume) else Price(buy, sell, volume)
        listed[market].append((good, listing, price))
    return listed


def _trades(db, since: datetime, ships: set[str]) -> list[tuple[str, str, datetime]]:
    """(ship, market, when) of the cargo `ships` bought and sold since. Filtered here: SQL would pick the kind index."""
    row = LedgerRow
    rows = db.execute(select(row.ship, row.waypoint, row.at, row.kind, row.good).where(row.at >= since))
    return [(ship, market, at) for ship, market, at, kind, good in rows
            if kind in ("PURCHASE", "SELL") and good not in FUEL_GOODS and ship in ships]


def _ships(db, trading_cargo: int) -> tuple[dict[str, tuple[str, int]], set[str], set[str]]:
    """(ship -> (waypoint, speed), the systems with a trading ship, the trading ships)."""
    ships, traders, trading = {}, set(), set()
    for symbol, system, waypoint, data in db.execute(select(ShipRow.symbol, ShipRow.system, ShipRow.waypoint,
                                                            ShipRow.data)):
        ship = json.loads(data)
        ships[symbol] = waypoint, ship["engine"]["speed"]
        if ship["cargo"]["capacity"] >= trading_cargo:
            traders.add(system)
            trading.add(symbol)
    return ships, traders, trading
