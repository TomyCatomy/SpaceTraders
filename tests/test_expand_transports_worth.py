"""Expand's measured rule: a spare ship hauls while that beats its trading, and one goes back to a short pool."""
from datetime import timedelta

from support.startup_obs import NOW, observation

from actors.extraction import ExtractionState, SiteSpec
from scripts.common.api import AddMembers, RemoveMembers
from scripts.common.earning.haul import Haul
from scripts.common.earning.sizing import Sizing
from scripts.expand import ExpandConfig
from scripts.expand.hq import Member, Operation
from scripts.expand.look import Look
from scripts.expand.markets.look import Markets, SystemTrade
from scripts.expand.markets.transports import Extraction, transports
from scripts.expand.progress import ExpandProgress, SystemMarket

GAS = "X1-TEST-GAS"


def decided(haul: Haul, spare=(), members=("A-3",), size=1, marginal=10_000.0, attempts=None):
    op = ExtractionState(sites=[SiteSpec(waypoint=GAS, mode="SIPHON", extractors=["A-8"])], transports=["A-6", "A-7"])
    obs = observation("FPHHHHHH", running=[op])
    look = Look(NOW, "X1-TEST", 0, ships=list(obs.ships.values()))
    pool = Operation(id="p", kind="trade", status="running", ships=[Member(ship=s, role="ship") for s in members])
    sizing = Sizing((1e5, marginal), 1, 1, 0.5, 1e4, 0.5, 1, 20)
    trade = SystemTrade("X1-TEST", pool=pool, spare=list(spare), sizing=sizing)
    progress = ExpandProgress(agent="A", markets={"X1-TEST": SystemMarket(size=size)}, attempts=attempts or {})
    return transports(Extraction(obs.running[0], haul), Markets(look, {"X1-TEST": trade}), progress, ExpandConfig())


WORTH = Haul(dumped=200, hauled=80, margin=300, throughput=80, fuel=0, ships=2, impact=0.5)
IDLE = Haul(dumped=0, hauled=80, margin=300, throughput=80, fuel=0, ships=2, impact=0.5)


def test_a_spare_ship_joins_while_hauling_beats_its_trading_one_per_window():
    [action] = decided(WORTH, spare=["A-4"])
    assert isinstance(action.command, AddMembers) and action.command.ships == ["A-4"]
    assert decided(WORTH, spare=["A-4"], marginal=1e6) == []
    assert decided(WORTH, spare=["A-4"], attempts={"transports": NOW - timedelta(seconds=700)}) == []


def test_a_transport_leaves_only_while_the_pool_is_short_and_pays_more():
    [action] = decided(IDLE, size=2)
    assert isinstance(action.command, RemoveMembers) and action.command.release
    assert decided(IDLE, size=1) == []  # the pool is not short
    assert decided(IDLE, size=2, spare=["A-4"]) == []  # the pool takes the spare first
