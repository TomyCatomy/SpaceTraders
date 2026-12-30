"""Only a cargo ship on its way keeps other traders from jumping (probe orders do not), and a pool member that sold
nothing for half an hour is released, its system getting none in its place."""
from datetime import timedelta
from types import SimpleNamespace

from support.expand_ships import CFG, NOW, ship

from scripts.expand import ExpandProgress
from scripts.expand.hq import Operation
from scripts.expand.look import Look
from scripts.expand.markets.busy import busy
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.pools import manage, target
from scripts.expand.markets.stale import release_idle, sellers
from scripts.expand.progress import SystemMarket


class Hq:
    def __init__(self, holds=(), types=()):
        self.holds, self.types = list(holds), set(types)

    async def incoming_holds(self):
        return self.holds

    async def ordered_types(self):
        return self.types

    async def ledger_groups(self, *group, since):
        assert group == ("ship", "kind") and since == NOW - timedelta(seconds=1800)
        return [SimpleNamespace(keys={"ship": "T-1", "kind": "SELL"}),
                SimpleNamespace(keys={"ship": "T-2", "kind": "BUY"})]


def look(**kwargs) -> Look:
    return Look(NOW, "X1-H", 0, **kwargs)


def pool(*ships: str, status: str = "running") -> Operation:
    return Operation(id="p", kind="trade", status=status, ships=[{"ship": s, "role": "ship"} for s in ships])


async def test_probes_on_their_way_hold_no_trader():
    ordering = look(incoming=2, running_kinds={"buy_ships"})
    assert await busy(Hq([0, 0], ["SHIP_PROBE"]), ordering, [pool("T-1")]) is None


async def test_a_cargo_ship_on_its_way_does():
    assert await busy(Hq([0, 40]), look(incoming=2), [])
    assert await busy(Hq(types=["SHIP_PROBE", "SHIP_LIGHT_SHUTTLE"]), look(running_kinds={"buy_ships"}), [])
    assert await busy(Hq(), look(), [pool("T-1", status="starting")])


def stale(joined_ago: float, sold: set[str], cargo: int = 0, pool_ships=("T-1", "T-2")):
    trade = SystemTrade("X1-A", quote=200_000, pool=pool(*pool_ships))
    ships = [ship("T-1", "X1-A"), ship("T-2", "X1-A", cargo=cargo)]
    progress = ExpandProgress(agent="A", joined={s: NOW - timedelta(seconds=joined_ago) for s in pool_ships})
    markets = Markets(look(ships=ships), {"X1-A": trade})
    return release_idle(markets, progress, CFG, sold), trade, progress, markets


async def test_who_sold_lately():
    assert await sellers(Hq(), NOW, 1800) == {"T-1"}


def test_a_member_without_a_sale_leaves_and_its_system_gets_none_in_its_place():
    [action], trade, progress, markets = stale(1800, {"T-1"})
    assert action.command.ships == ["T-2"] and action.command.release
    progress.markets["X1-A"] = SystemMarket(size=2)
    assert trade.dry and list(progress.dried) == ["X1-A"]
    trade.spare = ["T-3"]
    assert manage(markets, progress, CFG) == []  # this tick the pool has its change
    trade.released, trade.pool = False, pool("T-1")
    assert target(trade, progress.markets["X1-A"]) == 1 and manage(markets, progress, CFG) == []


def test_a_system_left_with_no_trader_still_takes_one():
    _, trade, progress, markets = stale(1800, {"T-9"})
    progress.markets["X1-A"] = SystemMarket(size=3)
    trade.released, trade.pool, trade.spare = False, None, ["T-1", "T-2"]
    [action] = manage(markets, progress, CFG)
    assert trade.dry and action.command.ships == {"ship": ["T-1"]}


def test_new_members_loaded_ones_and_a_quiet_ledger_release_nothing():
    assert stale(1799, {"T-1"})[0] == []
    assert stale(1800, {"T-1"}, cargo=5)[0] == []
    assert stale(1800, set())[0] == []


def test_the_block_ends():
    _, trade, progress, markets = stale(0, {"T-1"})
    progress.dried = {"X1-A": NOW - timedelta(seconds=CFG.idle_block_seconds)}
    release_idle(markets, progress, CFG, {"T-1"})
    assert not trade.dry and progress.dried == {}
