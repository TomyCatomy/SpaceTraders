"""
FulfillContract: complete a PROCUREMENT contract with one ship by buying the goods and delivering them.

1. Ship and contract (one API call per step): read the ship (position, cargo); then the given contract, or, without
   one, the agent's contracts: the first usable one (unfulfilled PROCUREMENT, before its deadlines; accepted ones
   first). With none, dock if needed and negotiate one at the ship's waypoint.
2. Before accepting, check that every delivery term's good is sold in the system: read the waypoints (one paged
   call) and every marketplace (one per step). A market sells a good it lists as an export or exchange. Then pick
   a seller per good (see `_choose_seller`) and accept. An infeasible contract fails without being accepted.
3. For each unfinished term, in order, in rounds: travel to the seller (`Call(TravelState(...))`, docked), read its
   market (prices are only shown while a ship is there) and the agent's credits, then buy in transactions of at
   most `tradeVolume` units until the term's remaining units are held or the hold is full. Travel to the delivery
   waypoint, deliver, repeat until the term is done. Finally fulfill.

Every decision is made by `_next` from the state's view of the ship's cargo and the contract's progress, never from a
counter of what we think we did. That is what makes the non-idempotent calls (negotiate, accept, purchase, deliver,
fulfill) crash safe: reconcile (after a restart or a failed step in one of those phases) goes back to SHIP, which
re-reads the ship and the contract, and `_next` continues from the truth. A purchase that the server applied but we
never saw shows up as cargo, so it is not bought again; a delivery shows up as `unitsFulfilled` and less cargo.

Fails permanently (ContractError) when the contract cannot be done by buying: a good not sold in the system or not
for sale at the chosen market, a price above `max_unit_price`, too few credits for the remaining units at the current
price, a hold full of other goods, or an unsupported contract type.
"""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from actors.routing import distance
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, finished_sub


class ContractError(Exception):
    """The contract cannot be completed by buying. Permanent: retrying cannot help."""


class ContractPhase(StrEnum):
    SHIP = "SHIP"
    CONTRACT = "CONTRACT"
    CONTRACTS = "CONTRACTS"
    NEGOTIATE_DOCK = "NEGOTIATE_DOCK"
    NEGOTIATE = "NEGOTIATE"
    WAYPOINTS = "WAYPOINTS"
    MARKETS = "MARKETS"
    ACCEPT = "ACCEPT"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    CREDITS = "CREDITS"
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
    max_unit_price: int | None = None  # refuse to buy above this purchase price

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

    # The system's markets: what each sells (good -> EXPORT / EXCHANGE), prices where visible, chosen sellers.
    coords: dict[str, tuple[int, int]] | None = None
    marketplaces: list[str] = []
    market_cursor: int = 0
    markets_read: bool = False
    sells: dict[str, dict[str, str]] = {}
    prices_seen: dict[str, dict[str, int]] = {}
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
    Where to buy `good` for delivery at `dest`. Prices are only visible at markets where the agent has a ship, so:
    if every candidate's price is known, the cheapest (then the shortest trip); otherwise the shortest trip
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

    if all(good in s.prices_seen.get(m, {}) for m in candidates):
        seller = min(candidates, key=lambda m: (s.prices_seen[m][good], trip(m), m))
    else:
        seller = min(candidates, key=lambda m: (trip(m), s.sells[m][good] != "EXPORT", m))
    s.sellers[good] = seller
    return seller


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


async def read_ship(s: ContractState, ctx: StepContext) -> Outcome:
    _see_ship(s, await ctx.api.fleet.get_ship(s.ship))
    return ContractPhase.CONTRACT if s.contract_id is not None else ContractPhase.CONTRACTS


async def read_contract(s: ContractState, ctx: StepContext) -> Outcome:
    _see_contract(s, await ctx.api.contracts.get_contract(s.contract_id))
    return _next(s)


async def list_contracts(s: ContractState, ctx: StepContext) -> Outcome:
    # One call that pages internally (idempotent GETs).
    contract = _pick_contract(await ctx.api.contracts.get_contract_list(), ctx.clock.now())
    if contract is None:
        return ContractPhase.NEGOTIATE if s.nav_status == "DOCKED" else ContractPhase.NEGOTIATE_DOCK
    _see_contract(s, contract)
    return _next(s)


async def negotiate_dock(s: ContractState, ctx: StepContext) -> Outcome:
    nav = (await ctx.api.fleet.dock(s.ship)).nav
    s.nav_status, s.location = nav.status, nav.waypointSymbol
    return ContractPhase.NEGOTIATE


async def negotiate(s: ContractState, ctx: StepContext) -> Outcome:
    contract = await ctx.api.contracts.negotiate(s.ship)
    s.negotiated = True
    _see_contract(s, contract)
    return _next(s)


async def read_waypoints(s: ContractState, ctx: StepContext) -> Outcome:
    waypoints = await ctx.api.systems.list_waypoints(s.system, limit=20)
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    s.marketplaces = sorted(w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    s.markets_read = not s.marketplaces
    return ContractPhase.MARKETS if s.marketplaces else _next(s)


async def read_markets(s: ContractState, ctx: StepContext) -> Outcome:
    symbol = s.marketplaces[s.market_cursor]
    market = await ctx.api.systems.get_market(s.system, symbol)
    sells = {item.symbol: "EXCHANGE" for item in market.exchange}
    sells.update({item.symbol: "EXPORT" for item in market.exports})
    s.sells[symbol] = sells
    if market.tradeGoods:  # one of our ships is there
        s.prices_seen[symbol] = {g.symbol: g.purchasePrice for g in market.tradeGoods if g.symbol in sells}
    s.market_cursor += 1
    if s.market_cursor < len(s.marketplaces):
        return ContractPhase.MARKETS
    s.markets_read = True
    return _next(s)


async def accept(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.accept(s.contract_id)
    _see_contract(s, result.contract)
    s.earned += s.on_accepted
    return _next(s)


async def arrived(s: ContractState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status = trip.dest, "DOCKED"
    return _next(s)


async def read_market(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, _ = _term_numbers(s)
    market = await ctx.api.systems.get_market(s.system, s.location)
    trade = next((g for g in market.tradeGoods or [] if g.symbol == good and g.type != "IMPORT"), None)
    if trade is None:
        raise ContractError(f"{good} is not for sale at {s.location}")
    if s.max_unit_price is not None and trade.purchasePrice > s.max_unit_price:
        raise ContractError(f"{good} costs {trade.purchasePrice} at {s.location}, above the limit {s.max_unit_price}")
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _next(s)


async def read_credits(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, to_buy = _term_numbers(s)
    s.credits = (await ctx.api.agent.get_my_agent()).credits
    if s.credits < to_buy * s.price:
        raise ContractError(f"not enough credits: {to_buy} {good} at {s.price} cost about {to_buy * s.price}, "
                            f"the agent has {s.credits}")
    return _next(s)


async def buy(s: ContractState, ctx: StepContext) -> Outcome:
    good, _, to_buy = _term_numbers(s)
    units = min(s.trade_volume, to_buy, _free(s))
    result = await ctx.api.fleet.purchase(s.ship, good, units)
    _see_cargo(s, result.cargo)
    s.credits = result.agent.credits
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    return _next(s)


async def deliver(s: ContractState, ctx: StepContext) -> Outcome:
    good, need, _ = _term_numbers(s)
    units = min(need, s.cargo.get(good, 0))
    result = await ctx.api.contracts.deliver(s.contract_id, s.ship, good, units)
    _see_contract(s, result.contract)
    _see_cargo(s, result.cargo)
    s.delivered += units
    return _next(s)


async def fulfill(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.fulfill(s.contract_id)
    _see_contract(s, result.contract)
    s.earned += s.on_fulfilled
    return None


class FulfillContract(Actor[ContractState]):
    State = ContractState
    steps = {
        ContractPhase.SHIP: read_ship,
        ContractPhase.CONTRACT: read_contract,
        ContractPhase.CONTRACTS: list_contracts,
        ContractPhase.NEGOTIATE_DOCK: negotiate_dock,
        ContractPhase.NEGOTIATE: negotiate,
        ContractPhase.WAYPOINTS: read_waypoints,
        ContractPhase.MARKETS: read_markets,
        ContractPhase.ACCEPT: accept,
        ContractPhase.ARRIVED: arrived,
        ContractPhase.MARKET: read_market,
        ContractPhase.CREDITS: read_credits,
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
        A finished trip waiting to be consumed is the truth already, and the read-only phases change nothing (this
        actor holds the ship and the contract). After a mutating phase the server may have applied the request
        unseen: start over from SHIP, which re-reads the ship and the contract; `_next` then continues from there.
        """
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = ContractPhase.SHIP
