"""The supervisor: registration, HQ, startup, handover and expand in order; restarts with a pause; resume; the reset."""
import asyncio
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

from scripts.common.api import HqUnavailable
from scripts.supervise import Options, Orchestrator, Phase, SuperviseRecord
from scripts.supervise.plan import hq_env
from scripts.supervise.process import end_orphan

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class Handle:
    def __init__(self, pid: int, name: str):
        self.pid, self.name, self.code, self.signals = pid, name, None, []

    def poll(self):
        return self.code

    def send_signal(self, sig):
        self.signals.append(sig)
        self.code = -sig


class World:
    def __init__(self, tmp_path):
        self.at, self.spawned, self.health = NOW, [], False
        self.handovers, self.fail_handover = 0, 0
        token = tmp_path / "token"
        token.write_text("secret\n")
        self.options = Options("A1", "COSMIC", token, tmp_path, port=1)

    def now(self):
        return self.at

    def spawn(self, argv, env, log):
        name = argv[2] if "--register-only" not in argv else "register"
        handle = Handle(100 + len(self.spawned), name)
        self.spawned.append((name, argv, env, handle))
        self.health = self.health or name == "hq"
        return handle

    async def healthy(self, url):
        return self.health

    async def handover(self, hq):
        self.handovers += 1
        if self.handovers <= self.fail_handover:
            raise HqUnavailable("not yet")
        return []

    async def sleep(self, seconds):
        self.at += timedelta(seconds=seconds)

    def build(self, record=None):
        return Orchestrator(self.options, record or SuperviseRecord(agent="A1"), self.now, self.sleep, self.spawn,
                            self.healthy, self.handover)

    def names(self):
        return [s[0] for s in self.spawned]

    def last(self, name):
        return next(s[3] for s in reversed(self.spawned) if s[0] == name)


async def steps(orchestrator, world, count=1):
    for _ in range(count):
        await orchestrator.step()
        await world.sleep(5)


async def test_the_phases_run_in_order_with_hq_up_and_the_token_only_in_its_environment(tmp_path):
    world = World(tmp_path)
    run = world.build()
    await steps(run, world)
    assert world.names() == ["register"]
    world.last("register").code = 0
    await steps(run, world, 2)
    assert world.names() == ["register", "hq", "scripts.startup"]
    assert all("secret" not in " ".join(argv) for _, argv, _, _ in world.spawned)
    assert world.spawned[1][2]["SPACETRADERS_AGENT_TOKEN"] == "secret"
    assert "--hq" in world.spawned[2][1] and run.record.processes["hq"].pid == 101
    world.last("scripts.startup").code = 0
    await steps(run, world, 3)
    assert world.handovers == 1 and run.record.phase is Phase.EXPAND
    assert world.names()[-1] == "scripts.expand"


async def test_a_process_that_ends_is_started_again_after_a_growing_pause(tmp_path):
    world = World(tmp_path)
    run = world.build(SuperviseRecord(agent="A1", phase=Phase.EXPAND))
    await steps(run, world)
    world.last("scripts.expand").code = 1
    await steps(run, world)  # sees it ended: 5 s pause
    assert world.names().count("scripts.expand") == 1
    await steps(run, world)
    assert world.names().count("scripts.expand") == 2
    world.last("scripts.expand").code = 1
    await steps(run, world, 2)  # 10 s now
    assert world.names().count("scripts.expand") == 2
    await steps(run, world)
    assert world.names().count("scripts.expand") == 3 and run.record.restarts["expand"] == 2


async def test_a_failed_startup_and_handover_are_tried_again(tmp_path):
    world = World(tmp_path)
    world.fail_handover = 2
    run = world.build(SuperviseRecord(agent="A1", phase=Phase.STARTUP))
    await steps(run, world)
    world.last("scripts.startup").code = 2
    await steps(run, world, 3)
    assert run.record.phase is Phase.STARTUP and world.names().count("scripts.startup") == 2
    world.last("scripts.startup").code = 0
    await steps(run, world, 2)
    assert run.record.phase is Phase.HANDOVER
    await steps(run, world, 2)
    assert run.record.phase is Phase.EXPAND and world.handovers == 3


async def test_hq_that_stops_answering_is_restarted_and_a_foreign_one_refused(tmp_path):
    world = World(tmp_path)
    run = world.build(SuperviseRecord(agent="A1", phase=Phase.EXPAND))
    await steps(run, world)
    world.health = False
    await world.sleep(400)  # past the grace
    first = world.last("hq")
    await steps(run, world, 4)
    assert first.signals and world.names().count("hq") == 1
    await steps(run, world, 2)
    assert world.names().count("hq") == 2

    other = World(tmp_path)
    other.health = True
    with pytest.raises(RuntimeError, match="already answers"):
        await steps(other.build(SuperviseRecord(agent="A1", phase=Phase.EXPAND)), other)


async def test_the_reset_ends_the_run_and_stops_hq_last(tmp_path):
    world = World(tmp_path)
    record = SuperviseRecord(agent="A1", phase=Phase.EXPAND, reset_at=NOW + timedelta(seconds=12))
    run = world.build(record)
    order = []
    original = Handle.send_signal

    def send(self, sig):
        order.append(self.name)
        original(self, sig)
    Handle.send_signal = send
    try:
        await asyncio.wait_for(run.run(), 5)
    finally:
        Handle.send_signal = original
    assert record.phase is Phase.DONE and order == ["scripts.expand", "hq"] and record.processes == {}


async def test_a_restarted_supervisor_ends_only_its_own_leftovers(tmp_path):
    argv = [sys.executable, "-c", "import time; time.sleep(60)"]
    left = subprocess.Popen(argv)
    try:
        await asyncio.sleep(0.2)
        assert not await end_orphan(left.pid, [*argv, "other"])
        assert left.poll() is None

        async def reap(seconds):
            left.poll()
            await asyncio.sleep(0.01)
        assert await end_orphan(left.pid, argv, reap)
        assert left.wait(5) is not None
    finally:
        left.kill()


def test_hq_is_given_this_runs_database_and_refuses_to_run_without_a_token(tmp_path):
    world = World(tmp_path)
    env = hq_env(world.options)
    assert env["HQ_DB"].endswith("run-A1.db") and env["HQ_HOST"] == "127.0.0.1"
    world.options.token_file.unlink()
    with pytest.raises(RuntimeError, match="no agent token"):
        hq_env(world.options)
