"""
PlanContract: take on a PROCUREMENT contract end to end. Pick (or negotiate) the contract, work out where each good
comes from, accept it, then hand it to FulfillContract (actors/contract.py) with one supplier per source.

`ContractPlanState(ship, contract_id=None, negotiate=True, max_unit_price=None, price_max_age=1h, buyers=[],
miners=[], haulers=[], prefer_mining=False)`:
1. **Contract:** read the ship (position), then the given contract, or the agent's contracts: the first usable one
   (unfulfilled PROCUREMENT before its deadlines, accepted ones first). With none, dock if needed and negotiate one at
   the ship's waypoint (unless `negotiate=False`).
2. **Sources, before accepting:** read the system's waypoints and every marketplace (STATIC_MAX_AGE, one per step).
   A market sells a good it lists as an export or exchange. Each good still needed gets:
   - a seller (`choose_seller`): the cheapest market with a known recent price (from the reads and the cache's
     `CacheReader.cheapest`, at most `price_max_age` old), else the shortest trip ship -> market -> destination,
     exports first. The ship and every ship in `buyers` buy it there: one `DirectTradeSupplier` each;
   - or, if no market sells it (or `prefer_mining`) and `miners` are given, an asteroid (`choose_mine`): the best
     valid cached survey yield (`CacheReader.waypoint_yield`), else the nearest asteroid whose deposit traits suggest
     the good, not stripped first. One `MultiStepSupplier`: the miners extract it (`MineGood`), and the `haulers`, if
     any, take it over at the asteroid and deliver it (else the miners deliver it themselves).
   A good with no source fails the plan *without accepting* (ContractError).
3. **Accept** (if not yet), then `Call(ContractState(...))` with the suppliers. The plan is DONE when the contract is
   fulfilled; a failed FulfillContract fails it.

Every decision comes from `_next` and the contract as last read. Reconcile after a mutating phase (dock, negotiate,
accept) goes back to SHIP, which re-reads the ship and the contract (or the list, which shows a negotiated contract
whose response was lost), so neither is repeated. The sources and the chosen sellers are kept on the state, so a
resumed plan buys where the first run would have.

The planner claims every ship it names and, once known, the contract. Failures as infeasible (ContractError) are
remembered for INFEASIBLE_COOLDOWN, so the `contract` and `mine_contract` jobs decline meanwhile.
"""
import functools
from datetime import timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import model_validator

from actors.contract import ContractError, ContractState, recently_infeasible, remember_infeasible
from actors.cyclical import CyclicalState
from actors.fetch import (
    FetchContractsState,
    FetchContractState,
    FetchMarketState,
    FetchShipState,
    FetchWaypointsState,
)
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.mining import MineGoodState, can_mine
from actors.multi_step import MultiStepSupplierState
from actors.routing import distance
from actors.sell import SellCargoState
from actors.supply import DirectTradeSupplierState, SupplierState
from actors.survey import SURVEYABLE_TYPES, TRAIT_GOODS
from actors.travel import STATIC_MAX_AGE, TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_contract, note_response

PRICE_MAX_AGE = timedelta(hours=1)  # cached prices younger than this count as known when choosing a seller


class PlanPhase(StrEnum):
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
    HAULED = "HAULED"


MUTATING = frozenset({PlanPhase.NEGOTIATE_DOCK, PlanPhase.NEGOTIATE, PlanPhase.ACCEPT})


class ContractPlanState(BaseState):
    kind: Literal["contract_plan"] = "contract_plan"
    phase: PlanPhase = PlanPhase.SHIP

    ship: str  # the hauler
    contract_id: str | None = None  # None: use the first usable contract, or negotiate one
    negotiate: bool = True  # with no usable contract, negotiate one (else fail)
    max_unit_price: int | None = None  # buyers refuse to buy above this purchase price
    price_max_age: timedelta = PRICE_MAX_AGE  # cached prices this young decide the seller
    buyers: list[str] = []  # more ships that buy at the sellers (the ship itself always does)
    miners: list[str] = []  # ships with mining lasers, for goods no market sells
    haulers: list[str] = []  # ships that carry what the miners extract (none: the miners deliver themselves)
    prefer_mining: bool = False  # mine a good (when an asteroid is known for it) even if a market sells it

    # The hauler, as last seen.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None

    # The contract, as last seen.
    accepted: bool = False
    fulfilled: bool = False
    deliveries: list[ContractOrder] = []
    on_accepted: int = 0

    # The system: coordinates, markets (good -> EXPORT / EXCHANGE), asteroids (their traits), known prices.
    coords: dict[str, tuple[int, int]] | None = None
    marketplaces: list[str] = []
    market_cursor: int = 0
    markets_read: bool = False
    sells: dict[str, dict[str, str]] = {}
    asteroids: dict[str, list[str]] = {}
    prices_seen: dict[str, dict[str, int]] = {}  # market -> good -> purchase price, recent enough to trust
    sellers: dict[str, str] = {}  # good -> market it is bought at; fixed once chosen
    mines: dict[str, str] = {}  # good -> asteroid it is mined at; fixed once chosen

    # Bookkeeping, from this plan and its haul.
    negotiated: bool = False
    earned: int = 0
    acquired: int = 0
    delivered: int = 0

    @model_validator(mode="after")
    def _check_ships(self) -> "ContractPlanState":
        ships = [self.ship, *self.buyers]
        if len(set(ships)) != len(ships):
            raise ValueError(f"the ship and the buyers must be different ships: {ships}")
        crew = [*self.buyers, *self.miners, *self.haulers]  # the ship itself may also mine or haul
        if len(set(crew)) != len(crew):
            raise ValueError(f"buyers, miners and haulers must be different ships: {crew}")
        return self

    def all_ships(self) -> list[str]:
        return list(dict.fromkeys([self.ship, *self.buyers, *self.miners, *self.haulers]))

    def claims(self) -> set[str]:
        claims = {ship_lease(ship) for ship in self.all_ships()}
        if self.contract_id is not None:
            claims.add(contract_lease(self.contract_id))
        return claims


def _remembers_infeasible(step):
    """Step decorator: remember a ContractError for the job factory, then let it fail the step as usual."""
    @functools.wraps(step)
    async def wrapper(s: ContractPlanState, ctx: StepContext) -> Outcome:
        try:
            return await step(s, ctx)
        except ContractError as error:
            remember_infeasible(s.contract_id, ctx, str(error))
            raise
    return wrapper


# --- pure helpers -------------------------------------------------------------------------------------------------

def _see_contract(s: ContractPlanState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise ContractError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT is supported")
    s.contract_id = contract.id
    s.accepted, s.fulfilled = contract.accepted, contract.fulfilled
    s.deliveries = contract.terms.deliver or []
    s.on_accepted = contract.terms.payment.onAccepted


def _usable(contract: Contract, now) -> bool:
    if contract.type != "PROCUREMENT" or contract.fulfilled or contract.terms.deadline <= now:
        return False
    return contract.accepted or contract.deadlineToAccept is None or contract.deadlineToAccept > now


def pick_contract(contracts: list[Contract], now) -> Contract | None:
    """The first usable contract, accepted ones first."""
    usable = sorted((c for c in contracts if _usable(c, now)), key=lambda c: not c.accepted)  # stable
    return usable[0] if usable else None


def _open_goods(s: ContractPlanState) -> list[ContractOrder]:
    return [t for t in s.deliveries if t.unitsFulfilled < t.unitsRequired]


def _trip(s: ContractPlanState, via: str, dest: str) -> float:
    here = s.coords.get(s.location, s.coords[via])
    return distance(here, s.coords[via]) + distance(s.coords[via], s.coords.get(dest, s.coords[via]))


def choose_seller(s: ContractPlanState, good: str, dest: str) -> str | None:
    """
    Where to buy `good` for delivery at `dest`, or None if no market sells it. If any candidate's price is known
    (`prices_seen`), the cheapest of those (then the shortest trip); otherwise the shortest trip ship -> market ->
    destination, exports before exchanges, then by symbol. Kept in `sellers` once chosen.
    """
    if good in s.sellers:
        return s.sellers[good]
    candidates = sorted(m for m in s.marketplaces if good in s.sells.get(m, {}))
    if not candidates:
        return None
    priced = [m for m in candidates if good in s.prices_seen.get(m, {})]
    if priced:
        seller = min(priced, key=lambda m: (s.prices_seen[m][good], _trip(s, m, dest), m))
    else:
        seller = min(candidates, key=lambda m: (_trip(s, m, dest), s.sells[m][good] != "EXPORT", m))
    s.sellers[good] = seller
    return seller


def choose_mine(s: ContractPlanState, good: str, dest: str, ctx: StepContext) -> str | None:
    """
    Where to mine `good`, or None: the asteroid whose valid cached surveys promise the most of it
    (`CacheReader.waypoint_yield`), else the nearest asteroid whose deposit traits suggest it (`TRAIT_GOODS`, an
    approximation), not stripped before stripped. Kept in `mines` once chosen.
    """
    if good in s.mines:
        return s.mines[good]
    reader = getattr(ctx.cache, "reader", None)
    mine = None
    if reader is not None and hasattr(reader, "waypoint_yield"):
        mine = next((y.waypoint for y in reader.waypoint_yield(s.system, good, ctx.clock.now())
                     if y.waypoint in s.asteroids), None)
    if mine is None:
        suggested = [w for w, traits in s.asteroids.items()
                     if any(good in TRAIT_GOODS.get(t, frozenset()) for t in traits)]
        if suggested:
            mine = min(suggested, key=lambda w: ("STRIPPED" in s.asteroids[w], _trip(s, w, dest), w))
    if mine is not None:
        s.mines[good] = mine
    return mine


def _plan_sources(s: ContractPlanState, ctx: StepContext) -> None:
    """A seller or a mine for every good still needed, or ContractError."""
    for term in _open_goods(s):
        good, dest = term.tradeSymbol, term.destinationSymbol
        if good in s.sellers or good in s.mines:
            continue
        if s.prefer_mining and s.miners and choose_mine(s, good, dest, ctx) is not None:
            continue
        if choose_seller(s, good, dest) is not None:
            continue
        if not s.miners:
            raise ContractError(f"{good} is not sold in {s.system} (no market exports or exchanges it)")
        if choose_mine(s, good, dest, ctx) is None:
            raise ContractError(f"{good} is not sold in {s.system}, and no asteroid there is known to hold it")


def _go(dest: str) -> TravelState:
    """An intra-system trip for a cyclical part (the ship is filled in when it runs)."""
    return TravelState(ship="", dest=dest, dock=False)


def build_suppliers(s: ContractPlanState) -> list[SupplierState]:
    """
    The suppliers for the goods still needed. A bought good: one DirectTradeSupplier per buying ship (the ship, then
    `buyers`) at its seller. A mined good: one MultiStepSupplier with every miner (each `MineGood` at the good's
    asteroid) and, with `haulers`, a second step of haulers that take it over at the asteroid. Ships are shared by
    the suppliers; FulfillContract runs one batch per ship at a time.

    Every ship's cyclical actor gets its parts here: a cycle is a trip from where it starts (the market, the asteroid)
    to the contract, so `init` takes the ship to that beginning point and `reset` brings it back there (the trip the
    other way); `terminate` sells what is left aboard (`SellCargo`).
    """
    goods = list(dict.fromkeys(t.tradeSymbol for t in _open_goods(s)))
    suppliers: list[SupplierState] = []
    for good in goods:
        if good in s.mines:
            mine = s.mines[good]
            parts = dict(init=_go(mine), reset=_go(mine), terminate=SellCargoState(ship=""))
            steps = [[CyclicalState(ship=ship, task=MineGoodState(good=good, at=mine, units=0), **parts)
                      for ship in s.miners]]
            if s.haulers:  # they take the good over at the asteroid (the meeting point)
                steps.append([CyclicalState(ship=ship, **parts) for ship in s.haulers])
            suppliers.append(MultiStepSupplierState(good=good, steps=steps))
        else:
            market = s.sellers[good]
            suppliers += [DirectTradeSupplierState(good=good, ship=ship, market=market,
                                                   max_unit_price=s.max_unit_price, init=_go(market),
                                                   reset=_go(market), terminate=SellCargoState(ship=""))
                          for ship in [s.ship, *s.buyers]]
    return suppliers


def _learn_cached_prices(s: ContractPlanState, ctx: StepContext) -> None:
    """Add recent prices of the contract's goods from the cache (filled by scouting ships), if there is one."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "cheapest"):
        return
    since = ctx.clock.now() - s.price_max_age
    for good in {t.tradeSymbol for t in s.deliveries}:
        for price in reader.cheapest(good, system=s.system, since=since):
            if price.listing != "IMPORT" and good in s.sells.get(price.market, {}):
                s.prices_seen.setdefault(price.market, {}).setdefault(good, price.purchase_price)


def _next(s: ContractPlanState, ctx: StepContext) -> Outcome:
    if s.fulfilled:
        return None
    if not s.markets_read:
        return PlanPhase.WAYPOINTS  # then every market, one per step
    _plan_sources(s, ctx)  # every good must have a source before we commit to the contract
    if not s.accepted:
        return PlanPhase.ACCEPT
    haul = ContractState(contract_id=s.contract_id, suppliers=build_suppliers(s))
    return Call(haul, then=PlanPhase.HAULED)


# --- steps --------------------------------------------------------------------------------------------------------

async def fetch_ship(s: ContractPlanState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=PlanPhase.SAW_SHIP)


async def saw_ship(s: ContractPlanState, ctx: StepContext) -> Outcome:
    nav = finished_sub(s, FetchShipState).result.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    if s.contract_id is not None:
        return Call(FetchContractState(contract_id=s.contract_id), then=PlanPhase.SAW_CONTRACT)
    return Call(FetchContractsState(), then=PlanPhase.SAW_CONTRACTS)


@_remembers_infeasible
async def saw_contract(s: ContractPlanState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    return _next(s, ctx)


@_remembers_infeasible
async def saw_contracts(s: ContractPlanState, ctx: StepContext) -> Outcome:
    contract = pick_contract(finished_sub(s, FetchContractsState).result, ctx.clock.now())
    if contract is None:
        if not s.negotiate:
            raise ContractError("no usable contract, and negotiating is off")
        return PlanPhase.NEGOTIATE if s.nav_status == "DOCKED" else PlanPhase.NEGOTIATE_DOCK
    _see_contract(s, contract)
    return _next(s, ctx)


async def negotiate_dock(s: ContractPlanState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.dock(s.ship)
    note_response(ctx, s.ship, result)
    nav = result.nav
    s.nav_status, s.location = nav.status, nav.waypointSymbol
    return PlanPhase.NEGOTIATE


@_remembers_infeasible
async def negotiate(s: ContractPlanState, ctx: StepContext) -> Outcome:
    contract = await ctx.api.contracts.negotiate(s.ship)
    note_contract(ctx, contract)
    s.negotiated = True
    _see_contract(s, contract)
    return _next(s, ctx)


async def fetch_waypoints(s: ContractPlanState, ctx: StepContext) -> Outcome:
    return Call(FetchWaypointsState(system=s.system, max_age=STATIC_MAX_AGE), then=PlanPhase.SAW_WAYPOINTS)


@_remembers_infeasible
async def saw_waypoints(s: ContractPlanState, ctx: StepContext) -> Outcome:
    waypoints = finished_sub(s, FetchWaypointsState).result
    s.coords = {w.symbol: (w.x, w.y) for w in waypoints}
    s.marketplaces = sorted(w.symbol for w in waypoints if any(t.symbol == "MARKETPLACE" for t in w.traits or []))
    s.asteroids = {w.symbol: sorted({t.symbol for t in w.traits or []} | {m.symbol for m in w.modifiers or []})
                   for w in waypoints if w.type in SURVEYABLE_TYPES}
    s.market_cursor = 0
    if s.marketplaces:
        return PlanPhase.MARKETS
    s.markets_read = True
    return _next(s, ctx)


async def fetch_markets(s: ContractPlanState, ctx: StepContext) -> Outcome:
    order = FetchMarketState(system=s.system, waypoint=s.marketplaces[s.market_cursor], max_age=STATIC_MAX_AGE)
    return Call(order, then=PlanPhase.SAW_MARKETS)


@_remembers_infeasible
async def saw_markets(s: ContractPlanState, ctx: StepContext) -> Outcome:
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
        return PlanPhase.MARKETS
    s.markets_read = True
    _learn_cached_prices(s, ctx)
    return _next(s, ctx)


@_remembers_infeasible
async def accept(s: ContractPlanState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.accept(s.contract_id)
    note_response(ctx, None, result)
    _see_contract(s, result.contract)
    s.earned += s.on_accepted
    return _next(s, ctx)


async def hauled(s: ContractPlanState, ctx: StepContext) -> Outcome:
    haul = finished_sub(s, ContractState)  # a failed haul fails the plan
    s.fulfilled = haul.fulfilled
    s.earned += haul.earned
    s.acquired, s.delivered = haul.acquired, haul.delivered
    return None


class PlanContract(Actor[ContractPlanState]):
    State = ContractPlanState
    steps = {
        PlanPhase.SHIP: fetch_ship,
        PlanPhase.SAW_SHIP: saw_ship,
        PlanPhase.SAW_CONTRACT: saw_contract,
        PlanPhase.SAW_CONTRACTS: saw_contracts,
        PlanPhase.NEGOTIATE_DOCK: negotiate_dock,
        PlanPhase.NEGOTIATE: negotiate,
        PlanPhase.WAYPOINTS: fetch_waypoints,
        PlanPhase.SAW_WAYPOINTS: saw_waypoints,
        PlanPhase.MARKETS: fetch_markets,
        PlanPhase.SAW_MARKETS: saw_markets,
        PlanPhase.ACCEPT: accept,
        PlanPhase.HAULED: hauled,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ContractError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: ContractPlanState, ctx: StepContext) -> None:
        """After a mutating phase the server may have applied the request unseen: start over from SHIP, which
        re-reads the ship and the contract (or the list). A finished sub-actor waiting to be consumed is the truth."""
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = PlanPhase.SHIP


# --- the `contract` job (actors/jobs.py) ----------------------------------------------------------------------------

def contract_job(ship: ShipInfo, params: dict[str, Any]) -> ContractPlanState | None:
    """
    Take on a procurement contract with this ship. Params (all optional): `contract_id`, `negotiate` (default true),
    `max_unit_price`, `buyers`, `miners` and `haulers` (lists of ship symbols), `prefer_mining`. Declines ships
    without a hold, ships listed as buyers or miners, and, for INFEASIBLE_COOLDOWN after a contract failed as
    infeasible (not sold here, too expensive, no supplier left, ...), every ship: the agent holds one contract at a
    time, so another ship would only fail on the same one. Other failures are left to the dispatcher's backoff.
    """
    buyers, miners = list(params.get("buyers") or []), list(params.get("miners") or [])
    haulers = list(params.get("haulers") or [])
    if ship.cargo_capacity <= 0 or ship.symbol in buyers or ship.symbol in miners:
        return None
    contract_id = params.get("contract_id")
    if recently_infeasible(contract_id) is not None:
        return None
    return ContractPlanState(ship=ship.symbol, contract_id=contract_id, negotiate=params.get("negotiate", True),
                             max_unit_price=params.get("max_unit_price"), buyers=buyers, miners=miners,
                             haulers=haulers, prefer_mining=bool(params.get("prefer_mining", False)))


JOBS.register("contract", contract_job,
              "pick or negotiate a PROCUREMENT contract, find where its goods are sold (or mined), accept it and "
              "supply it (params: contract_id, negotiate, max_unit_price, buyers, miners, haulers, prefer_mining)")


# --- the `mine_contract` job ----------------------------------------------------------------------------------------

def is_miner(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and can_mine(ship.mounts)


def is_hauler(ship: ShipInfo) -> bool:
    return ship.cargo_capacity > 0 and not can_mine(ship.mounts) and ship.fuel_capacity > 0


def mine_contract_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> ContractPlanState | None:
    """
    Mine a contract's goods with `miners` (default 1) mining ships and `haulers` (default 1) haulers of this ship's
    system, once that many are idle (`JobContext.idle_ships`, by symbol): a `contract` plan with `prefer_mining`, no
    negotiating, its ship the first hauler (else the first miner, which then also buys what cannot be mined). The
    offered ship must be one of those chosen. Declines while another contract plan runs (one contract at a time),
    while any actor holds the contract's lease, and after an infeasible failure (INFEASIBLE_COOLDOWN).
    """
    want_miners, want_haulers = int(params.get("miners", 1)), int(params.get("haulers", 1))
    if not (is_miner(ship) or is_hauler(ship)):
        return None
    if any(state.kind in ("contract_plan", "contract") and not state.finished for state in context.running()):
        return None
    contract_id = params.get("contract_id")
    if contract_id is not None and context.leases.get(contract_lease(contract_id)):
        return None
    if recently_infeasible(contract_id) is not None:
        return None
    pool = [other for other in context.idle_ships.values() if other.system == ship.system]
    miners = sorted(other.symbol for other in pool if is_miner(other))[:want_miners]
    haulers = sorted(other.symbol for other in pool if is_hauler(other))[:want_haulers]
    if len(miners) < want_miners or len(haulers) < want_haulers or ship.symbol not in miners + haulers:
        return None
    lead = (haulers or miners)[0]
    return ContractPlanState(ship=lead, contract_id=contract_id, negotiate=False, miners=miners, haulers=haulers,
                             prefer_mining=True)


JOBS.register("mine_contract", mine_contract_job,
              "mine a PROCUREMENT contract's goods with idle miners and haulers once enough are idle (params: miners, "
              "haulers, contract_id)", wants_context=True)
