"""The BuyShips actor and the `buy_ships` job."""
from typing import Any

from actors.buy_ships.plan import count_types
from actors.buy_ships.signatures import offer_signature, ship_signature
from actors.buy_ships.state import BUY_SHIPS_LEASE, BuyPhase, BuyShipsError, BuyShipsState, system_of
from actors.buy_ships.steps import (
    arrived,
    buy,
    fetch_credits,
    fetch_ships,
    fetch_shipyards,
    fetch_yard,
    fetch_yards,
    hand,
    pick,
    saw_credits,
    saw_hq,
    saw_ships,
    saw_shipyards,
    saw_yard,
    saw_yards,
)
from actors.jobs import JOBS, JobContext, ShipInfo
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship
from runtime.actor import Actor, StepContext


class BuyShips(Actor[BuyShipsState]):
    State = BuyShipsState
    steps = {
        BuyPhase.SHIPS: fetch_ships,
        BuyPhase.SAW_SHIPS: saw_ships,
        BuyPhase.SAW_HQ: saw_hq,
        BuyPhase.SHIPYARDS: fetch_shipyards,
        BuyPhase.SAW_SHIPYARDS: saw_shipyards,
        BuyPhase.YARDS: fetch_yards,
        BuyPhase.SAW_YARDS: saw_yards,
        BuyPhase.PICK: pick,
        BuyPhase.ARRIVED: arrived,
        BuyPhase.YARD: fetch_yard,
        BuyPhase.SAW_YARD: saw_yard,
        BuyPhase.CREDITS: fetch_credits,
        BuyPhase.SAW_CREDITS: saw_credits,
        BuyPhase.BUY: buy,
        BuyPhase.HAND: hand,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, BuyShipsError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuyShipsState, ctx: StepContext) -> None:
        """
        Only BUY changes the game. After it failed or was interrupted the server may have sold us the ship unseen:
        start over from SHIPS, whose fresh listing shows it (and `_next` then buys only what is still missing).
        A finished sub-actor waiting to be consumed, and the read-only phases, need nothing.
        """
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIPS


def missing_ships(order: dict[str, int], fleet: list[Ship], signatures: dict[str, str]) -> dict[str, int]:
    """Ships of each type the fleet lacks to have `order[type]` of each (types recognised by `signatures`)."""
    owned = count_types({ship.symbol: ship_signature(ship) for ship in fleet}, signatures)
    return {t: n - owned[t] for t, n in order.items() if n > owned[t]}


def buy_ships_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> BuyShipsState | None:
    """
    Use this ship as the presence ship to grow the fleet to `params["order"]` (ship type -> how many the fleet should
    have, counting ships already owned). Other params (optional): `shipyard` (buy everything there), `system`
    (default: the shipyard's, else none: the cheapest known yard anywhere this ship can reach, jumping as needed),
    `max_total_price` (per run), `credit_reserve`, `jump` (false; true: a ship in another system than `system` jumps
    there through our gate), `then` (what each ship bought is for, see BuyShipsOrder: handed over by the dispatcher,
    never idle in between), `delivery` / `deliver_to` / `time_value` (as BuyShipsOrder's). Restrict the rule to
    suitable ships (e.g. `frames: ["FRAME_PROBE"]`).

    Declines when another BuyShips runs (its lease), without a cache, when the cache has no complete ship list (the
    dispatcher's scan fills it), when the ship is in another system than a given one (unless `jump`), when the cached
    fleet already has
    the order (types recognised by the specs of cached shipyard reads), when no shipyard the cache knows sells a
    missing type, or when the cached credits minus the reserve pay for none of the missing types at their known
    price.
    """
    order = {t: int(n) for t, n in (params.get("order") or {}).items()}
    shipyard = params.get("shipyard")
    system = params.get("system") or (system_of(shipyard) if shipyard else None)  # None: anywhere
    reader = context.reader
    jump = bool(params.get("jump", False))
    if not order or BUY_SHIPS_LEASE in context.leases or not hasattr(reader, "ship_specs") or \
            (system is not None and ship.system != system and not jump):
        return None
    reserve = int(params.get("credit_reserve", 0))
    if not _affords_any(reader, _cached_missing(reader, order, system, shipyard), system, shipyard, reserve):
        return None
    delivery = {k: params[k] for k in ("delivery", "deliver_to", "time_value") if params.get(k) is not None}
    return BuyShipsState(ship=ship.symbol, order=order, fleet_target=True, system=system, shipyard=shipyard,
                         max_total_price=params.get("max_total_price"), credit_reserve=reserve, allow_jump=jump,
                         then=params.get("then"), **delivery)


def _cached_missing(reader, order: dict[str, int], system: str, shipyard: str | None) -> dict[str, int]:
    """What the cached fleet lacks of `order` (none without a complete ship list), sold in the known shipyards."""
    fleet = reader.fleet()
    if fleet is None:
        return {}
    signatures = {t: offer_signature(o) for t, o in reader.ship_specs(system).items()}
    missing = missing_ships(order, fleet.value, signatures)
    known = reader.shipyards(system) if system else any(reader.shipyards(s) for s in reader.known_systems())
    if known:  # the cache knows the system's (or any) shipyards: only types sold there
        missing = {t: n for t, n in missing.items() if _sold(reader.shipyards_selling(t, system), shipyard)}
    return missing


def _sold(yards: list[str], shipyard: str | None) -> bool:
    return shipyard in yards if shipyard else bool(yards)


def _affords_any(reader, missing: dict[str, int], system: str, shipyard: str | None, reserve: int) -> bool:
    """Whether the cached credits minus `reserve` pay for any missing type at its known price (no agent: yes)."""
    agent = reader.agent()
    if agent is None:
        return bool(missing)
    prices = {t: [p for p in reader.ship_prices(t, system=system) if shipyard in (None, p.shipyard)]
              for t in missing}
    return any(not p or agent.value.credits - p[0].purchase_price >= reserve for p in prices.values())


JOBS.register("buy_ships", buy_ships_job,
              "grow the fleet to params.order (ship type -> count), using this ship at the shipyard, by default the "
              "cheapest known anywhere (params: order, shipyard, system, max_total_price, credit_reserve, jump, then, "
              "delivery, deliver_to, time_value)", wants_context=True)
