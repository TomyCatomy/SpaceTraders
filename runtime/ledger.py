"""
The ledger entries an action response carries (pure): what was earned or spent, by which ship, for which actor.

    entries = ledger_entries(ship, response, holder)    # [] for responses that move no credits

- a market `Transaction` (purchase, sale, refuel): `totalPrice`, spent on PURCHASE and earned on SELL; a jump's
  ANTIMATTER (`JumpResponse`) is kind JUMP, so trade impact (actors/trade/impact.py) never counts it as a trade;
- a `ShipyardTransaction` (buying a ship): `price`, spent;
- a `ScrapTransaction` (scrapping one): `totalPrice`, earned (kind SCRAP);
- a contract with the agent beside it (accept and fulfill responses; a delivery has no agent): the payment the
  contract's state says was just made, `onFulfilled` once fulfilled, else `onAccepted`.

Write-back (runtime/writeback.py) stores them with `SqlFetchCache.note_ledger`; `CacheReader.earnings` sums them.
"""
from typing import Any

from models.contracts.contract import Contract
from models.fleet.actions import JumpResponse
from models.fleet.scrap import ScrapTransaction
from models.systems.market import Transaction
from models.systems.shipyard import ShipyardTransaction


def ledger_entries(ship: str | None, response: Any, holder: tuple[str, str] | None = None,
                   operation_id: str | None = None,
                   source: str | None = None) -> list[dict[str, Any]]:
    """`holder`: (actor id, kind) of the top-level actor the ship worked for, if known; `operation_id`: the operation
    the movement was made for; `source`: the kind of the actor that made the request (all from runtime/writeback.py)."""
    actor = {"actor_id": holder[0] if holder else None, "actor_kind": holder[1] if holder else None,
             "operation_id": operation_id, "source": source}
    entries = [_market(response, _credits(response)), _shipyard(response), _scrap(response),
               _contract(response)]
    return [{**entry, "ship": entry.get("ship", ship), **actor} for entry in entries if entry is not None]


def _credits(response: Any) -> int | None:
    """The agent's credits after the movement: tells apart two identical trades in the same instant."""
    return getattr(getattr(response, "agent", None), "credits", None)


def _market(response: Any, credits: int | None) -> dict[str, Any] | None:
    t = getattr(response, "transaction", None)
    if not isinstance(t, Transaction) or t.type not in ("PURCHASE", "SELL"):
        return None
    kind = "JUMP" if isinstance(response, JumpResponse) else t.type
    return {"key": f"market:{t.timestamp.isoformat()}:{t.shipSymbol}:{kind}:{t.tradeSymbol}:{t.units}:{credits}",
            "at": t.timestamp, "kind": kind, "amount": t.totalPrice if t.type == "SELL" else -t.totalPrice,
            "ship": t.shipSymbol, "good": t.tradeSymbol, "units": t.units, "waypoint": t.waypointSymbol}


def _shipyard(response: Any) -> dict[str, Any] | None:
    t = getattr(response, "transaction", None)
    if not isinstance(t, ShipyardTransaction):
        return None
    return {"key": f"shipyard:{t.timestamp.isoformat()}:{t.waypointSymbol}:{t.shipType}", "at": t.timestamp,
            "kind": "SHIP_PURCHASE", "amount": -t.price, "good": t.shipType, "units": 1, "waypoint": t.waypointSymbol}


def _scrap(response: Any) -> dict[str, Any] | None:
    t = getattr(response, "transaction", None)
    if not isinstance(t, ScrapTransaction):
        return None
    return {"key": f"scrap:{t.shipSymbol}", "at": t.timestamp, "kind": "SCRAP", "amount": t.totalPrice,
            "ship": t.shipSymbol, "good": None, "units": 1, "waypoint": t.waypointSymbol}


def _contract(response: Any) -> dict[str, Any] | None:
    contract = getattr(response, "contract", None)
    if not isinstance(contract, Contract) or getattr(response, "agent", None) is None or not contract.accepted:
        return None
    stage, amount = (("fulfilled", contract.terms.payment.onFulfilled) if contract.fulfilled
                     else ("accepted", contract.terms.payment.onAccepted))
    return {"key": f"contract:{contract.id}:{stage}", "at": None, "kind": "CONTRACT", "amount": amount,
            "good": contract.id, "units": 0, "waypoint": None}
