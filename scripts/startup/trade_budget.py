"""The startup run's trading budget: a full load of every trading ship at the average traded price, for trading and
contracts, with the goods already bought counting towards it. HQ keeps the budget and values the goods."""
from typing import Any

from scripts.startup.api import HqClient

NAME = "trading"
FUNDING = PRIORITY = 2  # after the fuel budget (10), before the ship fund (1)
TRADERS = ["multi_ship", "contract_plan"]  # the ledger's actor kinds of the pool and the contracts
ROUTES = [{"kind": "CONTRACT", "boost": 1.5}, {"kind": "TRADE", "compounds": True},
          {"kind": "FEED", "main_first": True, "jumps": True}]


async def ship_room(hq: HqClient, obs: Any, cfg: Any) -> Any:
    """Keep the trading budget up to date and return `room()`: what a ship purchase could hold."""
    if cfg is not None:
        body = trading_budget(obs, await hq.unit_price(obs.system, TRADERS))
        await (hq.remove_budget(NAME) if body is None else hq.set_budget(NAME, body))
    room = await hq.budget_room("startup:ship", "SHIP")
    return lambda: room


def trading_budget(obs: Any, price: float | None) -> dict | None:
    """The budget's body: (cargo room of the trading ships) x `price` (HQ's /budget/unit-price), less the goods aboard
    them and the feeders' loads that sell at a profit. None while no price is known at all."""
    if price is None:
        return None
    room = sum(obs.ships[s].cargo_capacity for s in traders(obs))
    feeding = {s.ship: s.market for s in obs.of_kind("supply_plan") if s.ship in obs.ships}
    return {"target": round(room * price), "routes": ROUTES, "cargo_kinds": TRADERS, "priority": PRIORITY,
            "funding": FUNDING,
            "profit_cargo_kinds": ["supply_plan"],
            "cargo": {"ships": traders(obs), "destinations": feeding, "per_unit": price}}


def traders(obs: Any) -> list[str]:
    """The pool's ships that trade now (not those lent out) and the command ship."""
    pool = obs.trade_pool()
    ships = [*(pool.ships if pool is not None else []), obs.command_ship()]
    return [s for s in dict.fromkeys(ships) if s in obs.ships]
