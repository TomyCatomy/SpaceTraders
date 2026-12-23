"""The budget trading and contracts share: what a full load of every trading ship costs, less what is aboard already."""
from datetime import timedelta
from typing import Any

from runtime.budget import ClaimKind

WINDOW = timedelta(hours=3)
TRADERS = ("multi_ship", "contract_plan")  # the ledger's actor kinds of the pool and the contracts


def ship_room(rt: Any, obs: Any, cfg: Any) -> Any:
    """Set the budget's trade floor and return `room(reserve)`: what a ship purchase keeping `reserve` could hold."""
    budget, reader, credits = rt.budget, rt.cache.reader, obs.credits
    if cfg is not None:
        budget.trade_floor = trade_floor(obs, reader)
    return lambda reserve: budget.room("startup:ship", ClaimKind.SHIP, credits, keep=reserve)


def trade_floor(obs: Any, reader: Any) -> int | None:
    """Cash to hold for trading and contracts: (their ships' cargo room) x (the average price per unit they paid in the
    last 3 h), less the cost of goods aboard. None while nothing was bought: the budget's `working_cash` holds."""
    bought = [e for e in reader.ledger(obs.now - WINDOW, limit=None)
              if e.kind == "PURCHASE" and e.good != "FUEL" and e.units]
    traded = [e for e in bought if e.actor_kind in TRADERS]
    if not traded:
        return None
    price = -sum(e.amount for e in traded) / sum(e.units for e in traded)
    ships = traders(obs)
    room = sum(obs.ships[s].cargo_capacity for s in ships)
    paid = _unit_costs(bought)
    aboard = sum(_value(reader, ship, paid, lambda good, cost: True) for ship in ships)
    aboard += sum(_value(reader, ship, paid, _profitable(reader, market)) for ship, market in _feeding(obs))
    return max(0, round(room * price - aboard))


def traders(obs: Any) -> list[str]:
    """The pool's ships that trade now (not those lent out) and the command ship."""
    pool = obs.trade_pool()
    ships = [*(pool.ships if pool is not None else []), obs.command_ship()]
    return [s for s in dict.fromkeys(ships) if s in obs.ships]


def _feeding(obs: Any) -> list[tuple[str, str]]:
    return [(s.ship, s.market) for s in obs.of_kind("supply_plan") if s.ship in obs.ships]


def _unit_costs(bought: list) -> dict[tuple[str, str], float]:
    """(ship, good) -> what it paid per unit, over the window."""
    totals: dict[tuple[str, str], list[int]] = {}
    for e in bought:
        total = totals.setdefault((e.ship, e.good), [0, 0])
        total[0] -= e.amount
        total[1] += e.units
    return {key: paid / units for key, (paid, units) in totals.items()}


def _value(reader: Any, ship: str, paid: dict, counts) -> float:
    """What the bought goods aboard `ship` cost, load by load, for the loads `counts(good, unit cost)` accepts."""
    seen = reader.ship(ship)
    inventory = [] if seen is None else seen.value.cargo.inventory
    return sum(i.units * paid[ship, i.symbol] for i in inventory
               if (ship, i.symbol) in paid and counts(i.symbol, paid[ship, i.symbol]))


def _profitable(reader: Any, market: str):
    """A feeder's load counts only if its maker pays more than the load cost."""
    seen = reader.market(market)
    sells = {g.symbol: g.sellPrice for g in ((seen.market.tradeGoods if seen else None) or [])}
    return lambda good, cost: sells.get(good, 0) > cost
