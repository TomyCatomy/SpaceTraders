"""New systems are not claimed while read ones wait for ships, nor shortly before the reset."""
from datetime import timedelta

from support.expand_ships import CFG, NOW, ship

from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.claims import UNCAPPED, claim_limit, paused
from scripts.expand.decide import decide
from scripts.expand.hq import ExploreView, Operation, SystemView
from scripts.expand.look import Look
from scripts.expand.markets.demand import note_demand
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import Found


def exploring(limit: int = UNCAPPED) -> Look:
    systems = [SystemView(system=s, claimed_by="P", depth=1, reached=True) for s in ("X1-A", "X1-B", "X1-C")]
    view = ExploreView(actor_id="e", systems=systems, probes=[], frontier=["X1-D"])
    op = Operation(id="e", kind="explore", status="running", params={"max_systems": limit})
    return Look(NOW, "X1-H", 0, gate_complete=True, running=op, view=view)


def progress(backlog=None, idle=0, hours=100.0) -> ExpandProgress:
    return ExpandProgress(agent="A", backlog=backlog, idle_traders=idle, reset_at=NOW + timedelta(hours=hours))


def limits(look: Look, state: ExpandProgress, cfg: ExpandConfig = CFG) -> list[int]:
    return [a.command.params["max_systems"] for a in decide(look, state, cfg)
            if a.command and "max_systems" in getattr(a.command, "params", {})]


def test_claims_pause_at_the_claimed_count_once_the_backlog_outgrows_the_idle_traders():
    assert limits(exploring(), progress(backlog=14, idle=10)) == []
    assert limits(exploring(), progress(backlog=15, idle=10)) == [3]
    assert limits(exploring(3), progress(backlog=15, idle=10)) == []  # held, not patched again
    assert limits(exploring(3), progress(backlog=14, idle=10)) == [UNCAPPED]


def test_claims_pause_near_the_reset_and_can_always_be_left_on():
    assert claim_limit(exploring(), progress(hours=12), CFG) == 3
    assert claim_limit(exploring(), progress(hours=13), CFG) == UNCAPPED
    assert paused(exploring(), progress(backlog=99, hours=1), ExpandConfig(pause_claims=False)) is None


def test_backlog_and_idle_traders():
    systems = {"X1-A": SystemTrade("X1-A", quote=100_000), "X1-B": SystemTrade("X1-B", quote=99_000),
               "X1-C": SystemTrade("X1-C", quote=500_000, spare=["T-1", "T-2"]),
               "X1-D": SystemTrade("X1-D", quote=500_000), "X1-E": SystemTrade("X1-E", quote=500_000, coming=1)}
    look = Look(NOW, "X1-H", 0, ships=[ship("T-1", "X1-C"), ship("T-2", "X1-C"), ship("T-3", "X1-C")], held={"T-3"})
    state = ExpandProgress(agent="A", systems={s: Found(depth=1, read=s != "X1-D") for s in systems})
    note_demand(Markets(look, systems), state, CFG, {"T-1"})
    assert (state.backlog, state.idle_traders, state.waiting) == (1, 1, ["X1-A"])
