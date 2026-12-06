import asyncio

import httpx
import pytest
from pydantic import BaseModel

from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler, Priority, request_listener, request_priority
from runtime.clock import FakeClock


def recorder(clock: FakeClock, log: list, responses: dict | None = None):
    """A `send` factory that records (label, time) and returns 200 unless `responses` overrides by attempt."""
    attempts: dict[str, int] = {}

    def make(label: str):
        async def send() -> httpx.Response:
            n = attempts.get(label, 0)
            attempts[label] = n + 1
            log.append((label, clock.now()))
            status, headers = (responses or {}).get((label, n), (200, {}))
            return httpx.Response(status, headers=headers)

        return send

    return make


async def submit_with(scheduler: ApiScheduler, send, priority: int, label: str):
    request_priority.set(priority)  # set inside the task, like an actor does
    return await scheduler.submit(send, description=label)


async def test_highest_priority_waiting_request_goes_first():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=1, clock=clock) as scheduler:
        jobs = [("bg1", Priority.BACKGROUND), ("move", Priority.MOVEMENT), ("bg2", Priority.BACKGROUND),
                ("crit", Priority.CRITICAL), ("income", Priority.INCOME)]
        await asyncio.gather(*(submit_with(scheduler, make(label), prio, label) for label, prio in jobs))
    assert [label for label, _ in log] == ["crit", "income", "move", "bg1", "bg2"]


async def test_never_exceeds_rate():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=2, pool=0, clock=clock) as scheduler:
        await asyncio.gather(*(scheduler.submit(make(str(i))) for i in range(10)))
    times = [t for _, t in log]
    # Any window starting at a send may contain at most burst + rate * window requests.
    for i, start in enumerate(times):
        in_one_second = [t for t in times[i:] if (t - start).total_seconds() < 1.0]
        assert len(in_one_second) <= 2 + 2
    assert (times[-1] - times[0]).total_seconds() >= (10 - 2) / 2


async def test_cancelled_request_is_skipped():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=1, clock=clock) as scheduler:
        first = asyncio.create_task(scheduler.submit(make("first")))
        doomed = asyncio.create_task(scheduler.submit(make("doomed")))
        last = asyncio.create_task(scheduler.submit(make("last")))
        await asyncio.sleep(0)
        doomed.cancel()
        await asyncio.gather(first, last)
    assert [label for label, _ in log] == ["first", "last"]


async def test_429_pauses_and_retries_first():
    clock = FakeClock()
    log = []
    make = recorder(clock, log, responses={("a", 0): (429, {"retry-after": "10"})})
    async with ApiScheduler(rate=2, burst=1, clock=clock) as scheduler:
        a = asyncio.create_task(submit_with(scheduler, make("a"), Priority.BACKGROUND, "a"))
        b = asyncio.create_task(submit_with(scheduler, make("b"), Priority.MOVEMENT, "b"))
        await asyncio.sleep(0)
        ra, rb = await asyncio.gather(a, b)
    assert ra.status_code == 200 and rb.status_code == 200
    labels = [label for label, _ in log]
    # b (higher priority) goes first; a is rate limited, retried at the front once the pause ends
    assert labels[:1] == ["b"] and labels.count("a") == 2
    first_a, retry_a = [t for label, t in log if label == "a"]
    assert (retry_a - first_a).total_seconds() >= 10
    assert scheduler.stats().rate_limited == 1


async def test_429_returned_after_max_retries():
    clock = FakeClock()
    log = []
    make = recorder(clock, log, responses={("a", n): (429, {"retry-after": "1"}) for n in range(10)})
    async with ApiScheduler(clock=clock, max_retries=2) as scheduler:
        response = await scheduler.submit(make("a"))
    assert response.status_code == 429 and len(log) == 3


async def test_listener_sees_waiting_description():
    events = []

    class Listener:
        def on_queued(self, description):
            events.append(("queued", description))

        def on_finished(self):
            events.append(("finished",))

    clock = FakeClock()
    async with ApiScheduler(clock=clock) as scheduler:
        async def actor():
            request_listener.set(Listener())
            await scheduler.submit(recorder(clock, [])("x"), description="GET /my/agent")

        await asyncio.create_task(actor())
    assert events == [("queued", "GET /my/agent"), ("finished",)]


async def test_submit_requires_running_scheduler():
    with pytest.raises(RuntimeError):
        await ApiScheduler().submit(recorder(FakeClock(), [])("x"))


async def test_internal_client_routes_through_scheduler():
    class Item(BaseModel):
        id: int

    seen = []
    http = httpx.AsyncClient(base_url="https://example.test",
                             transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": {"id": 1}})))
    async with ApiScheduler(clock=FakeClock()) as scheduler:
        class Listener:
            def on_queued(self, description):
                seen.append(description)

            def on_finished(self):
                pass

        request_listener.set(Listener())
        assert await InternalClient(http, scheduler).get(Item, "/item") == Item(id=1)
        assert scheduler.stats().sent == 1
    assert seen == ["GET /item"]


async def test_burst_pool_is_used_only_when_the_per_second_bucket_is_empty():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=2, pool=30, pool_period=60, clock=clock) as scheduler:
        await asyncio.gather(*(scheduler.submit(make(str(i))) for i in range(32)))
        start = log[0][1]
        assert all(t == start for _, t in log)  # 2 per-second tokens + 30 pool tokens go out at once
        assert scheduler.stats().pool_tokens < 1
        await asyncio.gather(*(scheduler.submit(make(f"late{i}")) for i in range(25)))
    late = [t for label, t in log if label.startswith("late")]
    elapsed = (late[-1] - start).total_seconds()
    # Afterwards both buckets refill together: 2/s + 0.5/s = 2.5 requests per second.
    assert 25 / 2.5 - 1 <= elapsed <= 25 / 2 + 1


async def test_429_drains_the_pool_too():
    clock = FakeClock()
    log = []
    make = recorder(clock, log, responses={("a", 0): (429, {"retry-after": "1"})})
    async with ApiScheduler(rate=2, burst=1, pool=30, clock=clock) as scheduler:
        await scheduler.submit(make("a"))
        assert scheduler.stats().pool_tokens <= 1
