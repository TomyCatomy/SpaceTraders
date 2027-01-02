"""The background share: busy income cannot starve exploring; freighters and urgent work still go first."""
import asyncio

import pytest
from support.scheduler import recorder

from client.scheduler import ApiScheduler, Priority, request_priority
from hq.settings import HQSettings
from runtime.clock import FakeClock


async def order(jobs: list[tuple[str, int]], share: float) -> list[str]:
    """The order in which `jobs`, all waiting together, are sent."""
    clock, log = FakeClock(), []
    make = recorder(clock, log)

    async def submit(scheduler: ApiScheduler, label: str, priority: int) -> None:
        request_priority.set(priority)
        await scheduler.submit(make(label), description=label)

    async with ApiScheduler(rate=2, burst=1, clock=clock, background_share=share) as scheduler:
        await asyncio.gather(*(submit(scheduler, label, priority) for label, priority in jobs))
    return [label for label, _ in log]


def jobs(prefix: str, n: int, priority: int) -> list[tuple[str, int]]:
    return [(f"{prefix}{i}", priority) for i in range(n)]


async def test_half_the_contested_slots_go_to_background_in_arrival_order():
    sent = await order(jobs("trade", 4, Priority.INCOME) + jobs("explore", 4, Priority.BACKGROUND), 0.5)
    assert sent == ["trade0", "explore0", "trade1", "explore1", "trade2", "explore2", "trade3", "explore3"]


async def test_neither_side_starves_and_a_free_slot_is_never_wasted():
    sent = await order(jobs("t", 20, Priority.INCOME) + jobs("e", 20, Priority.BACKGROUND), 0.75)
    assert sum(label.startswith("e") for label in sent[:20]) == 15
    assert await order(jobs("e", 3, Priority.BACKGROUND), 0.5) == ["e0", "e1", "e2"]
    assert await order(jobs("t", 3, Priority.INCOME), 1.0) == ["t0", "t1", "t2"]


async def test_critical_and_freight_requests_never_give_up_their_slot():
    sent = await order(jobs("e", 2, Priority.BACKGROUND) + jobs("t", 1, Priority.INCOME)
                       + jobs("f", 2, Priority.AHEAD) + jobs("c", 1, Priority.CRITICAL), 1.0)
    assert sent == ["c0", "f0", "f1", "e0", "e1", "t0"]


async def test_no_share_is_strict_priority():
    sent = await order(jobs("e", 2, Priority.BACKGROUND) + jobs("t", 2, Priority.INCOME), 0.0)
    assert sent == ["t0", "t1", "e0", "e1"]


def test_share_setting():
    env = {"HQ_ENV_FILE": "-"}
    assert HQSettings.from_env(env).background_share == 0.5
    assert HQSettings.from_env(env | {"HQ_BACKGROUND_SHARE": "0"}).background_share == 0.0
    with pytest.raises(ValueError):
        ApiScheduler(background_share=1.5)
