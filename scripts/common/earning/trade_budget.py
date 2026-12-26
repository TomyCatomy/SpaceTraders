"""The trading budget: a full load of every trading ship at the average traded price, for trading and contracts, with
the goods already bought counting towards it. HQ keeps the budget and values the goods."""

NAME = "trading"
PRIORITY = 2
FUNDING = 3  # after the fuel budget (10), before the ship fund (2)
TRADERS = ["multi_ship", "contract_plan"]  # the ledger's actor kinds of the pool and the contracts
ROUTES = [{"kind": "CONTRACT", "boost": 1.5}, {"kind": "TRADE", "compounds": True},
          {"kind": "FEED", "main_first": True, "jumps": True}]


def trading_body(room: int, price: float, ships: list[str], feeding: dict[str, str]) -> dict:
    """`room`: the trading ships' cargo room; `feeding`: feeder -> the market its load is for."""
    return {"target": round(room * price), "routes": ROUTES, "cargo_kinds": TRADERS, "priority": PRIORITY,
            "funding": FUNDING,
            "profit_cargo_kinds": ["supply_plan"],
            "cargo": {"ships": ships, "destinations": feeding, "per_unit": price}}
