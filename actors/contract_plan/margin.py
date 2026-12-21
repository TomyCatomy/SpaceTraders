"""The profit check before accepting: the contract's expected margin at the known prices.

`expected_margin` = the payment (onAccepted + onFulfilled) less, for every unit still to deliver, its price at the
chosen seller (`prices_seen`; a good with none comes from extraction, counted at nothing here: see sourcing.py)
and the CRUISE fuel of its trips: one round trip seller -> destination per hold (`cargo_capacity`) at
DEFAULT_FUEL_PRICE per FUEL unit. Rough on purpose (no price impact, no BURN,
the ships' time not counted): it is for the operator (HQ `/actors/{id}`), not a decision rule.

A contract expected to lose money is accepted all the same (`accepted_at_loss`): the contract pipeline earns far more
than one contract can lose, and the game offers no way to replace an offer at once. The API has no endpoint to
decline an unaccepted contract (client/contracts.py: accept, deliver, fulfill, negotiate), and negotiating is refused
(4511) while the agent holds any unfulfilled contract, an unaccepted offer included. So the plan never waits or polls
for a better offer.
"""
import math

from actors.contract_plan.sources import _open_goods
from actors.contract_plan.state import ContractPlanState
from actors.routing import DEFAULT_FUEL_PRICE, FUEL_UNIT, distance, fuel_cost


def expected_margin(s: ContractPlanState) -> int | None:
    """Credits the contract should leave at the known prices; None when a bought good's price (or the payment) is
    unknown."""
    if s.on_fulfilled <= 0:
        return None
    cost = 0.0
    for term in _open_goods(s):
        good, units = term.tradeSymbol, term.unitsRequired - term.unitsFulfilled
        source = s.sellers.get(good)
        price = 0 if source is None else s.prices_seen.get(source, {}).get(good)
        if price is None:
            return None
        cost += units * price + (0 if source is None else _fuel(s, source, term.destinationSymbol, units))
    return math.floor(s.on_accepted + s.on_fulfilled - cost)


def _fuel(s: ContractPlanState, source: str, dest: str, units: int) -> float:
    """Credits of CRUISE fuel for the round trips source -> dest that carry `units` (one per hold)."""
    coords = s.coords or {}
    if source not in coords or dest not in coords:
        return 0.0
    trips = math.ceil(units / max(1, s.cargo_capacity))
    return trips * 2 * fuel_cost(distance(coords[source], coords[dest])) * DEFAULT_FUEL_PRICE / FUEL_UNIT


def note_margin(s: ContractPlanState) -> None:
    """Keep the expected margin on the state (once, from the plan's first sources); before accepting, mark a
    contract accepted at an expected loss."""
    if s.expected_margin is None:
        s.expected_margin = expected_margin(s)
    if not s.accepted:
        s.accepted_at_loss = s.expected_margin is not None and s.expected_margin < 0


def fuel_per_unit(s: ContractPlanState, source: str, dest: str) -> float:
    """Credits of CRUISE fuel per unit carried from `source` to `dest` (a full hold per round trip)."""
    hold = max(1, s.cargo_capacity)
    return _fuel(s, source, dest, hold) / hold
