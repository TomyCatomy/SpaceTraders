"""The startup script end to end on a small FakeServer world: register, contracts, probes, the trade pool, the
extraction fleet and operation, the gate (the end); the command ship's choice; and resuming after a kill."""
import os

import pytest
from support.startup import AGENT, GATE, hooks, options, world
from support.startup_kill import killed_when, shuttles, trade_pools

from runtime.budget import Budget
from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.progress import load_progress

ORDER = ["BOOT", "PROBES", "PLAN", "TRADE", "trade_pool_started", "trade_ships_ready", "FLEET", "replan:FLEET",
         "EXTRACTION", "GATE", "gate_complete", "DONE"]
# Reached by the background extraction: when, against the phases, depends on the surveys and on where a run resumed.
BACKGROUND = ("surveys_done", "replan:EXTRACTION", "extraction_started", "mining_started")
FLEET = {"FRAME_FRIGATE": 1, "FRAME_PROBE": 4, "MOUNT_MINING_LASER_I": 2, "MOUNT_SURVEYOR_I": 1,
         "MOUNT_GAS_SIPHON_I": 3, "FRAME_SHUTTLE": 6}
# ... 5 trade shuttles + 1 shuttle bought for the extraction (its transport)


def _phases(progress) -> list[str]:
    return [m for m in sorted(progress.milestones, key=progress.milestones.get) if m not in BACKGROUND]


def _types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


async def test_a_new_agent_runs_to_a_complete_gate(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and progress.finished_at is not None
    fuel = Budget(store.engine, server.clock).specs["fuel"]
    assert fuel.target == sum(run.config.fuel_per_probe if s.frame == "FRAME_PROBE" else run.config.fuel_per_ship
                              for s in server.ships.values())
    assert any(d.key.startswith("buy:") and "a new operation" in d.text and d.ok for d in progress.decisions)  # TRADE
    pool = next(o for o in store.load() if o.kind == "multi_ship" and o.template.kind == "trade")
    labelled = {i for i, r in next(s for s in store.load() if s.kind == "dispatcher").operations.items()
                if "startup" in r.labels}
    assert pool.actor_id in labelled  # the operations carry the label
    assert {s.actor_id for s in store.load() if s.kind in ("extraction", "build_gate")} <= labelled
    assert not any(d.key.startswith(("extraction:pool", "refill:")) for d in progress.decisions)  # pool untouched
    assert progress.command_mode == "contract"  # contracts pay far more than trading here
    assert _phases(progress) == ORDER and set(BACKGROUND) <= set(progress.milestones)
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert _types(server) == FLEET
    assert sorted(s.kind for s in store.load() if s.kind in ("extraction", "build_gate")) == ["build_gate",
                                                                                         "extraction"]
    assert server.registered == [AGENT] and server.account_tokens == ["account-token"]
    token = run.token_file.read_text().strip()
    assert token == f"token-{AGENT}" and os.stat(run.token_file).st_mode & 0o777 == 0o600
    assert token not in run.report.read_text() and token not in run.report.with_suffix(".md").read_text()
    assert load_progress(run.report).phase is Phase.DONE and not [d for d in progress.decisions if d.ok is False]


async def _killed(condition, run, server, store) -> None:
    await killed_when(condition, run_startup, run, hooks(server, store), server)


async def test_a_run_killed_twice_resumes_from_its_database_and_report(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed(lambda: len(server.ships) >= 10, run, server, store)  # mid-FLEET: drones being bought
    await _killed(lambda: any(x.kind == "build_gate" for x in store.load()), run, server, store)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and progress.runs == 3 and server.registered == [AGENT]
    assert _phases(progress) == ORDER
    assert progress.milestones["EXTRACTION"] <= progress.milestones["extraction_started"]
    assert _types(server) == FLEET  # nothing bought twice
    assert [s.kind for s in store.load() if s.kind == "extraction"] == ["extraction"]
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1  # (it may still wind its buyers down)


# Killed early; tests/test_startup_resume.py covers the later points (with more asserts).
KILL_POINTS = {
    "right after registering": lambda s: len(s.calls) >= 3,
    "after the first probes": lambda s: len(s.ships) >= 4,
}


@pytest.mark.parametrize("point", KILL_POINTS)
async def test_a_run_killed_early_ends_with_the_same_fleet(tmp_path, point):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed(lambda: KILL_POINTS[point](server), run, server, store)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    assert server.registered == [AGENT] and len([s for s in store.load() if s.kind == "extraction"]) == 1


async def test_a_run_killed_in_the_trade_phase_resumes_with_one_pool_and_buys_only_what_is_missing(tmp_path):
    server, store = world(routes=True), StateStore.in_memory()
    run = options(tmp_path)
    await _killed(lambda: shuttles(server) >= 3 and trade_pools(store), run, server, store)
    saved = load_progress(run.report)
    assert saved.phase is Phase.TRADE and "trade_pool_started" in saved.milestones
    assert len(trade_pools(store)[0].ships) >= 2
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    assert len(trade_pools(store)) == 1


def _went_trading(run) -> bool:
    decisions = load_progress(run.report).decisions if run.report.exists() else []
    return any(d.key == "command" and "trade" in d.text for d in decisions)


def _no_contract_rule(store) -> bool:
    dispatchers = [s for s in store.load() if s.kind == "dispatcher"]
    return bool(dispatchers) and "contract" not in [r.job for r in dispatchers[0].policy.rules]


async def test_the_command_ship_trades_in_the_pool_when_contracts_pay_little(tmp_path):
    server, store = world(routes=True, pay=1, accepted=1, offers=60), StateStore.in_memory()
    # Contracts lose money, so nothing refills: 50,000 held for fuel would leave less than a shuttle costs here.
    run = options(tmp_path, contract_dwell=0.0, fuel_per_ship=500)
    await _killed(lambda: _went_trading(run) and _no_contract_rule(store), run, server, store)
    saved = load_progress(run.report)
    assert saved.command_mode == "trade"
    went = [d for d in saved.decisions if d.key == "command" and "trade" in d.text]
    assert went and "contracts" in went[0].text and "trading" in went[0].text and went[0].ok is None
    dispatcher = next(s for s in store.load() if s.kind == "dispatcher")
    assert "contract" not in [r.job for r in dispatcher.policy.rules]  # the command ship is not given another contract
    summary = run.report.with_suffix(".md").read_text()
    assert "Command ship: **trade**" in summary and "| trade_pool_started |" in summary


async def test_the_command_ship_stays_with_contracts_when_they_pay_well(tmp_path):
    server, store = world(routes=True), StateStore.in_memory()
    run = options(tmp_path)
    await _killed(lambda: shuttles(server) >= 5 and trade_pools(store), run, server, store)
    saved = load_progress(run.report)
    assert saved.command_mode == "contract" and not [d for d in saved.decisions if d.key == "command"]
    assert all(f"{AGENT}-1" not in p.ships for p in trade_pools(store))
    assert any(c.fulfilled for c in server.contracts.values())


async def test_pool_ships_the_extraction_takes_on_purpose_are_not_bought_again(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path, pool_transports=1)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and _types(server)["FRAME_SHUTTLE"] == 5  # the pool's 5, no refill purchase
    assert len(progress.pool_target_cut) == 1 and not any(d.key.startswith("refill:") for d in progress.decisions)
    pool = next(p for p in store.load() if p.kind == "multi_ship" and p.template.kind == "trade" and not p.finished)
    assert len(pool.ships) + len(pool.lent) == 4  # the extraction's transport left it for good
