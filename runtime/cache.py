"""
The persistent game-data cache: `SqlFetchCache` (the fetch actors' `FetchCache`, runtime/fetch_cache.py) and
`CacheReader` (queries over what it holds). Tables: runtime/cache_tables.py, in the `cache` schema.

    store = StateStore.sqlite("state.db")              # the cache lives in state.cache.db next to it
    cache = SqlFetchCache(store.engine)
    ctx = StepContext(api, clock, cache=cache)          # every fetch actor now reads and fills it
    cache.reader.cheapest("IRON_ORE", system="X1-AB12")  # "where do I buy X cheapest", from known prices

Writes happen inside fetch steps but outside the actor state transaction (another database file). That is fine: the
cache is only ever a copy of the API, `store` is an idempotent upsert, and a step retried after a crash writes the
same rows again.

What `lookup` returns for a single item is one past API answer and when it was read. Markets are the case where
that matters: prices (`tradeGoods`) are only included while one of our ships is at the market, so a price-less read
is cached as such, but the prices from the last priced read are kept and stay queryable through
`CacheReader.market()` and the price queries, each with its own `prices_at`. Shipyards work the same way: `shipTypes`
are always returned, `ships` (prices and specs) only with one of our ships there (`CacheReader.shipyard()`,
`shipyards_selling()`, `ship_prices()`, `ship_specs()`).

List fetches (`FetchListState`: waypoints of a system, our ships) are answered only from a complete, fresh list
snapshot of that exact query (`list_snapshots`: key, total, member keys, fetched_at), never from item rows alone,
which single-item fetches also write: the cache cannot know whether other items exist. A partial read (cut short by
`max_count`) records no snapshot. An unfiltered snapshot also answers a filtered query when the filter can be
evaluated on the cached items (waypoint `traits`). The answer's `fetched_at` is the snapshot's; its items are the
newest cached copies (at least that new). `invalidate_list(key)` drops a snapshot after an action that changes
membership (buying a ship).

Write-back: actors also hand the cache what their action responses show (`note_*` below; called through
runtime/writeback.py, which skips a cache without them), so a later `max_age` fetch is answered without a request:
- Ships: `note_ship_parts(symbol, at, nav=, fuel=, cargo=, cooldown=)` replaces those parts of the cached ship, each
  only if `at` is not older than that part's own timestamp. A ship never read in full is skipped (an action response
  is not a whole ship): the write returns False and nothing is stored. A ship's `fetched_at` (what `lookup` and
  `CacheReader.ship` give) is the OLDEST of its nav / fuel / cargo / cooldown timestamps, so patching one part never
  makes the whole ship look fresher than its stalest part; the rest (crew, frame, engine, mounts, ...) is as of the
  last full read (`ShipRow.read_at`), as nothing we do changes it except wear.
- Agent: `note_agent(agent, at)` from purchase / sell / refuel / accept / fulfill responses (the whole agent).
- Prices: `note_transaction(transaction, at)` records the price per unit of one of our purchases (refuels included)
  or sales as that good's purchase or sell price at that market (`market_goods`), only that side and only if not
  older than what is known. A good the cache never saw listed there, and a free transaction (refuel from cargo), are
  skipped. `prices_at` is the older side's time, so the price queries' `since` filters stay honest; `market()` keeps
  showing the last full read.
- Contracts: `note_contract(contract, at)` from accept / deliver / fulfill / negotiate (each returns the whole
  contract); contract reads are stored too, and `FetchContractState` with a `max_age` is answered from them.
- `note_ship(ship, at)` and `note_market(system, market, at)` store full reads made outside a fetch actor (reconcile
  GETs, NavigateTo's FUEL market read), exactly as a fetch would.
Timestamps are clock times of the response (like fetches), not the API's own `timestamp` fields. Every write is an
idempotent upsert that ignores data older than what is stored, so a replayed step is harmless; it runs in its own
transaction after the request, so a crash may lose it (the next read refreshes it). Actors keep what they decide on
in their own state: the cache is never the only record.

Surveys are not fetches: `SurveyWaypoint` (actors/survey.py) writes them with `store_surveys`; the reader's
`surveys` / `best_survey` / `waypoint_yield` skip expired ones, and a mining actor drops an exhausted one with
`drop_survey`. The raw survey JSON is kept, since extracting with a survey must send it back verbatim.
"""
import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Generic, TypeVar

from pydantic import TypeAdapter
from sqlalchemy import delete, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Fuel, Ship, ShipCargo, ShipCooldown, ShipNav
from models.fleet.survey import Survey
from models.systems.market import Market, TradeGood, Transaction
from models.systems.shipyard import Shipyard, ShipyardShip
from models.systems.waypoint import Waypoint
from runtime.cache_tables import (
    AgentRow,
    ContractRow,
    ListSnapshotRow,
    MarketGoodRow,
    MarketRow,
    ShipRow,
    ShipyardRow,
    ShipyardShipRow,
    SurveyDepositRow,
    SurveyRow,
    WaypointRow,
    WaypointTraitRow,
)

T = TypeVar("T")


def list_key(base: str, **filters: str | None) -> str:
    """The snapshot key of a list query: `base` plus its filters that are set, e.g. "waypoints:X1?traits=MARKET"."""
    parts = "&".join(f"{name}={value}" for name, value in sorted(filters.items()) if value is not None)
    return f"{base}?{parts}" if parts else base


def waypoints_list_key(system: str, traits: str | None = None) -> str:
    return list_key(f"waypoints:{system}", traits=traits)


SHIPS_LIST_KEY = "ships"


@dataclass(frozen=True)
class ListSnapshot:
    key: str
    total: int
    members: list[str]
    fetched_at: datetime

_TRADE_GOODS = TypeAdapter(list[TradeGood])
_SHIPYARD_SHIPS = TypeAdapter(list[ShipyardShip])
_LISTINGS = (("exports", "EXPORT"), ("imports", "IMPORT"), ("exchange", "EXCHANGE"))


@dataclass(frozen=True)
class Cached(Generic[T]):
    value: T
    fetched_at: datetime


@dataclass(frozen=True)
class MarketView:
    """A market as best known: the latest read, with the last known trade goods if that read had none."""
    market: Market
    fetched_at: datetime  # the latest read (listings)
    prices_at: datetime | None  # the read the trade goods come from; None if prices were never seen


@dataclass(frozen=True)
class ShipyardView:
    """A shipyard as best known: the latest read, with the last known `ships` (prices, specs) if that read had none."""
    shipyard: Shipyard
    fetched_at: datetime  # the latest read (ship types)
    prices_at: datetime | None  # the read `ships` come from; None if prices were never seen


@dataclass(frozen=True)
class ShipPrice:
    shipyard: str
    system: str
    ship_type: str
    purchase_price: int
    supply: str | None
    activity: str | None
    prices_at: datetime


@dataclass(frozen=True)
class GoodPrice:
    market: str
    system: str
    good: str
    listing: str  # EXPORT / IMPORT / EXCHANGE
    purchase_price: int  # what we pay per unit when buying there
    sell_price: int  # what we get per unit when selling there
    trade_volume: int | None
    supply: str | None
    activity: str | None
    prices_at: datetime  # the older of purchase_at and sell_at
    purchase_at: datetime | None = None  # when purchase_price was seen (a full read or one of our purchases)
    sell_at: datetime | None = None  # when sell_price was seen (a full read or one of our sales)


SIZE_RANK = {"SMALL": 1, "MODERATE": 2, "LARGE": 3}  # more extractions before a larger survey is exhausted


def system_of(waypoint: str) -> str:
    """The system of a waypoint symbol: "X1-DG43-B7" -> "X1-DG43"."""
    return "-".join(waypoint.split("-")[:2])


@dataclass(frozen=True)
class SurveyView:
    """A cached survey. `survey.to_api()` is the exact object to send back when extracting with it."""
    survey: Survey
    waypoint: str
    system: str
    size: str
    expiration: datetime
    deposits: list[str]  # deposit symbols, repeats included
    created_at: datetime

    @property
    def signature(self) -> str:
        return self.survey.signature

    def count(self, good: str) -> int:
        return self.deposits.count(good)

    def share(self, good: str) -> float:
        """Fraction of the deposits that are `good`: its chance per extraction with this survey."""
        return self.deposits.count(good) / len(self.deposits) if self.deposits else 0.0


@dataclass(frozen=True)
class WaypointYield:
    """How much of one good the valid cached surveys of a waypoint promise (`CacheReader.waypoint_yield`)."""
    waypoint: str
    system: str
    good: str
    surveys: int  # valid surveys with at least one deposit of the good
    deposits: int  # deposits of the good over those surveys
    best_share: float  # the highest fraction of the good in one survey
    best_signature: str  # that survey (ties: larger, then later expiration)
    score: float  # sum over those surveys of share x size rank (SMALL 1, MODERATE 2, LARGE 3): expected yield


def survey_rank(view: SurveyView, good: str | None) -> tuple:
    """Sort key, best first: share of `good` (if given), then size, then the latest expiration, then signature."""
    share = view.share(good) if good is not None else 0.0
    return (-share, -SIZE_RANK.get(view.size, 0), -view.expiration.timestamp(), view.signature)


class CacheReader:
    """Read-only queries over the cache tables. Cheap to construct; every call opens its own session."""

    def __init__(self, engine: Engine):
        self.engine = engine  # must come from runtime/db.py (it maps the cache schema)

    # --- ships and agent ------------------------------------------------------------------------------------

    def ship(self, symbol: str) -> Cached[Ship] | None:
        with Session(self.engine) as session:
            row = session.get(ShipRow, symbol)
            return None if row is None else Cached(Ship.model_validate_json(row.data), row.fetched_at)

    def ships(self, system: str | None = None, waypoint: str | None = None) -> list[Cached[Ship]]:
        """Cached ships, optionally only those last seen in `system` / at (or flying to) `waypoint`."""
        query = select(ShipRow).order_by(ShipRow.symbol)
        if system is not None:
            query = query.where(ShipRow.system == system)
        if waypoint is not None:
            query = query.where(ShipRow.waypoint == waypoint)
        with Session(self.engine) as session:
            return [Cached(Ship.model_validate_json(r.data), r.fetched_at) for r in session.scalars(query)]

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

    # --- fleet ----------------------------------------------------------------------------------------------

    def fleet(self) -> Cached[list[Ship]] | None:
        """All our ships from the complete ships snapshot (`FetchShipsState`), or None if there is none."""
        return self._from_snapshot(SHIPS_LIST_KEY, ShipRow, Ship)

    # --- list snapshots -------------------------------------------------------------------------------------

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

    # --- waypoints ------------------------------------------------------------------------------------------

    def waypoints(self, system: str, traits: str | None = None) -> Cached[list[Waypoint]] | None:
        """
        The waypoints of `system` (with trait `traits`) as of the newest complete list snapshot that answers that
        query: the query's own, or the unfiltered one filtered here (if every cached waypoint lists its traits).
        None if neither exists.
        """
        hits = [self._from_snapshot(waypoints_list_key(system, traits), WaypointRow, Waypoint)]
        if traits is not None:
            everything = self._from_snapshot(waypoints_list_key(system), WaypointRow, Waypoint)
            if everything is not None and all(w.traits is not None for w in everything.value):
                hits.append(Cached([w for w in everything.value if any(t.symbol == traits for t in w.traits)],
                                   everything.fetched_at))
        hits = [hit for hit in hits if hit is not None]
        return max(hits, key=lambda hit: hit.fetched_at) if hits else None

    def waypoints_with_trait(self, system: str, trait: str) -> list[Waypoint]:
        """Every cached waypoint of `system` with `trait`, whether or not a complete list was read."""
        query = (select(WaypointRow.data)
                 .join(WaypointTraitRow, WaypointTraitRow.waypoint == WaypointRow.symbol)
                 .where(WaypointRow.system == system, WaypointTraitRow.trait == trait)
                 .order_by(WaypointRow.symbol))
        with Session(self.engine) as session:
            return [Waypoint.model_validate_json(data) for data in session.scalars(query)]

    # --- markets --------------------------------------------------------------------------------------------

    def market(self, waypoint: str) -> MarketView | None:
        with Session(self.engine) as session:
            row = session.get(MarketRow, waypoint)
            if row is None:
                return None
            market = Market.model_validate_json(row.data)
            if market.tradeGoods is None and row.trade_goods is not None:
                market.tradeGoods = _TRADE_GOODS.validate_json(row.trade_goods)
            return MarketView(market, row.fetched_at, row.prices_at)

    def markets(self, system: str) -> list[str]:
        """Symbols of the cached markets of a system."""
        with Session(self.engine) as session:
            return list(session.scalars(select(MarketRow.symbol).where(MarketRow.system == system)
                                        .order_by(MarketRow.symbol)))

    def markets_trading(self, good: str, system: str | None = None, listing: str | None = None) -> list[str]:
        """Markets listing `good` (optionally only as EXPORT / IMPORT / EXCHANGE); needs no prices."""
        query = select(MarketGoodRow.market).where(MarketGoodRow.good == good).order_by(MarketGoodRow.market)
        if system is not None:
            query = query.where(MarketGoodRow.system == system)
        if listing is not None:
            query = query.where(MarketGoodRow.listing == listing)
        with Session(self.engine) as session:
            return list(session.scalars(query))

    def prices(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Every known price of `good` (optionally in `system`, seen at or after `since`), by market."""
        query = (select(MarketGoodRow).where(MarketGoodRow.good == good, MarketGoodRow.prices_at.is_not(None))
                 .order_by(MarketGoodRow.market))
        if system is not None:
            query = query.where(MarketGoodRow.system == system)
        if since is not None:
            query = query.where(MarketGoodRow.prices_at >= since)
        with Session(self.engine) as session:
            return [_good_price(r) for r in session.scalars(query)]

    def system_prices(self, system: str, since: datetime | None = None) -> list[GoodPrice]:
        """Every known price of every good in `system` (seen at or after `since`), by market then good."""
        query = (select(MarketGoodRow).where(MarketGoodRow.system == system, MarketGoodRow.prices_at.is_not(None))
                 .order_by(MarketGoodRow.market, MarketGoodRow.good))
        if since is not None:
            query = query.where(MarketGoodRow.prices_at >= since)
        with Session(self.engine) as session:
            return [_good_price(r) for r in session.scalars(query)]

    def cheapest(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Where to buy `good`: known prices, cheapest purchase price first."""
        return sorted(self.prices(good, system, since), key=lambda p: (p.purchase_price, p.market))

    def best_sale(self, good: str, system: str | None = None, since: datetime | None = None) -> list[GoodPrice]:
        """Where to sell `good`: known prices, highest sell price first."""
        return sorted(self.prices(good, system, since), key=lambda p: (-p.sell_price, p.market))

    # --- surveys --------------------------------------------------------------------------------------------

    def surveys(self, waypoint: str | None = None, system: str | None = None, good: str | None = None,
                valid_at: datetime | None = None) -> list[SurveyView]:
        """
        Cached surveys still valid at `valid_at` (expiring after it; None: the real current time; pass the actor's
        clock time, plus a margin if the survey must last a while), optionally only of `waypoint` / `system` / with
        at least one deposit of `good`. With `good`: best first (`survey_rank`: share of the good, size, expiration);
        without: by waypoint, then size and expiration.
        """
        valid_at = datetime.now(UTC) if valid_at is None else valid_at
        query = select(SurveyRow).where(SurveyRow.expiration > valid_at)
        if waypoint is not None:
            query = query.where(SurveyRow.waypoint == waypoint)
        if system is not None:
            query = query.where(SurveyRow.system == system)
        if good is not None:
            query = query.where(SurveyRow.signature.in_(
                select(SurveyDepositRow.signature).where(SurveyDepositRow.good == good)))
        with Session(self.engine) as session:
            views = [_survey_view(row) for row in session.scalars(query)]
        if good is not None:
            return sorted(views, key=lambda v: survey_rank(v, good))
        return sorted(views, key=lambda v: (v.waypoint, survey_rank(v, None)))

    def survey(self, signature: str) -> SurveyView | None:
        """One cached survey, expired or not."""
        with Session(self.engine) as session:
            row = session.get(SurveyRow, signature)
            return None if row is None else _survey_view(row)

    def best_survey(self, waypoint: str, good: str, now: datetime | None = None) -> SurveyView | None:
        """The valid survey of `waypoint` with the highest share of `good` (then the larger, then the longer valid)."""
        found = self.surveys(waypoint=waypoint, good=good, valid_at=now)
        return found[0] if found else None

    def waypoint_yield(self, system: str, good: str, now: datetime | None = None) -> list[WaypointYield]:
        """
        Per waypoint of `system`, what its valid cached surveys promise of `good`, best first (by `score`, then
        `best_share`): which waypoints hold a lot of the good. Waypoints without such a survey are not listed (not
        surveyed, or surveyed without finding it).
        """
        out = []
        by_waypoint: dict[str, list[SurveyView]] = {}
        for view in self.surveys(system=system, good=good, valid_at=now):
            by_waypoint.setdefault(view.waypoint, []).append(view)
        for waypoint, views in by_waypoint.items():
            best = views[0]  # surveys() ranks them
            out.append(WaypointYield(
                waypoint=waypoint, system=system, good=good, surveys=len(views),
                deposits=sum(v.count(good) for v in views), best_share=best.share(good),
                best_signature=best.signature,
                score=sum(v.share(good) * SIZE_RANK.get(v.size, 1) for v in views)))
        return sorted(out, key=lambda y: (-y.score, -y.best_share, y.waypoint))

    def survey_count(self, waypoint: str | None = None, system: str | None = None,
                     goods: list[str] | None = None, valid_at: datetime | None = None) -> int:
        """Valid surveys (see `surveys`) of `waypoint` / `system` with a deposit of any of `goods` (all if empty)."""
        if not goods:
            return len(self.surveys(waypoint, system, valid_at=valid_at))
        signatures = {v.signature for good in goods for v in self.surveys(waypoint, system, good, valid_at)}
        return len(signatures)


    # --- shipyards ------------------------------------------------------------------------------------------

    def shipyard(self, waypoint: str) -> ShipyardView | None:
        with Session(self.engine) as session:
            row = session.get(ShipyardRow, waypoint)
            if row is None:
                return None
            shipyard = Shipyard.model_validate_json(row.data)
            if shipyard.ships is None and row.ships is not None:
                shipyard.ships = _SHIPYARD_SHIPS.validate_json(row.ships)
            return ShipyardView(shipyard, row.fetched_at, row.prices_at)

    def shipyards(self, system: str) -> list[str]:
        """Symbols of the cached shipyards of a system."""
        with Session(self.engine) as session:
            return list(session.scalars(select(ShipyardRow.symbol).where(ShipyardRow.system == system)
                                        .order_by(ShipyardRow.symbol)))

    def shipyards_selling(self, ship_type: str, system: str | None = None) -> list[str]:
        """Cached shipyards whose `shipTypes` include `ship_type` (static: needs no prices)."""
        query = (select(ShipyardShipRow.shipyard).where(ShipyardShipRow.ship_type == ship_type)
                 .order_by(ShipyardShipRow.shipyard))
        if system is not None:
            query = query.where(ShipyardShipRow.system == system)
        with Session(self.engine) as session:
            return list(session.scalars(query))

    def ship_prices(self, ship_type: str, system: str | None = None, since: datetime | None = None) -> list[ShipPrice]:
        """Known prices of `ship_type` (optionally in `system`, seen at or after `since`): cheapest first."""
        query = select(ShipyardShipRow).where(ShipyardShipRow.ship_type == ship_type,
                                              ShipyardShipRow.prices_at.is_not(None))
        if system is not None:
            query = query.where(ShipyardShipRow.system == system)
        if since is not None:
            query = query.where(ShipyardShipRow.prices_at >= since)
        with Session(self.engine) as session:
            rows = [ShipPrice(r.shipyard, r.system, r.ship_type, r.purchase_price, r.supply, r.activity, r.prices_at)
                    for r in session.scalars(query)]
        return sorted(rows, key=lambda p: (p.purchase_price, p.shipyard))

    def ship_specs(self, system: str | None = None) -> dict[str, ShipyardShip]:
        """What a ship of each type comes with (frame, reactor, engine, modules, mounts), from the last priced read
        of any cached shipyard (optionally in `system`); the newest read wins. Types never seen priced are missing."""
        query = select(ShipyardRow).where(ShipyardRow.ships.is_not(None)).order_by(ShipyardRow.prices_at)
        if system is not None:
            query = query.where(ShipyardRow.system == system)
        specs: dict[str, ShipyardShip] = {}
        with Session(self.engine) as session:
            for row in session.scalars(query):
                specs.update({ship.type: ship for ship in _SHIPYARD_SHIPS.validate_json(row.ships)})
        return specs


class SqlFetchCache:
    """
    The `FetchCache` the fetch actors use (runtime/fetch_cache.py), on the `cache` schema of a runtime/db.py engine:
    `SqlFetchCache(store.engine)`. Requests of kinds it does not know are never answered and never stored.
    """

    def __init__(self, engine: Engine, agent_symbol: str | None = None):
        """`agent_symbol` pins which agent a `FetchAgentState` gets when the database holds several."""
        self.engine = engine
        self.agent_symbol = agent_symbol
        self.reader = CacheReader(engine)

    def lookup(self, request: Any) -> tuple[Any, datetime] | None:
        match request.kind:
            case "fetch_ship":
                hit = self.reader.ship(request.ship)
            case "fetch_ships":
                hit = self.reader.fleet()
            case "fetch_waypoints":
                hit = self.reader.waypoints(request.system, request.traits)
            case "fetch_market":
                return self._lookup_market(request.waypoint)
            case "fetch_shipyard":
                return self._lookup_shipyard(request.waypoint)
            case "fetch_agent":
                hit = self.reader.agent(self.agent_symbol)
            case "fetch_contract":
                hit = self.reader.contract(request.contract_id)
            case _:
                return None
        return None if hit is None else (hit.value, hit.fetched_at)

    def store(self, request: Any) -> None:
        if request.result is None or request.fetched_at is None:
            return
        with Session(self.engine) as session, session.begin():
            match request.kind:
                case "fetch_ship":
                    _store_ship(session, request.result, request.fetched_at)
                case "fetch_ships":
                    for ship in request.result:
                        _store_ship(session, ship, request.fetched_at)
                    if request.complete:
                        _store_snapshot(session, SHIPS_LIST_KEY, SHIPS_LIST_KEY, request)
                case "fetch_waypoints":
                    _store_waypoints(session, request)
                case "fetch_market":
                    _store_market(session, request.system, request.result, request.fetched_at)
                case "fetch_shipyard":
                    _store_shipyard(session, request.system, request.result, request.fetched_at)
                case "fetch_agent":
                    _store_agent(session, request.result, request.fetched_at)
                case "fetch_contract":
                    _store_contract(session, request.result, request.fetched_at)
                case "fetch_contracts":
                    for contract in request.result:
                        _store_contract(session, contract, request.fetched_at)

    # --- write-back (see the module docstring) ----------------------------------------------------------------

    def note_ship(self, ship: Ship, at: datetime) -> None:
        """A full ship read made outside a fetch actor (e.g. a reconcile GET)."""
        with Session(self.engine) as session, session.begin():
            _store_ship(session, ship, at)

    def note_ship_parts(self, symbol: str, at: datetime, *, nav: ShipNav | None = None, fuel: Fuel | None = None,
                        cargo: ShipCargo | None = None, cooldown: ShipCooldown | None = None) -> bool:
        """
        Replace the given parts of a cached ship, as an action response at `at` showed them. Each part is replaced
        only if `at` is not older than its own timestamp. False (nothing stored) if the ship was never read in full.
        """
        parts = {"nav": nav, "fuel": fuel, "cargo": cargo, "cooldown": cooldown}
        with Session(self.engine) as session, session.begin():
            return _upsert_ship(session, symbol, at, None, {k: v for k, v in parts.items() if v is not None})

    def note_agent(self, agent: Agent, at: datetime) -> None:
        with Session(self.engine) as session, session.begin():
            _store_agent(session, agent, at)

    def note_contract(self, contract: Contract, at: datetime) -> None:
        with Session(self.engine) as session, session.begin():
            _store_contract(session, contract, at)

    def note_market(self, system: str, market: Market, at: datetime) -> None:
        """A full market read made outside a fetch actor."""
        with Session(self.engine) as session, session.begin():
            _store_market(session, system, market, at)

    def note_transaction(self, transaction: Transaction, at: datetime) -> bool:
        """
        Record the price of one of our purchases or sales (refuels included) as that good's purchase or sell price
        at the transaction's market. Skipped (False) for a free transaction (refuel from cargo), another type, a good
        the cache has never seen listed there, or when that side's known price is newer than `at`.
        """
        side = {"PURCHASE": "purchase", "SELL": "sell"}.get(transaction.type)
        if side is None or transaction.pricePerUnit <= 0:
            return False
        with Session(self.engine) as session, session.begin():
            row = session.get(MarketGoodRow, (transaction.waypointSymbol, transaction.tradeSymbol))
            if row is None:
                return False
            seen = getattr(row, f"{side}_at")
            if seen is not None and seen > at:
                return False
            setattr(row, f"{side}_price", transaction.pricePerUnit)
            setattr(row, f"{side}_at", at)
            row.prices_at = _older(row.purchase_at, row.sell_at)
            return True

    def invalidate_list(self, key: str) -> None:
        """
        Drop the list snapshot `key` and every filtered snapshot of the same base query (`waypoints_list_key(s)`
        drops the system's filtered ones too), so the next list fetch asks the API. Call it after an action that
        changes a list's membership, e.g. `invalidate_list(SHIPS_LIST_KEY)` after buying a ship. Item rows stay.
        """
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ListSnapshotRow).where(or_(ListSnapshotRow.key == key,
                                                              ListSnapshotRow.base == key)))

    def store_surveys(self, surveys: list[Survey], at: datetime) -> None:
        """
        Remember surveys (as returned by a survey request answered at `at`). An upsert by signature: storing the same
        surveys again (a retried step) leaves the same rows. The raw survey objects are kept for extraction.
        """
        with Session(self.engine) as session, session.begin():
            for survey in surveys:
                _store_survey(session, survey, at)

    def drop_survey(self, signature: str) -> bool:
        """
        Forget a survey, e.g. after an extraction with it failed as exhausted or expired (`client.errors`
        `SURVEY_UNUSABLE_CODES`: 4220, 4221, 4224). True if it was cached.
        """
        with Session(self.engine) as session, session.begin():
            session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.signature == signature))
            return session.execute(delete(SurveyRow).where(SurveyRow.signature == signature)).rowcount > 0

    def prune_surveys(self, now: datetime) -> int:
        """Delete the surveys that expired at or before `now` (queries ignore them anyway). Returns how many."""
        with Session(self.engine) as session, session.begin():
            session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.expiration <= now))
            return session.execute(delete(SurveyRow).where(SurveyRow.expiration <= now)).rowcount

    def _lookup_market(self, waypoint: str) -> tuple[Market, datetime] | None:
        """The latest read as it was (price-less if it was): a cached answer never mixes reads of different ages."""
        with Session(self.engine) as session:
            row = session.get(MarketRow, waypoint)
            return None if row is None else (Market.model_validate_json(row.data), row.fetched_at)

    def _lookup_shipyard(self, waypoint: str) -> tuple[Shipyard, datetime] | None:
        """The latest read as it was (without `ships` if it had none), like markets."""
        with Session(self.engine) as session:
            row = session.get(ShipyardRow, waypoint)
            return None if row is None else (Shipyard.model_validate_json(row.data), row.fetched_at)


# --- upserts (idempotent: storing the same read twice leaves the same rows) --------------------------------------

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
    if row is None:
        if full is None:
            return False
        row = ShipRow(symbol=symbol, read_at=at, **{f"{p}_at": at for p in SHIP_PARTS})
        session.add(row)
        ship = full
    else:
        ship = Ship.model_validate_json(row.data)
        if full is not None:
            if at >= row.read_at:  # the static parts; parts known newer than this read are kept
                ship = full.model_copy(update={p: getattr(ship, p) for p in SHIP_PARTS if getattr(row, f"{p}_at") > at})
                row.read_at = at
            parts = {p: getattr(full, p) for p in SHIP_PARTS}
        for part, value in parts.items():
            if at >= getattr(row, f"{part}_at"):
                ship = ship.model_copy(update={part: value})
                setattr(row, f"{part}_at", at)
    row.system, row.waypoint, row.status = ship.nav.systemSymbol, ship.nav.waypointSymbol, ship.nav.status
    row.data = ship.model_dump_json()
    row.fetched_at = min(getattr(row, f"{p}_at") for p in SHIP_PARTS)
    return True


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


def _store_waypoints(session: Session, request: Any) -> None:
    """
    Upsert the waypoints read. A complete unfiltered list also drops the system's waypoints no longer in it; a
    complete list (filtered or not) records its snapshot; a partial one records none.
    """
    system, waypoints, at = request.system, request.result, request.fetched_at
    symbols = [w.symbol for w in waypoints]
    if request.complete and request.traits is None:
        gone = select(WaypointRow.symbol).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols))
        session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(gone)))
        session.execute(delete(WaypointRow).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols)))
    session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(symbols)))
    for w in waypoints:
        session.merge(WaypointRow(symbol=w.symbol, system=system, type=w.type, x=w.x, y=w.y,
                                  data=w.model_dump_json(), fetched_at=at))
        for trait in {t.symbol for t in w.traits or []}:
            session.add(WaypointTraitRow(waypoint=w.symbol, trait=trait, system=system))
    if request.complete:
        _store_snapshot(session, waypoints_list_key(system, request.traits), waypoints_list_key(system), request)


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


def _store_survey(session: Session, survey: Survey, at: datetime) -> None:
    system = system_of(survey.symbol)
    goods = survey.goods()
    session.merge(SurveyRow(signature=survey.signature, waypoint=survey.symbol, system=system, size=survey.size,
                            expiration=survey.expiration, deposits=json.dumps(goods),
                            data=json.dumps(survey.to_api()), created_at=at))
    session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.signature == survey.signature))
    for good, count in Counter(goods).items():
        session.add(SurveyDepositRow(signature=survey.signature, good=good, waypoint=survey.symbol, system=system,
                                     count=count, total=len(goods), expiration=survey.expiration))


def _survey_view(row: SurveyRow) -> SurveyView:
    return SurveyView(survey=Survey.model_validate_json(row.data), waypoint=row.waypoint, system=row.system,
                      size=row.size, expiration=row.expiration, deposits=json.loads(row.deposits),
                      created_at=row.created_at)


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
