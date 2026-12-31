"""New systems are claimed freely until the first freighter, then only while trading has dropped from its best window,
and never shortly before the reset."""
from datetime import timedelta
from types import SimpleNamespace

from support.expand_ships import CFG, NOW, ship

from runtime.trades.lots import TRADE_SOURCES
from scripts.common.haul.record import Haul, State, save
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.claim_check import check_claims
from scripts.expand.claims import UNCAPPED, claim_limit, paused
from scripts.expand.decide import decide
from scripts.expand.hq import ExploreView, Operation, SystemView
from scripts.expand.look import Look
from scripts.expand.markets.demand import note_demand
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.progress import ClaimCheck, Found

HOUR = timedelta(hours=1)


def exploring(limit: int = UNCAPPED, now=NOW) -> Look:
    systems = [SystemView(system=s, claimed_by="P", depth=1, reached=True) for s in ("X1-A", "X1-B", "X1-C")]
    view = ExploreView(actor_id="e", systems=systems, probes=[], frontier=["X1-D"])
    op = Operation(id="e", kind="explore", status="running", params={"max_systems": limit})
    return Look(now, "X1-H", 0, gate_complete=True, running=op, view=view)


def progress(claim=False, freighter=True, hours=100.0) -> ExpandProgress:
    state = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=hours),
                           claim_check=ClaimCheck(at=NOW, profit=90, peak=100, claim=claim))
    state.growth.freighter_at = NOW if freighter else None
    return state


def limits(look: Look, state: ExpandProgress, cfg: ExpandConfig = CFG) -> list[int]:
    return [a.command.params["max_systems"] for a in decide(look, state, cfg)
            if a.command and "max_systems" in getattr(a.command, "params", {})]


def test_claims_pause_at_the_claimed_count_unless_trading_dropped():
    assert limits(exploring(), progress()) == [3]
    assert limits(exploring(3), progress()) == []  # held, not patched again
    assert limits(exploring(3), progress(claim=True)) == [UNCAPPED]
    assert limits(exploring(3), progress(freighter=False)) == [UNCAPPED]  # until the first freighter


def test_the_explore_mode_does_not_lift_the_pause():
    state = progress()
    state.growth.mode = "explore"
    assert claim_limit(exploring(), state, CFG) == 3


def test_claims_pause_near_the_reset_and_while_halted_and_can_always_be_left_on():
    assert claim_limit(exploring(), progress(claim=True, hours=12), CFG) == 3
    assert claim_limit(exploring(), progress(claim=True, hours=13), CFG) == UNCAPPED
    halted = progress(claim=True, freighter=False)
    halted.growth.mode = "halt"
    assert claim_limit(exploring(), halted, CFG) == 3
    assert paused(exploring(), progress(hours=1), ExpandConfig(pause_claims=False)) is None


class History:
    """HQ's trade log and ledger: completed pool trades as (hours from NOW, net)."""

    def __init__(self, *trades):
        self.trades = [(NOW + h * HOUR, net) for h, net in trades]

    async def trade_net(self, since):
        return sum(net for at, net in self.trades if at >= since)

    async def ledger_groups(self, *group):
        return [SimpleNamespace(keys={"kind": "SELL"}, first_at=min(at for at, _ in self.trades))]


def hauls(tmp_path, *found):
    path = tmp_path / "haul.json"
    done = [Haul(ship="F", buy="a", sell="b", goods=["X"], expected=0, actual=net, requests=1,
                 started_at=NOW + h * HOUR, finished_at=NOW + h * HOUR) for h, net in found]
    save(State(started_at=NOW, hauls=done), path, NOW)
    return path


async def judged(hq, path, state, hours=0.0) -> ClaimCheck:
    await check_claims(hq, exploring(now=NOW + hours * HOUR), state, CFG, path)
    return state.claim_check


async def test_the_first_look_seeds_the_peak_from_the_history_of_trades_and_hauls(tmp_path):
    hq = History((-9.5, 100), (-5.5, 600), (-0.5, 200))
    path = hauls(tmp_path, (-5.4, 400), (-0.4, 300))
    found = await judged(hq, path, ExpandProgress(agent="A"))
    assert (found.profit, found.peak, found.claim) == (500, 1000, True)


async def test_it_claims_at_40_percent_below_the_peak_and_not_above(tmp_path):
    path = hauls(tmp_path)
    at_60 = await judged(History((-5.5, 1000), (-0.5, 600)), path, ExpandProgress(agent="A"))
    assert at_60.claim
    above = await judged(History((-5.5, 1000), (-0.5, 601)), path, ExpandProgress(agent="A"))
    assert not above.claim
    assert not (await judged(History((-0.5, -5)), path, ExpandProgress(agent="A"))).claim  # no profit to drop from


async def test_the_verdict_holds_an_hour_and_the_peak_survives_a_restart(tmp_path, caplog):
    caplog.set_level("INFO", "expand")
    hq, path, state = History((-0.5, 1000)), hauls(tmp_path), ExpandProgress(agent="A")
    assert not (await judged(hq, path, state)).claim
    assert (await judged(hq, path, state, 0.9)).at == NOW  # not yet due
    state = ExpandProgress.model_validate_json(state.model_dump_json())
    found = await judged(History((2.0, 100)), path, state, 2.5)  # a restart: nothing older is read again
    assert (found.profit, found.peak, found.claim) == (100, 1000, True)
    assert len([r for r in caplog.records if r.message.startswith("claims:")]) == 2
    assert "made 100, the best such window 1,000: claim" in caplog.records[-1].message


def test_the_trade_log_leaves_haul_purchases_out():
    assert "acquire_buy" not in TRADE_SOURCES  # else a haul would count in the log and in the hauling record


def test_backlog_and_idle_traders():
    systems = {"X1-A": SystemTrade("X1-A", quote=100_000), "X1-B": SystemTrade("X1-B", quote=99_000),
               "X1-C": SystemTrade("X1-C", quote=500_000, spare=["T-1", "T-2"]),
               "X1-D": SystemTrade("X1-D", quote=500_000), "X1-E": SystemTrade("X1-E", quote=500_000, coming=1)}
    look = Look(NOW, "X1-H", 0, ships=[ship("T-1", "X1-C"), ship("T-2", "X1-C"), ship("T-3", "X1-C")], held={"T-3"})
    state = ExpandProgress(agent="A", systems={s: Found(depth=1, read=s != "X1-D") for s in systems})
    note_demand(Markets(look, systems), state, CFG, {"T-1"})
    assert (state.backlog, state.idle_traders, state.waiting) == (1, 1, ["X1-A"])
