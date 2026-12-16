"""Choosing the contract and a source per good: the cheapest known seller, else the nearest, or an asteroid."""
from actors.contract import ContractError
from actors.contract_plan.state import ContractPlanState
from actors.routing import distance
from models.contracts.contract import Contract, ContractOrder
from runtime.actor import StepContext


def _see_contract(s: ContractPlanState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise ContractError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT is supported")
    s.contract_id = contract.id
    s.accepted, s.fulfilled = contract.accepted, contract.fulfilled
    s.deliveries = contract.terms.deliver or []
    s.on_accepted = contract.terms.payment.onAccepted
    s.on_fulfilled = contract.terms.payment.onFulfilled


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
    priced = [m for m in candidates if good in s.prices_seen.get(m, {})]
    if priced:
        s.sellers[good] = min(priced, key=lambda m: (s.prices_seen[m][good], _trip(s, m, dest), m))
    elif candidates:
        s.sellers[good] = min(candidates, key=lambda m: (_trip(s, m, dest), s.sells[m][good] != "EXPORT", m))
    return s.sellers.get(good)


def _plan_sources(s: ContractPlanState, ctx: StepContext) -> None:
    """A seller for every good still needed (or, for a good no market sells, a running extraction operation that
    yields it, sourcing.py), or ContractError."""
    from actors.contract_plan.divert import has_extraction  # divert.py needs the state, which needs this module
    for term in _open_goods(s):
        if s.extraction == "only":
            if not has_extraction(s, ctx, term):
                raise ContractError(f"no running extraction yields {term.tradeSymbol} (buying is off)")
        elif choose_seller(s, term.tradeSymbol, term.destinationSymbol) is None and not has_extraction(s, ctx, term):
            raise ContractError(f"{term.tradeSymbol} is not sold in {s.system} (no market exports or exchanges it)"
                                " and no running extraction yields it")
