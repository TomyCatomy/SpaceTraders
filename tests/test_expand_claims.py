"""New systems are claimed freely until the first freighter, then only in the explore mode (the one that buys no
freighter), and never shortly before the reset."""
import json
from datetime import timedelta

from support.expand_ships import CFG, NOW, ship

from runtime.trades.lots import TRADE_SOURCES
from scripts.common.progress import load_record
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.claims import UNCAPPED, claim_limit, paused
from scripts.expand.decide import decide
from scripts.expand.growth.verdict import BUY, EXPLORE, HALT
from scripts.expand.hq import ExploreView, Operation, SystemView
from scripts.expand.look import Look
from scripts.expand.markets.demand import note_demand
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import Found
from scripts.expand.tier_settings import Settings


def exploring(limit: int = UNCAPPED, now=NOW) -> Look:
    systems = [SystemView(system=s, claimed_by="P", depth=1, reached=True) for s in ("X1-A", "X1-B", "X1-C")]
    view = ExploreView(actor_id="e", systems=systems, probes=[], frontier=["X1-D"])
    op = Operation(id="e", kind="explore", status="running", params={"max_systems": limit})
    return Look(now, "X1-H", 0, gate_complete=True, running=op, view=view)


def progress(mode=BUY, freighter=True, hours=100.0) -> ExpandProgress:
    state = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=hours))
    state.growth.freighter_at = NOW if freighter else None
    state.growth.mode = mode
    return state


def limits(look: Look, state: ExpandProgress, cfg: ExpandConfig = CFG) -> list[int]:
    return [a.command.params["max_systems"] for a in decide(look, state, cfg)
            if a.command and "max_systems" in getattr(a.command, "params", {})]


def test_claims_pause_at_the_claimed_count_unless_the_mode_is_explore():
    assert limits(exploring(), progress()) == [3]
    assert limits(exploring(3), progress()) == []  # held, not patched again
    assert limits(exploring(3), progress(EXPLORE)) == [UNCAPPED]
    assert limits(exploring(3), progress(freighter=False)) == [UNCAPPED]  # until the first freighter


def test_the_reason_says_how_far_the_freighters_are_from_their_best():
    state = progress()
    assert "whole window" in paused(exploring(), state, CFG)  # not measured yet: as not dropped
    state.growth.covered, state.growth.rate, state.growth.peak = CFG.profit_window, 900.0, 1000.0
    assert paused(exploring(), state, CFG) == "a freighter makes 900/h, not 15% below its best 1,000/h"


def test_claims_pause_near_the_reset_and_while_halted_and_can_always_be_left_on():
    assert claim_limit(exploring(), progress(EXPLORE, hours=12), CFG) == 3
    assert claim_limit(exploring(), progress(EXPLORE, hours=13), CFG) == UNCAPPED
    assert claim_limit(exploring(), progress(HALT, freighter=False), CFG) == 3
    assert paused(exploring(), progress(hours=1), ExpandConfig(pause_claims=False)) is None


def test_a_record_and_a_settings_file_of_the_removed_claim_measure_still_load(tmp_path):
    old = ExpandProgress(agent="A", freighter_fund=7).model_dump(mode="json")
    old["claim_check"] = {"at": NOW.isoformat(), "profit": 90, "peak": 100, "claim": True}
    old["growth"] |= {"mode": "explore", "peak": 5.0}
    (tmp_path / "expand.json").write_text(json.dumps(old))
    found = load_record(ExpandProgress, tmp_path / "expand.json")
    assert (found.freighter_fund, found.growth.mode, found.growth.peak) == (7, EXPLORE, 5.0)
    (tmp_path / "tiers.json").write_text(json.dumps(
        {"claim_drop": 0.3, "claim_window": 60, "claim_interval": 60, "claim_spare": 2, "slow_age": 20_000}))
    settings = Settings({}, tmp_path / "tiers.json")
    assert settings.read().slow_age == 20_000 and settings.claims == {"claim_spare": 2}
    assert ExpandConfig.from_dict({"claim_drop": 0.3, "claim_window": 60, "claim_interval": 60}) == ExpandConfig()


def test_the_trade_log_leaves_haul_purchases_out():
    assert "acquire_buy" not in TRADE_SOURCES  # else a haul would count in the log and in the top-up's earnings


def test_backlog_and_idle_traders():
    systems = {"X1-A": SystemTrade("X1-A", quote=100_000), "X1-B": SystemTrade("X1-B", quote=99_000),
               "X1-C": SystemTrade("X1-C", quote=500_000, spare=["T-1", "T-2"]),
               "X1-D": SystemTrade("X1-D", quote=500_000), "X1-E": SystemTrade("X1-E", quote=500_000, coming=1)}
    look = Look(NOW, "X1-H", 0, ships=[ship("T-1", "X1-C"), ship("T-2", "X1-C"), ship("T-3", "X1-C")], held={"T-3"})
    state = ExpandProgress(agent="A", systems={s: Found(depth=1, read=s != "X1-D") for s in systems})
    note_demand(Markets(look, systems), state, CFG, {"T-1"})
    assert (state.backlog, state.idle_traders, state.waiting) == (1, 1, ["X1-A"])
