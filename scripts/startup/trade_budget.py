"""The startup run's trading budget: a full load of every trading ship at the average traded price, for trading and
contracts, with the goods already bought counting towards it."""
from datetime import timedelta
from typing import Any

from runtime.budget import BudgetSpec, ClaimKind, Route, cargo_value

NAME = "trading"
WINDOW = timedelta(hours=3)
TRADERS = ["multi_ship", "contract_plan"]  # the ledger's actor kinds of the pool and the contracts
ROUTES = [Route(kind=ClaimKind.CONTRACT, boost=1.5), Route(kind=ClaimKind.TRADE, compounds=True),
          Route(kind=ClaimKind.FEED, main_first=True, jumps=True)]


def ship_room(rt: Any, obs: Any, cfg: Any) -> Any:
    """Keep the trading budget up to date and return `room(reserve)`: what a ship purchase keeping `reserve` could
    hold."""
    budget, credits = rt.budget, obs.credits
    if cfg is not None:
        spec = trading_budget(obs, rt.cache.reader)
        budget.remove(NAME) if spec is None else budget.define(spec)
    return lambda reserve: budget.room("startup:ship", ClaimKind.SHIP, credits, keep=reserve)


def trading_budget(obs: Any, reader: Any) -> BudgetSpec | None:
    """(Cargo room of the trading ships) x (the average price per unit they paid in the last 3 h; while they bought
    nothing, the average price of the goods sold in the system). None while no price is known at all."""
    traded = [e for e in reader.ledger(obs.now - WINDOW, limit=None)
              if e.kind == "PURCHASE" and e.units and e.good != "FUEL" and e.actor_kind in TRADERS]
    price = -sum(e.amount for e in traded) / sum(e.units for e in traded) if traded else _listed_price(obs, reader)
    if price is None:
        return None
    room = sum(obs.ships[s].cargo_capacity for s in traders(obs))
    spec = BudgetSpec(name=NAME, target=round(room * price), routes=ROUTES, cargo_kinds=TRADERS,
                      profit_cargo_kinds=["supply_plan"])
    feeding = {s.ship: s.market for s in obs.of_kind("supply_plan") if s.ship in obs.ships}
    spec.held = cargo_value(reader, spec, obs.now, [*traders(obs), *feeding], feeding, per_unit=price)
    return spec


def traders(obs: Any) -> list[str]:
    """The pool's ships that trade now (not those lent out) and the command ship."""
    pool = obs.trade_pool()
    ships = [*(pool.ships if pool is not None else []), obs.command_ship()]
    return [s for s in dict.fromkeys(ships) if s in obs.ships]


def _listed_price(obs: Any, reader: Any) -> float | None:
    prices = [p.purchase_price for p in reader.system_prices(obs.system) if p.good != "FUEL"]
    return sum(prices) / len(prices) if prices else None
