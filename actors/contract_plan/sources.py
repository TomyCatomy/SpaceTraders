"""Choosing the contract and a source per good: the cheapest known seller, else the nearest, or an asteroid."""
from actors.contract import ContractError
from actors.contract_plan.state import ContractPlanState
from actors.routing import distance
from actors.survey import TRAIT_GOODS
from models.contracts.contract import Contract, ContractOrder
from runtime.actor import StepContext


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
