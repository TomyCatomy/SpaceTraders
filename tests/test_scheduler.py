import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import BaseModel

from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import (
    ApiScheduler,
    Priority,
    TokenBucket,
    parse_rate_limit,
    request_listener,
    request_priority,
)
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
    async with ApiScheduler(rate=2, burst=2, pool=30, pool_period=60, initial_pool=30, clock=clock) as scheduler:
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


# --- syncing with the server's rate-limit headers ---------------------------------------------------------------


def limit_headers(remaining: int, reset: datetime) -> dict[str, str]:
    """Headers as the live server sends them (see docs/architecture.md)."""
    return {"x-ratelimit-limit-per-second": "2", "x-ratelimit-limit-burst": "30", "retry-after": "1",
            "x-ratelimit-remaining": str(remaining), "x-ratelimit-type": "IP Address",
            "x-ratelimit-reset": reset.isoformat(timespec="milliseconds").replace("+00:00", "Z")}


def too_many(retry_after: float, reset: datetime) -> httpx.Response:
    data = {"type": "IP Address", "retryAfter": retry_after, "limitBurst": 30, "limitPerSecond": 2, "remaining": 0,
            "reset": reset.isoformat().replace("+00:00", "Z")}
    return httpx.Response(429, headers=limit_headers(0, reset),
                          json={"error": {"message": "You have reached your API limit.", "code": 429, "data": data}})


def scripted(clock: FakeClock, log: list, script: dict):
    """Like `recorder`, but `script[(label, attempt)]` builds the response from the current time."""
    attempts: dict[str, int] = {}

    def make(label: str):
        async def send() -> httpx.Response:
            n = attempts.get(label, 0)
            attempts[label] = n + 1
            log.append((label, clock.now()))
            respond = script.get((label, n))
            return respond(clock.now()) if respond else httpx.Response(200)

        return send

    return make


def seconds_between(log: list, first: str, second: str) -> float:
    times = dict(log)
    return (times[second] - times[first]).total_seconds()


def test_parse_rate_limit_reads_headers_and_429_body():
    reset = datetime(2026, 12, 6, 22, 6, 49, 739000, tzinfo=UTC)
    info = parse_rate_limit(httpx.Response(200, headers=limit_headers(1, reset)))
    assert (info.limit_per_second, info.remaining, info.reset, info.retry_after) == (2, 1, reset, None)
    assert parse_rate_limit(too_many(0.433, reset)).retry_after == 0.433
    assert parse_rate_limit(httpx.Response(200)) is None
    assert parse_rate_limit(httpx.Response(200, headers={**limit_headers(1, reset), "x-ratelimit-reset": "?"})) is None


async def test_syncs_down_when_another_client_already_used_the_window():
    # A fresh process believes it has a full per-second bucket, but the server says the window is used up.
    clock = FakeClock()
    log = []
    make = scripted(clock, log, {("first", 0): lambda now: httpx.Response(
        200, headers=limit_headers(0, now + timedelta(seconds=0.8)))})
    async with ApiScheduler(rate=2, burst=2, pool=0, clock=clock) as scheduler:
        await scheduler.submit(make("first"))
        await scheduler.submit(make("second"))
        assert scheduler.stats().synced
    # Without the headers "second" would go at once; now it waits for the server's window to end (plus margin).
    assert seconds_between(log, "first", "second") >= 0.8


async def test_requests_sent_after_a_response_was_generated_count_against_its_window():
    # The server says one slot is left, but we already sent `b` after `a`: nothing is left for `c` in this window.
    clock = FakeClock()
    log = []
    b_sent = asyncio.Event()

    async def send_a() -> httpx.Response:
        log.append(("a", clock.now()))
        await b_sent.wait()  # a's response arrives after b went out
        return httpx.Response(200, headers=limit_headers(1, clock.now() + timedelta(seconds=0.9)))

    async def send_b() -> httpx.Response:
        log.append(("b", clock.now()))
        b_sent.set()
        return httpx.Response(200)

    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=5, pool=0, clock=clock) as scheduler:
        await scheduler.submit(make("warmup"))  # the first response lifts the one-at-a-time start
        await asyncio.gather(scheduler.submit(send_a), scheduler.submit(send_b))
        await scheduler.submit(make("c"))
    assert seconds_between(log, "a", "c") >= 0.9


async def test_stale_responses_never_raise_the_estimate():
    clock = FakeClock()
    bucket = TokenBucket(2, 2, clock)
    bucket.take()
    bucket.take()
    bucket.sync(2, clock.now() + timedelta(seconds=0.5))  # an older response that saw more room
    assert bucket.tokens == 0
    bucket.sync(0, clock.now() - timedelta(seconds=0.1))  # a window that already ended: ignored
    assert bucket.tokens == 0 and bucket.wait_time() == pytest.approx(0.5)
    clock.advance(0.5)
    assert bucket.wait_time() == 0 and bucket.tokens == 2  # the server's fresh window: a full bucket


async def test_429_waits_the_exact_body_retry_after_not_the_rounded_header():
    clock = FakeClock()
    log = []
    make = scripted(clock, log, {("a", 0): lambda now: too_many(0.433, now + timedelta(seconds=0.433))})
    async with ApiScheduler(rate=2, burst=2, pool=0, clock=clock) as scheduler:
        response = await scheduler.submit(make("a"))
        assert response.status_code == 200 and scheduler.stats().rate_limited == 1
    first, retry = [t for label, t in log if label == "a"]
    assert 0.433 <= (retry - first).total_seconds() < 1.0  # the Retry-After header says 1


async def test_429_without_body_waits_for_the_reset_header():
    clock = FakeClock()
    log = []
    make = scripted(clock, log, {("a", 0): lambda now: httpx.Response(
        429, headers=limit_headers(0, now + timedelta(seconds=0.6)))})
    async with ApiScheduler(rate=2, burst=2, pool=0, clock=clock) as scheduler:
        await scheduler.submit(make("a"))
    first, retry = [t for label, t in log if label == "a"]
    assert 0.6 <= (retry - first).total_seconds() < 1.0


async def test_missing_headers_keep_the_local_model():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(rate=2, burst=2, pool=0, clock=clock) as scheduler:
        await asyncio.gather(*(scheduler.submit(make(str(i))) for i in range(3)))
        assert not scheduler.stats().synced
    assert seconds_between(log, "0", "1") == 0 and seconds_between(log, "0", "2") == pytest.approx(0.5)


async def test_one_request_at_a_time_until_the_first_response():
    clock = FakeClock()
    log = []
    release = asyncio.Event()

    async def slow() -> httpx.Response:
        log.append(("slow", clock.now()))
        await release.wait()
        return httpx.Response(200)

    async with ApiScheduler(clock=clock, initial_pool=30) as scheduler:
        first = asyncio.create_task(scheduler.submit(slow))
        second = asyncio.create_task(scheduler.submit(recorder(clock, log)("second")))
        for _ in range(5):
            await asyncio.sleep(0)
        assert [label for label, _ in log] == ["slow"]  # tokens are free, but nothing is known about other clients
        release.set()
        await asyncio.gather(first, second)
    assert [label for label, _ in log] == ["slow", "second"]


async def test_pool_starts_empty_by_default():
    clock = FakeClock()
    log = []
    make = recorder(clock, log)
    async with ApiScheduler(clock=clock) as scheduler:
        await asyncio.gather(*(scheduler.submit(make(str(i))) for i in range(12)))
    # No 32-request burst: only the per-second bucket plus the pool's refill, about 2.5 requests per second.
    assert seconds_between(log, "0", "11") >= (12 - 2) / 2.5 - 0.5


async def test_clock_offset_is_estimated_from_fresh_windows():
    clock = FakeClock()
    log = []
    behind = timedelta(seconds=2)  # the server's limiter clock runs 2 s behind ours
    make = scripted(clock, log, {
        ("first", 0): lambda now: httpx.Response(200, headers=limit_headers(1, now - behind + timedelta(seconds=1))),
        ("second", 0): lambda now: httpx.Response(200, headers=limit_headers(0, now - behind + timedelta(seconds=0.7))),
    })
    async with ApiScheduler(rate=2, burst=3, pool=0, clock=clock) as scheduler:
        await scheduler.submit(make("first"))
        assert scheduler.stats().clock_offset_seconds == pytest.approx(-2)
        await scheduler.submit(make("second"))
        await scheduler.submit(make("third"))
    # Read in our time, the second response's window ends 0.7 s later; without the offset it would look long past.
    assert seconds_between(log, "second", "third") >= 0.7
