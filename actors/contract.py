"""
FulfillContract: complete a PROCUREMENT contract with one ship by buying the goods and delivering them.

Every read goes through a fetch sub-actor (actors/fetch.py), so with a cache on the context (`SqlFetchCache`) the
static reads are shared with TravelTo and with later contracts:
- fresh (`max_age=None`): the ship, the contract(s), the agent's credits, and the market at the seller before buying
  (its prices are only shown while the ship is there);
- STATIC_MAX_AGE: the system's waypoints and the market listings read to find sellers.

1. Ship and contract: read the ship (position, cargo); then the given contract, or, without one, the agent's
   contracts: the first usable one (unfulfilled PROCUREMENT, before its deadlines; accepted ones first). With none,
   dock if needed and negotiate one at the ship's waypoint (unless `negotiate=False`).
2. Before accepting, check that every delivery term's good is sold in the system: read the waypoints and every
   marketplace (one fetch per step). A market sells a good it lists as an export or exchange. Then pick a seller per
   good (see `_choose_seller`) and accept. An infeasible contract fails without being accepted.
3. For each unfinished term, in order, in rounds: travel to the seller (`Call(TravelState(...))`, docked), read its
   market and the agent's credits, then buy in transactions of at most `tradeVolume` units until the term's
   remaining units are held or the hold is full. Travel to the delivery waypoint, deliver, repeat until the term is
   done. Finally fulfill.

Every decision is made by `_next` from the state's view of the ship's cargo and the contract's progress, never from a
counter of what we think we did. That is what makes the non-idempotent calls (negotiate, accept, purchase, deliver,
fulfill) crash safe: reconcile (after a restart or a failed step in one of those phases) goes back to SHIP, which
re-reads the ship and the contract, and `_next` continues from the truth. A purchase that the server applied but we
never saw shows up as cargo, so it is not bought again; a delivery shows up as `unitsFulfilled` and less cargo.

Fails permanently (ContractError) when the contract cannot be done by buying: a good not sold in the system or not
for sale at the chosen market, a price above `max_unit_price`, too few credits for the remaining units at the current
price, a hold full of other goods, no usable contract (with `negotiate=False`), or an unsupported contract type.
Such a failure is also remembered for a while (`recently_infeasible`), so the `contract` job declines instead of
starting the same doomed contract again.
"""
import functools
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import (
    FetchAgentState,
    FetchContractsState,
    FetchContractState,
    FetchMarketState,
    FetchShipState,
    FetchWaypointsState,
)
from actors.jobs import JOBS, ShipInfo
from actors.routing import distance
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.clock import Clock
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_contract, note_response

PRICE_MAX_AGE = timedelta(hours=1)  # cached prices younger than this count as known when choosing a seller
INFEASIBLE_COOLDOWN = timedelta(hours=1)  # how long the contract job declines after an infeasible contract


class ContractError(Exception):
    """The contract cannot be completed by buying. Permanent: retrying cannot help."""


class ContractPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    SAW_CONTRACTS = "SAW_CONTRACTS"
    NEGOTIATE_DOCK = "NEGOTIATE_DOCK"
    NEGOTIATE = "NEGOTIATE"
    WAYPOINTS = "WAYPOINTS"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    MARKETS = "MARKETS"
    SAW_MARKETS = "SAW_MARKETS"
    ACCEPT = "ACCEPT"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    BUY = "BUY"
    DELIVER = "DELIVER"
    FULFILL = "FULFILL"


# Phases whose request changes the game. A crash or failure there may have been applied by the server unseen, so
# reconcile re-reads the ship and the contract first.
MUTATING = frozenset({ContractPhase.NEGOTIATE_DOCK, ContractPhase.NEGOTIATE, ContractPhase.ACCEPT, ContractPhase.BUY,
                      ContractPhase.DELIVER, ContractPhase.FULFILL})


class ContractState(BaseState):
    kind: Literal["contract"] = "contract"
    phase: ContractPhase = ContractPhase.SHIP

    ship: str
    contract_id: str | None = None  # None: use the first usable contract, or negotiate one
    negotiate: bool = True  # with no usable contract, negotiate one (else fail)
    max_unit_price: int | None = None  # refuse to buy above this purchase price
    price_max_age: timedelta = PRICE_MAX_AGE  # cached prices this young decide the seller

    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}

    # The contract, as last seen.
    accepted: bool = False
    fulfilled: bool = False
    deliveries: list[ContractOrder] = []
    deadline: datetime | None = None
    on_accepted: int = 0
    on_fulfilled: int = 0

    # The system's markets: what each sells (good -> EXPORT / EXCHANGE), known prices, chosen sellers.
    coords: dict[str, tuple[int, int]] | None = None
    marketplaces: list[str] = []
    market_cursor: int = 0
    markets_read: bool = False
    sells: dict[str, dict[str, str]] = {}
    prices_seen: dict[str, dict[str, int]] = {}  # market -> good -> purchase price, recent enough to trust
    sellers: dict[str, str] = {}  # good -> market we buy it at; fixed once chosen

    # This visit to a market: valid while docked where they were read, cleared on every move and re-read.
    price: int | None = None
    trade_volume: int | None = None
    credits: int | None = None

    # Bookkeeping for observability. Lost for a request that was applied but whose response a crash lost.
    negotiated: bool = False
    bought: int = 0
    spent: int = 0
    delivered: int = 0
    earned: int = 0

    def claims(self) -> set[str]:
        claims = {ship_lease(self.ship)}
        if self.contract_id is not None:
            claims.add(contract_lease(self.contract_id))
        return claims


# --- infeasible contracts (process memory, for the job factory) -------------------------------------------------

@dataclass
class _Infeasible:
    until: datetime
    clock: Clock
    reason: str


_INFEASIBLE: dict[str | None, _Infeasible] = {}  # contract id (None: no usable contract) -> why and until when


def recently_infeasible(contract_id: str | None = None) -> str | None:
    """Why `contract_id` (None: any contract) recently failed as infeasible, or None. Not persisted: after a restart
    only the dispatcher's own backoff for failed jobs applies."""
    for key, entry in list(_INFEASIBLE.items()):
        if entry.clock.now() >= entry.until:
            del _INFEASIBLE[key]
        elif contract_id is None or key == contract_id:
            return entry.reason
    return None


def _remembers_infeasible(step):
    """Step decorator: remember a ContractError for the job factory, then let it fail the step as usual."""
    @functools.wraps(step)
    async def wrapper(s: ContractState, ctx: StepContext) -> Outcome:
        try:
            return await step(s, ctx)
        except ContractError as error:
            _INFEASIBLE[s.contract_id] = _Infeasible(ctx.clock.now() + INFEASIBLE_COOLDOWN, ctx.clock, str(error))
            raise
    return wrapper


# --- pure helpers -------------------------------------------------------------------------------------------------


def _see_ship(s: ContractState, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    _see_cargo(s, ship.cargo)
    s.price = s.trade_volume = s.credits = None


def _see_cargo(s: ContractState, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def _see_contract(s: ContractState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise ContractError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT is supported")
    s.contract_id = contract.id
    s.accepted, s.fulfilled = contract.accepted, contract.fulfilled
    s.deliveries = contract.terms.deliver or []
    s.deadline = contract.terms.deadline
    s.on_accepted, s.on_fulfilled = contract.terms.payment.onAccepted, contract.terms.payment.onFulfilled


def _usable(contract: Contract, now: datetime) -> bool:
    if contract.type != "PROCUREMENT" or contract.fulfilled or contract.terms.deadline <= now:
        return False
    return contract.accepted or contract.deadlineToAccept is None or contract.deadlineToAccept > now


def _pick_contract(contracts: list[Contract], now: datetime) -> Contract | None:
    """The first usable contract, accepted ones first."""
    usable = [c for c in contracts if _usable(c, now)]
    usable.sort(key=lambda c: not c.accepted)  # stable
    return usable[0] if usable else None


def _free(s: ContractState) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def _open_term(s: ContractState) -> ContractOrder | None:
    return next((t for t in s.deliveries if t.unitsFulfilled < t.unitsRequired), None)


def _docked_at(s: ContractState, waypoint: str) -> bool:
    return s.location == waypoint and s.nav_status == "DOCKED"


def _choose_seller(s: ContractState, good: str, dest: str) -> str:
    """
    Where to buy `good` for delivery at `dest`. Prices are only visible at markets where the agent has (or recently
    had) a ship, so: if any candidate's price is known (`prices_seen`: from the discovery reads and the cache, at most
    `price_max_age` old), the cheapest of those (then the shortest trip); otherwise the shortest trip
    ship -> market -> destination, exports before exchanges (exports are usually cheaper), then by symbol.
    The choice is kept on the state, so a resumed run buys where the first one did.
    """
    if good in s.sellers:
        return s.sellers[good]
    candidates = sorted(m for m in s.marketplaces if good in s.sells.get(m, {}))
    if not candidates:
        raise ContractError(f"{good} is not sold in {s.system} (no market exports or exchanges it)")

    def trip(m: str) -> float:
        here = s.coords.get(s.location, s.coords[m])
        return distance(here, s.coords[m]) + distance(s.coords[m], s.coords.get(dest, s.coords[m]))

    priced = [m for m in candidates if good in s.prices_seen.get(m, {})]
    if priced:
        seller = min(priced, key=lambda m: (s.prices_seen[m][good], trip(m), m))
    else:
        seller = min(candidates, key=lambda m: (trip(m), s.sells[m][good] != "EXPORT", m))
    s.sellers[good] = seller
    return seller


def _learn_cached_prices(s: ContractState, ctx: StepContext) -> None:
    """Add recent prices of the contract's goods from the cache (filled by scouting ships), if there is one."""
    reader = getattr(ctx.cache, "reader", None)  # SqlFetchCache has a CacheReader; other caches have no prices
    if reader is None or not hasattr(reader, "cheapest"):
        return
    since = ctx.clock.now() - s.price_max_age
    for good in {t.tradeSymbol for t in s.deliveries}:
        for price in reader.cheapest(good, system=s.system, since=since):
            if price.listing != "IMPORT" and good in s.sells.get(price.market, {}):
                s.prices_seen.setdefault(price.market, {}).setdefault(good, price.purchase_price)


def _travel(s: ContractState, dest: str) -> Outcome:
    s.price = s.trade_volume = s.credits = None
    return Call(TravelState(ship=s.ship, dest=dest, dock=True), then=ContractPhase.ARRIVED)


def _next(s: ContractState) -> Outcome:
    """What to do next, from the ship's cargo and the contract's progress as last seen."""
    if s.fulfilled:
        return None
    if not s.accepted:
        if not s.markets_read:
            return ContractPhase.WAYPOINTS  # then every market, one per step
        for term in s.deliveries:  # every good must be buyable before we commit to the contract
            if term.unitsFulfilled < term.unitsRequired:
                _choose_seller(s, term.tradeSymbol, term.destinationSymbol)
        return ContractPhase.ACCEPT
    term = _open_term(s)
    if term is None:
        return ContractPhase.FULFILL
    good, dest = term.tradeSymbol, term.destinationSymbol
    need = term.unitsRequired - term.unitsFulfilled
    held, free = s.cargo.get(good, 0), _free(s)
    if held >= need or (held > 0 and free == 0):
        return ContractPhase.DELIVER if _docked_at(s, dest) else _travel(s, dest)
    if free <= 0:
        raise ContractError(f"{s.ship}'s hold is full of other goods ({s.cargo}); no room for {good}")
    if not s.markets_read:
        return ContractPhase.WAYPOINTS  # then every market, one per step
    seller = _choose_seller(s, good, dest)
    if not _docked_at(s, seller):
        return _travel(s, seller)
    if s.price is None:
        return ContractPhase.MARKET
    if s.credits is None:
        return ContractPhase.CREDITS
    return ContractPhase.BUY


def _term_numbers(s: ContractState) -> tuple[str, int, int]:
    """The open term's good, units still to deliver, and units of it still to buy."""
    term = _open_term(s)
    need = term.unitsRequired - term.unitsFulfilled
    return term.tradeSymbol, need, max(0, need - s.cargo.get(term.tradeSymbol, 0))


# --- steps --------------------------------------------------------------------------------------------------------


async def fetch_ship(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=ContractPhase.SAW_SHIP)


async def saw_ship(s: ContractState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    if s.contract_id is not None:
        return Call(FetchContractState(contract_id=s.contract_id), then=ContractPhase.SAW_CONTRACT)
    return Call(FetchContractsState(), then=ContractPhase.SAW_CONTRACTS)


@_remembers_infeasible
async def saw_contract(s: ContractState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    return _next(s)


@_remembers_infeasible
async def saw_contracts(s: ContractState, ctx: StepContext) -> Outcome:
    contract = _pick_contract(finished_sub(s, FetchContractsState).result, ctx.clock.now())
    if contract is None:
        if not s.negotiate:
            raise ContractError("no usable contract, and negotiating is off")
        return ContractPhase.NEGOTIATE if s.nav_status == "DOCKED" else ContractPhase.NEGOTIATE_DOCK
    _see_contract(s, contract)
    return _next(s)


async def negotiate_dock(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status, s.location = result.nav.status, result.nav.waypointSymbol
    return ContractPhase.NEGOTIATE


@_remembers_infeasible
async def negotiate(s: ContractState, ctx: StepContext) -> Outcome:
    contract = await ctx.api.contracts.negotiate(s.ship)
    note_contract(ctx, contract)
    s.negotiated = True
    _see_contract(s, contract)
    return _next(s)


async def fetch_waypoints(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=ContractPhase.SAW_WAYPOINTS)


@_remembers_infeasible
async def saw_waypoints(s: ContractState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    s.marketplaces = sorted(w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    s.market_cursor = 0
    if s.marketplaces:
        return ContractPhase.MARKETS
    s.markets_read = True
    return _next(s)


async def fetch_markets(s: ContractState, ctx: StepContext) -> Outcome:
    order = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=ContractPhase.SAW_MARKETS)


@_remembers_infeasible
async def saw_markets(s: ContractState, ctx: StepContext) -> Outcome:
    fetched = finished_sub(s, FetchMarketState)
    market = fetched.result
    sells = {item.symbol: "EXCHANGE" for item in market.exchange}
    sells.update({item.symbol: "EXPORT" for item in market.exports})
    s.sells[fetched.waypoint] = sells
    if market.tradeGoods and ctx.clock.now() - fetched.fetched_at <= s.price_max_age:  # a ship of ours was there
        wanted = {t.tradeSymbol for t in s.deliveries}
        prices = {g.symbol: g.purchasePrice for g in market.tradeGoods if g.symbol in sells and g.symbol in wanted}
        if prices:
            s.prices_seen[fetched.waypoint] = prices
    s.market_cursor += 1
    if s.market_cursor < len(s.marketplaces):
        return ContractPhase.MARKETS
    s.markets_read = True
    _learn_cached_prices(s, ctx)
    return _next(s)


@_remembers_infeasible
async def accept(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.accept(s.contract_id)
    note_response(ctx, None, result)
    _see_contract(s, result.contract)
    s.earned += s.on_accepted
    return _next(s)


@_remembers_infeasible
async def arrived(s: ContractState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status = trip.dest, "DOCKED"
    return _next(s)


async def fetch_market(s: ContractState, ctx: StepContext) -> Outcome:
    # Fresh: the prices at the seller, now that the ship is there.
    return Call(FetchMarketState(system=s.system, waypoint=s.location), then=ContractPhase.SAW_MARKET)


@_remembers_infeasible
async def saw_market(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, _ = _term_numbers(s)
    market = finished_sub(s, FetchMarketState).result
    trade = next((g for g in market.tradeGoods or [] if g.symbol == good and g.type != "IMPORT"), None)
    if trade is None:
        raise ContractError(f"{good} is not for sale at {s.location}")
    if s.max_unit_price is not None and trade.purchasePrice > s.max_unit_price:
        raise ContractError(f"{good} costs {trade.purchasePrice} at {s.location}, above the limit {s.max_unit_price}")
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


async def fetch_credits(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchAgentState(), then=ContractPhase.SAW_CREDITS)


@_remembers_infeasible
async def saw_credits(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, to_buy = _term_numbers(s)
    s.credits = finished_sub(s, FetchAgentState).result.credits
    if s.credits < to_buy * s.price:
        raise ContractError(f"not enough credits: {to_buy} {good} at {s.price} cost about {to_buy * s.price}, "
                            f"the agent has {s.credits}")
    return _next(s)


@_remembers_infeasible
async def buy(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, to_buy = _term_numbers(s)
    units = min(s.trade_volume, to_buy, _free(s))
    result = await ctx.api.fleet.purchase(s.ship, good, units)
    note_response(ctx, s.ship, result)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    return _next(s)


@_remembers_infeasible
async def deliver(s: ContractState, ctx: StepContext) -> Outcome:
    good, need, _ = _term_numbers(s)
    units = min(need, s.cargo.get(good, 0))
    result = await ctx.api.contracts.deliver(s.contract_id, s.ship, good, units)
    note_response(ctx, s.ship, result)
    _see_contract(s, result.contract)
    _see_cargo(s, result.cargo)
    s.delivered += units
    return _next(s)


async def fulfill(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.fulfill(s.contract_id)
    note_response(ctx, None, result)
    s.accepted, s.fulfilled = result.contract.accepted, result.contract.fulfilled
    s.earned += s.on_fulfilled
    return None


class FulfillContract(Actor[ContractState]):
    State = ContractState
    steps = {
        ContractPhase.SHIP: fetch_ship,
        ContractPhase.SAW_SHIP: saw_ship,
        ContractPhase.SAW_CONTRACT: saw_contract,
        ContractPhase.SAW_CONTRACTS: saw_contracts,
        ContractPhase.NEGOTIATE_DOCK: negotiate_dock,
        ContractPhase.NEGOTIATE: negotiate,
        ContractPhase.WAYPOINTS: fetch_waypoints,
        ContractPhase.SAW_WAYPOINTS: saw_waypoints,
        ContractPhase.MARKETS: fetch_markets,
        ContractPhase.SAW_MARKETS: saw_markets,
        ContractPhase.ACCEPT: accept,
        ContractPhase.ARRIVED: arrived,
        ContractPhase.MARKET: fetch_market,
        ContractPhase.SAW_MARKET: saw_market,
        ContractPhase.CREDITS: fetch_credits,
        ContractPhase.SAW_CREDITS: saw_credits,
        ContractPhase.BUY: buy,
        ContractPhase.DELIVER: deliver,
        ContractPhase.FULFILL: fulfill,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ContractError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: ContractState, ctx: StepContext) -> None:
        """
        A finished sub-actor (a fetch or a trip) waiting to be consumed is the truth already, and the read-only
        phases change nothing (this actor holds the ship and the contract). After a mutating phase the server may
        have applied the request unseen: start over from SHIP, which re-reads the ship and the contract; `_next`
        then continues from there.
        """
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = ContractPhase.SHIP


# --- the `contract` job (actors/jobs.py) ----------------------------------------------------------------------------

def contract_job(ship: ShipInfo, params: dict[str, Any]) -> ContractState | None:
    """
    Work a procurement contract with this ship. Params (all optional): `contract_id`, `negotiate` (default true),
    `max_unit_price`. Declines ships without a hold, and, for INFEASIBLE_COOLDOWN after a contract failed as
    infeasible (not sold here, too expensive, too few credits, ...), every ship: the agent holds one contract at a
    time, so another ship would only fail on the same one. Other failures are left to the dispatcher's backoff.
    """
    if ship.cargo_capacity <= 0:
        return None
    contract_id = params.get("contract_id")
    if recently_infeasible(contract_id) is not None:
        return None
    return ContractState(ship=ship.symbol, contract_id=contract_id, negotiate=params.get("negotiate", True),
                         max_unit_price=params.get("max_unit_price"))


JOBS.register("contract", contract_job,
              "buy and deliver a PROCUREMENT contract's goods (params: contract_id, negotiate, max_unit_price)")
