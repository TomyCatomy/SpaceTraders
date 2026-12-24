"""The expand script's measured values and decisions, on hand-made looks."""
from datetime import UTC, datetime, timedelta

from scripts.common.api import BuyEntry, ShipInfo, StartOperation, UpdateOperation
from scripts.expand import ExpandConfig, ExpandPhase, ExpandProgress
from scripts.expand.decide import decide, idle_since
from scripts.expand.hq import ExploreView, Operation, ProbeView, SystemView
from scripts.expand.look import Look
from scripts.expand.money import measure

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def look(**kwargs) -> Look:
    defaults = dict(credits=200_000, gate="X1-H-G", gate_complete=True, probe_price=25_000,
                    window={"SELL": (90_000, 90), "PURCHASE": (-30_000, 90), "SHIP_PURCHASE": (-500_000, 9)})
    return Look(NOW, "X1-H", **{**defaults, **kwargs})


def probe(ship: str, system: str = "X1-H", **kwargs) -> ShipInfo:
    return ShipInfo(symbol=ship, role="SATELLITE", frame="FRAME_PROBE", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", **kwargs)


def view(systems: int = 1, step: str = "SETTLED", frontier=()) -> ExploreView:
    return ExploreView(actor_id="e1", frontier=list(frontier),
                       systems=[SystemView(system=f"X1-{n}", claimed_by=f"P{n}", depth=n, reached=True)
                                for n in range(systems)],
                       probes=[ProbeView(ship=f"P{n}", system=f"X1-{n}", role="stay", step=step)
                               for n in range(systems)])


def running(limit: int, **kwargs) -> Look:
    op = Operation(id="e1", kind="explore", status="running", params={"max_systems": limit})
    return look(running=op, operations=[op], view=kwargs.pop("view", view()), **kwargs)


def the(actions, key):
    return next((a for a in actions if a.key == key), None)


def test_money_is_what_the_expansion_budget_holds():
    money = measure(look(room=160_000), CFG)
    assert money.rate == 60_000 and money.budget == 160_000  # ship purchases are not earning's
    assert money.cost == 30_000 and money.affordable == 160_000 // 30_000
    assert measure(look(room=30_000), CFG).affordable == 1
    assert measure(look(reserved=150_000), CFG).affordable == 1  # no budget read: what no claim holds


def test_a_loss_lately_does_not_pause_the_expansion():
    assert measure(look(window={"PURCHASE": (-5_000, 5)}, room=90_000), CFG).affordable == 3


def test_no_system_is_added_that_would_not_pay_back_before_the_reset():
    money = measure(look(reset_at=NOW + timedelta(hours=1)), CFG)
    assert not money.pays and money.affordable == 0


def test_an_old_config_with_the_retired_pause_rules_still_loads():
    assert ExpandConfig.from_dict({"require_earning": True, "reserve_seconds": 60.0}) == CFG


def test_the_cost_of_a_system_follows_the_measured_jumps():
    systems = view(systems=3)  # two systems beyond home took six jumps, at 4,000 each
    money = measure(look(jumps=(-24_000, 6), view=systems), CFG)
    assert money.cost == 25_000 + 3 * 4_000


def test_the_first_probe_is_an_idle_one_else_a_spare_scout_else_bought():
    def command(**kwargs) -> StartOperation:
        return the(decide(look(**kwargs), ExpandProgress(agent="A"), CFG), "start").command
    idle = command(ships=[probe("P1"), probe("P2")], leased={"P1"})
    assert idle.ships == {"probe": ["P2"]} and not idle.take and idle.params["max_depth"] == CFG.max_depth
    scout = command(ships=[probe("P1"), probe("P2")], leased={"P1", "P2"}, scouts=["P1", "P2"])
    assert scout.ships == {"probe": ["P2"]} and scout.take
    bought = command(ships=[probe("P1")], leased={"P1"}, scouts=["P1"])
    assert isinstance(bought.ships["probe"][0], BuyEntry)


def test_without_the_money_nothing_starts_and_the_reason_is_given():
    action = the(decide(look(room=20_000), ExpandProgress(agent="A"), CFG), "start")
    assert action.command is None and "does not cover" in action.text


def test_the_claim_limit_grows_with_the_credits_and_falls_to_what_is_under_way():
    progress = ExpandProgress(agent="A", phase=ExpandPhase.EXPLORE)
    grow = the(decide(running(2), progress, CFG), "cap").command
    assert isinstance(grow, UpdateOperation) and grow.params == {"max_systems": 7}
    assert the(decide(running(7), progress, CFG), "cap") is None
    fall = the(decide(running(6, credits=10_000), progress, CFG), "cap").command
    assert fall.params == {"max_systems": 1}


def test_a_configured_max_systems_caps_the_claim_limit():
    cfg, progress = ExpandConfig(max_systems=3), ExpandProgress(agent="A", phase=ExpandPhase.EXPLORE)
    rich = {"credits": 2_000_000}  # the tolerance (a fifth of what is affordable) must not keep a higher limit
    assert the(decide(running(8, **rich), progress, cfg), "cap").command.params == {"max_systems": 3}
    assert the(decide(running(3, **rich), progress, cfg), "cap") is None
    start = the(decide(look(ships=[probe("P1")], **rich), ExpandProgress(agent="A"), cfg), "start")
    assert start.command.params["max_systems"] == 3


def test_an_exploration_stopped_by_hand_is_not_started_again():
    stopped = look(operations=[Operation(id="e1", kind="explore", status="stopped")], ships=[probe("P1")])
    actions = decide(stopped, ExpandProgress(agent="A", operation_id="e1"), CFG)
    assert all(a.command is None for a in actions) and "stopped by hand" in actions[0].text
    failed = look(operations=[Operation(id="e1", kind="explore", status="failed")], ships=[probe("P1")])
    assert the(decide(failed, ExpandProgress(agent="A", operation_id="e1"), CFG), "start").command is not None


def test_it_is_done_only_after_nothing_was_left_to_do_for_the_settle_time():
    progress = ExpandProgress(agent="A", phase=ExpandPhase.EXPLORE)
    quiet = running(6)
    progress.idle_since = idle_since(quiet, progress)
    assert progress.idle_since == NOW and the(decide(quiet, progress, CFG), "done") is None
    progress.idle_since = NOW - timedelta(seconds=CFG.settle_seconds)
    assert the(decide(quiet, progress, CFG), "done").advance == ExpandPhase.DONE
    assert idle_since(running(1), progress) is None  # no room to see a further system: not done
    assert idle_since(running(6, view=view(step="TRAVELLING")), progress) is None
