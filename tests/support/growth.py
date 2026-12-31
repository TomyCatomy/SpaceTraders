"""A stand-in HQ and looks for the investment rules' tests."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.common.api import BudgetState, ShipInfo
from scripts.common.haul.record import Haul, State
from scripts.common.progress import save_record
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.look import Look
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def route(system: str, profit: int):
    plan = SimpleNamespace(good=system, buy_market=f"{system}-BUY", sell_market=f"{system}-SELL", units=490,
                           buy_volume=490, sell_volume=490, cost=100_000, revenue=100_000 + profit, fuel_cost=0)
    return SimpleNamespace(plan=plan, cycle_seconds=600.0, credits_per_hour=profit * 6)


def group(net: int = 0, units: int = 0, **keys):
    return SimpleNamespace(keys=keys, net=net, units=units)


def _at(drop_id: str) -> datetime:
    return datetime.fromisoformat(drop_id.removeprefix("extra:").removeprefix("floor:"))


class Hq:
    """The reads the investment rules make; `gates`: system -> the systems its gate leads to."""

    def __init__(self, room: int = 50_000_000, price: int = 4_000_000, profits=None, gates=None):
        self.room, self.price = room, price
        self.profits = profits or {"X1-H": 50_000, "X1-A": 200_000}
        self.gates = gates or {"X1-H": ["X1-A"], "X1-A": ["X1-H"]}
        self.groups, self.rounds, self.waits, self.ops, self.rules = [], [], {}, {}, []
        self.ordered, self.removed, self.yards = set(), [], {}
        self.traded, self.trade_windows, self.contracts = 0, [], []
        self.budgets_set, self.drops, self.balances, self.share, self.observed = {}, [], {}, 0.0, []
        self.sellers, self.finished_orders = {}, []

    async def ship_orders(self):
        return self.finished_orders

    async def set_budget(self, name, body):
        self.budgets_set[name] = body
        self.balances.setdefault(name, BudgetState(name=name, balance=body.get("target")))
        self.balances[name] = self.balances[name].model_copy(update={"target": body.get("target", 0)})

    async def budgets(self):
        return list(self.balances.values())

    async def drop_cash(self, name, amount, drop_id):
        self.drops.append((name, amount, drop_id))
        old = self.balances[name]
        self.balances[name] = old.model_copy(update={"drop": old.drop + amount,
                                                     "dropped_at": _at(drop_id)})

    async def request_share(self, minutes):
        return self.share

    async def ship_type_prices(self, ship_type):
        sellers = self.sellers or {None: self.price}
        return [SimpleNamespace(purchase_price=p, shipyard=y) for y, p in sellers.items() if p]

    async def intra_routes(self, system, speed, cargo, fuel, max_age):
        return [route(system, self.profits[system])] if system in self.profits else []

    async def connections(self, system):
        return [f"{s}-GATE" for s in self.gates.get(system, [])]

    async def budget_room(self, key, kind):
        return self.room

    async def ordered_types(self):
        return self.ordered

    async def ledger_groups(self, *group_by, since=None):
        return self.groups

    async def source_waits(self, minutes):
        return self.waits

    async def trade_rounds(self, operation_id, since):
        return self.rounds

    async def operations_of(self, kind, finished=False):
        return self.ops.get(kind, [])

    async def observation(self):
        return SimpleNamespace(policy={"rules": self.rules, "rescan_seconds": 600}, actors=self.observed)

    async def remove_budget(self, name):
        self.removed.append(name)
        self.balances.pop(name, None)

    async def trade_net(self, since):
        self.trade_windows.append(since)
        return self.traded

    async def contract_outcomes(self):
        return self.contracts

    async def shipyards(self, system):
        types = self.yards.get(system, {})
        return [SimpleNamespace(symbol=w, shipyard=SimpleNamespace(shipTypes=[SimpleNamespace(type=t) for t in ts]))
                for w, ts in types.items()]


def ship(name: str, cargo: int = 490, system: str = "X1-H", role: str = "HAULER", **fields) -> ShipInfo:
    defaults = {"frame": "FRAME", "waypoint": f"{system}-M", "nav_status": "DOCKED", "fuel_capacity": 400}
    return ShipInfo(symbol=name, role=role, system=system, cargo_capacity=cargo, **{**defaults, **fields})


def freighter_fleet(count: int) -> list[ShipInfo]:
    return [ship(f"F{i}") for i in range(count)]


def look(*ships: ShipInfo, at: datetime = NOW, credits: int = 90_000_000, running=(), leased=()) -> Look:
    return Look(at, "X1-H", credits, ships=list(ships), running_kinds=set(running), leased=set(leased),
                jump_price=5_000, gate_complete=True)


def progress(**fields) -> ExpandProgress:
    markets = {"X1-A": SystemMarket(quote=500_000), "X1-H": SystemMarket(quote=100_000)}
    return ExpandProgress(agent="A", markets=markets, systems={"X1-A": {"depth": 1}}, **fields)


def hauls(path, *entries: tuple[str, float, int]):
    """A hauler's record: (ship, minutes before NOW + 0, profit) per finished haul."""
    done = [Haul(ship=s, buy="B", sell="S", goods=["G"], expected=0, actual=profit, requests=1,
                 started_at=NOW - timedelta(minutes=ago + 10), finished_at=NOW - timedelta(minutes=ago))
            for s, ago, profit in entries]
    save_record(State(started_at=NOW, hauls=done), path)
    return path


def station_trip(ship: str, dest: str):
    """A delivery trip under way, as `GET /observation` shows it."""
    return SimpleNamespace(kind="station", ship=ship, dest=dest)
