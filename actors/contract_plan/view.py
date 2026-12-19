"""What the operation view shows of a contract plan: the contract, its goods, pay, buyers and where the plan stands."""
from typing import Any

from actors.contract import ContractState
from runtime.state import BaseState


class ContractPlanView:
    """Mixed into ContractPlanState: `detail_extra` is merged into the operation's detail (actors/operations/views)."""

    def detail_extra(self) -> dict[str, Any]:
        haul = next((n for n in self.active_path() if isinstance(n, ContractState)), None)
        return {"contract": {
            "id": self.contract_id, "accepted": self.accepted, "fulfilled": self.fulfilled,
            "stage": _stage(self, haul), "goods": _goods(self, haul),
            "pay": {"on_accepted": self.on_accepted, "on_fulfilled": self.on_fulfilled, "earned": self.earned},
            "buyers": _buyers(self, haul), "sourcing": _sourcing(self), "haul": _haul(haul)}}


def _stage(s, haul: ContractState | None) -> str:
    """The plan's phase says DIVERT for the whole haul (a Call keeps the phase that made it): this says what runs."""
    if s.finished:
        return "finished"
    if haul is not None:
        return "hauling"
    return str(s.phase.value).lower()


def _goods(s, haul: ContractState | None) -> list[dict[str, Any]]:
    out = []
    for term in s.deliveries:
        left = haul.remaining.get(term.tradeSymbol) if haul is not None else None
        delivered = term.unitsRequired - left if left is not None else term.unitsFulfilled
        out.append({"good": term.tradeSymbol, "to": term.destinationSymbol, "required": term.unitsRequired,
                    "delivered": max(delivered, term.unitsFulfilled)})
    return out


def _buyers(s, haul: ContractState | None) -> list[dict[str, Any]]:
    busy = {ship for info in (haul.batches.values() if haul else []) for ship in haul.suppliers[info.supplier].ships()}
    gone = set(haul.gone) if haul else set()
    return [{"ship": ship, "borrowed": ship in s.borrowed, "state": _buyer_state(ship, haul, busy, gone)}
            for ship in s.all_ships()]


def _buyer_state(ship: str, haul: ContractState | None, busy: set[str], gone: set[str]) -> str:
    if ship in gone:
        return "gone"
    if haul is None:
        return "waiting"
    return ("leaving after its batch" if ship in haul.leaving else "running a batch") if ship in busy else "idle"


def _sourcing(s) -> dict[str, Any] | None:
    if s.sourcing is None:
        return None
    return {"mode": s.sourcing.mode, "goods": [{"good": g.good, "units": g.units, "buy_units": g.buy_units,
                                                 "reason": g.reason} for g in s.sourcing.goods],
            "diversion": {"done": s.diversion.done, "granted": s.diversion.granted,
                          "claim_until": s.diversion.claim_until}}


def _haul(haul: BaseState | None) -> dict[str, Any] | None:
    if haul is None:
        return None
    return {"phase": str(haul.phase.value), "acquired": haul.acquired, "delivered": haul.delivered,
            "batches": len(haul.batches), "diverted_units": haul.diverted_units, "waiting": haul.waiting,
            "problems": haul.problems[-3:]}
