"""With a share, a queue that stays full starves no priority: not of the lanes below it, nor of the ones above."""
import asyncio
from collections import Counter

from support.scheduler import recorder

from client.scheduler import ApiScheduler, Priority, request_priority
from client.scheduler.request_queue import MAX_WAIT
from runtime.clock import FakeClock


async def under_load(full: dict[Priority, int], late: list[Priority], share: float = 0.5, slots: int = 400):
    """Keep `full[p]` actors of priority p always waiting (each asks again once answered), then add one request of
    each `late` priority: the priorities sent, and how long each late request waited."""
    clock, log, waited = FakeClock(), [], {}
    make = recorder(clock, log)

    async def actor(scheduler: ApiScheduler, priority: Priority) -> None:
        request_priority.set(priority)
        while len(log) < slots:
            await scheduler.submit(make(priority.name))

    async def one(scheduler: ApiScheduler, priority: Priority) -> None:
        request_priority.set(priority)
        while len(log) < 50:
            await asyncio.sleep(0)
        start = clock.now()
        await scheduler.submit(make("late " + priority.name))
        waited[priority] = clock.now() - start

    async with ApiScheduler(rate=2, burst=1, pool=0, clock=clock, background_share=share) as scheduler:
        actors = [asyncio.create_task(actor(scheduler, p)) for p, n in full.items() for _ in range(n)]
        lates = [asyncio.create_task(one(scheduler, p)) for p in late]
        await asyncio.wait_for(asyncio.gather(*actors, *lates), 30)
    return Counter(label for label, _ in log), waited


async def test_movement_is_not_starved_by_a_full_income_queue():
    sent, waited = await under_load({Priority.INCOME: 40, Priority.BACKGROUND: 100}, [Priority.MOVEMENT])
    assert waited[Priority.MOVEMENT].total_seconds() <= 3, waited
    assert sent["INCOME"] > 100 and sent["BACKGROUND"] > 100


async def test_a_full_ahead_queue_leaves_the_others_their_turn_once_overdue():
    sent, waited = await under_load({Priority.AHEAD: 10}, [Priority.INCOME, Priority.BACKGROUND, Priority.MOVEMENT])
    assert set(waited) == {Priority.INCOME, Priority.BACKGROUND, Priority.MOVEMENT}
    assert max(waited.values()) <= MAX_WAIT * 1.2, waited


async def test_a_full_movement_queue_does_not_starve_income():
    sent, _ = await under_load({Priority.MOVEMENT: 10, Priority.INCOME: 5}, [])
    assert sent["INCOME"] >= 5, sent


async def test_long_queues_keep_about_the_background_share():
    sent, _ = await under_load({Priority.INCOME: 150, Priority.BACKGROUND: 150}, [], slots=1200)
    assert 0.4 <= sent["BACKGROUND"] / sum(sent.values()) <= 0.65, sent


async def test_without_a_share_priority_is_strict():
    sent, _ = await under_load({Priority.INCOME: 5, Priority.MOVEMENT: 1}, [], share=0.0)
    assert sent["MOVEMENT"] <= 1, sent
