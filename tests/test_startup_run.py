"""The startup script end to end on a small FakeServer world: register, contracts, probes, the trade pool, the
extraction fleet and operation, the gate, the target; the command ship's choice; and resuming after a kill."""
import asyncio
import os

import pytest
from support.startup import AGENT, GATE, hooks, options, world

from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.progress import load_progress

ORDER = ["BOOT", "PROBES", "TRADE", "trade_pool_started", "trade_ships_ready", "FLEET", "EXTRACTION",
         "extraction_started", "GATE", "gate_complete", "EARN", "target_reached", "DONE"]
FLEET = {"FRAME_FRIGATE": 1, "FRAME_PROBE": 3, "MOUNT_MINING_LASER_I": 2, "MOUNT_SURVEYOR_I": 1,
         "MOUNT_GAS_SIPHON_I": 1, "FRAME_SHUTTLE": 8}
# ... 5 trade shuttles (one goes to the extraction, and one is bought to refill the pool) + 2 stores


def _types(server) -> dict[str, int]:
    out: dict[str, int] = {}
    for ship in server.ships.values():
        key = ship.frame if not ship.mounts else ship.mounts[0]
        out[key] = out.get(key, 0) + 1
    return out


async def test_a_new_agent_runs_to_a_complete_gate_and_the_target(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path, target_credits=600_000)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and server.credits >= 600_000
    assert any(d.key.startswith("buy:") and "a new operation" in d.text and d.ok for d in progress.decisions)  # TRADE
    pool = next(o for o in store.load() if o.kind == "multi_ship" and o.template.kind == "trade")
    labelled = {i for i, r in next(s for s in store.load() if s.kind == "dispatcher").operations.items()
                if "startup" in r.labels}
    assert pool.template.credit_reserve == 40_000 and pool.actor_id in labelled  # the operations carry the label
    assert {s.actor_id for s in store.load() if s.kind in ("extraction", "build_gate")} <= labelled
    assert any(d.key == "extraction:pool" and d.ok for d in progress.decisions)  # its transport went to the extraction
    assert progress.command_mode == "contract"  # contracts pay far more than trading here
    assert sorted(progress.milestones, key=progress.milestones.get) == ORDER
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert _types(server) == FLEET
    assert sorted(s.kind for s in store.load() if s.kind in ("extraction", "build_gate")) == ["build_gate",
                                                                                         "extraction"]
    assert server.registered == [AGENT] and server.account_tokens == ["account-token"]
    token = run.token_file.read_text().strip()
    assert token == f"token-{AGENT}" and os.stat(run.token_file).st_mode & 0o777 == 0o600
    assert token not in run.report.read_text() and token not in run.report.with_suffix(".md").read_text()
    assert load_progress(run.report).phase is Phase.DONE and not [d for d in progress.decisions if d.ok is False]


async def _killed_when(condition, run, server, store) -> None:
    """Run until `condition(server, store)` holds, then kill the process (cancel everything mid-flight)."""
    task = asyncio.create_task(run_startup(run, hooks(server, store)))
    while not task.done() and not condition(server, store):
        await asyncio.sleep(0.01)
    assert not task.done(), "the run ended before the kill"
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_run_killed_twice_resumes_from_its_database_and_report(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(lambda s, _: len(s.ships) >= 10, run, server, store)  # mid-FLEET: drones being bought
    await _killed_when(lambda _, st: any(x.kind == "build_gate" for x in st.load()), run, server, store)
    progress = await run_startup(run, hooks(server, store))

    assert progress.phase is Phase.DONE and progress.runs == 3 and server.registered == [AGENT]
    assert sorted(progress.milestones, key=progress.milestones.get) == ORDER
    assert _types(server) == FLEET  # nothing bought twice
    assert [s.kind for s in store.load() if s.kind == "extraction"] == ["extraction"]
    assert server.snapshot()["construction"][GATE] == {"FAB_MATS": (20, 20), "ADVANCED_CIRCUITRY": (5, 5)}
    assert len([s for s in store.load() if s.kind == "build_gate"]) == 1  # (it may still wind its buyers down)


def _shuttles(server) -> int:
    return sum(1 for ship in server.ships.values() if ship.frame == "FRAME_SHUTTLE")


def _pools(store) -> list:
    return [s for s in store.load() if s.kind == "multi_ship" and not s.finished]


KILL_POINTS = {
    "right after registering": lambda s, _: len(s.calls) >= 3,
    "after the first probes": lambda s, _: len(s.ships) >= 4,
    "before the trade pool started": lambda s, st: _shuttles(s) >= 1 and not _pools(st),
    "with two cargo ships trading": lambda s, st: _shuttles(s) >= 2 and _pools(st),
    "once the extraction started": lambda _, st: any(x.kind == "extraction" for x in st.load()),
}


@pytest.mark.parametrize("point", KILL_POINTS)
async def test_a_run_killed_anywhere_ends_with_the_same_fleet(tmp_path, point):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(KILL_POINTS[point], run, server, store)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    assert server.registered == [AGENT] and len([s for s in store.load() if s.kind == "extraction"]) == 1


async def test_a_run_killed_in_the_trade_phase_resumes_with_one_pool_and_buys_only_what_is_missing(tmp_path):
    server, store = world(routes=True), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(lambda s, st: _shuttles(s) >= 3 and _pools(st), run, server, store)
    saved = load_progress(run.report)
    assert saved.phase is Phase.TRADE and "trade_pool_started" in saved.milestones
    assert len(_pools(store)[0].ships) >= 2
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    assert len([p for p in _pools(store) if p.template.kind == "trade"]) == 1


def _went_trading(run) -> bool:
    decisions = load_progress(run.report).decisions if run.report.exists() else []
    return any(d.key == "command" and "trade" in d.text for d in decisions)


def _no_contract_rule(store) -> bool:
    dispatchers = [s for s in store.load() if s.kind == "dispatcher"]
    return bool(dispatchers) and "contract" not in [r.job for r in dispatchers[0].policy.rules]


async def test_the_command_ship_trades_in_the_pool_when_contracts_pay_little(tmp_path):
    server, store = world(routes=True, pay=1, offers=60), StateStore.in_memory()
    run = options(tmp_path, min_rate_span=60.0, contract_hours=100.0)  # measured trading wins; margins stay out
    await _killed_when(lambda _, st: _went_trading(run) and _no_contract_rule(st), run, server, store)
    saved = load_progress(run.report)
    assert saved.command_mode == "trade" and saved.contract_rate is not None
    went = [d for d in saved.decisions if d.key == "command" and "trade" in d.text]
    assert went and "contracts" in went[0].text and "trading" in went[0].text and went[0].ok is None
    dispatcher = next(s for s in store.load() if s.kind == "dispatcher")
    assert "contract" not in [r.job for r in dispatcher.policy.rules]  # the command ship is not given another contract
    summary = run.report.with_suffix(".md").read_text()
    assert "Command ship: **trade**" in summary and "| trade_pool_started |" in summary


async def test_the_command_ship_stays_with_contracts_when_they_pay_well(tmp_path):
    server, store = world(routes=True), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(lambda s, st: _shuttles(s) >= 5 and _pools(st), run, server, store)
    saved = load_progress(run.report)
    assert saved.command_mode == "contract" and not [d for d in saved.decisions if d.key == "command"]
    assert all(f"{AGENT}-1" not in p.ships for p in _pools(store))
    assert any(c.fulfilled for c in server.contracts.values())


def _refilling(_, store) -> bool:
    kinds = [s for s in store.load() if not s.finished]
    return any(s.kind == "extraction" for s in kinds) and any(s.kind == "buy_ships" for s in kinds)


def _refill_logged(run) -> bool:
    decisions = load_progress(run.report).decisions if run.report.exists() else []
    return any(d.key.startswith("refill:") and d.ok for d in decisions)


async def test_the_trade_pool_is_refilled_after_the_extraction_and_a_kill_during_that_purchase_buys_no_extra(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    await _killed_when(lambda s, st: _refilling(s, st) and _refill_logged(run), run, server, store)
    assert _refill_logged(run)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE and progress.runs == 2 and _types(server) == FLEET
    pool = next(p for p in store.load() if p.kind == "multi_ship" and p.template.kind == "trade" and not p.finished)
    assert len(pool.ships) + len(pool.lent) == 5  # the extraction's transport left it, the refill came
