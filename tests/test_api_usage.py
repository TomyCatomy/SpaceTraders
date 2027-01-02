"""Request usage: endpoint templates, per-minute aggregation, persistence, and recording through the scheduler."""
import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import text

from client.httpx_wrapping.internal_client import InternalClient
from client.scheduler import ApiScheduler, Priority, RequestRecord, endpoint_template, request_priority, request_source
from models.data import Data
from runtime.api_usage import (
    ApiUsageReader,
    ApiUsageRecorder,
    UsageStats,
    by_endpoint,
    minute_series,
    status_class,
    usage_summary,
)
from runtime.clock import FakeClock
from runtime.store import StateStore

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def record(at: datetime = T0, endpoint: str = "/my/ships/{ship}/navigate", status: int | None = 200,
           wait: float = 0.5, latency: float = 0.2, priority: int = Priority.MOVEMENT,
           source: str | None = "travel") -> RequestRecord:
    return RequestRecord(at, "POST", endpoint, priority, source, status, latency, wait)


@pytest.mark.parametrize("path, template", [
    ("/v2/my/ships/AGENT-1/navigate", "/my/ships/{ship}/navigate"),
    ("/my/ships", "/my/ships"),
    ("/v2/my/agent", "/my/agent"),
    ("/v2/systems/X1-AB/waypoints/X1-AB-C3/market", "/systems/{system}/waypoints/{waypoint}/market"),
    ("/v2/systems/X1-AB/waypoints?page=2", "/systems/{system}/waypoints"),
    ("/v2/my/contracts/cl0x/deliver", "/my/contracts/{contract}/deliver"),
    ("/v2/my/factions", "/my/factions"),
    ("/v2/factions/COSMIC", "/factions/{faction}"),
    ("/v2/", "/"),
])
def test_endpoint_templates_replace_symbols(path, template):
    assert endpoint_template(path) == template


def test_status_classes_keep_429_apart():
    assert [status_class(s) for s in (200, 204, 400, 429, 503, None)] == ["2xx", "2xx", "4xx", "429", "5xx", "error"]


def test_stats_sum_counts_and_keep_maxima():
    stats = UsageStats()
    for wait in (0.5, 5.0, 30.0, 90.0):
        stats.add(record(wait=wait, latency=wait / 10))
    assert (stats.count, stats.wait_max, stats.wait_sum, stats.latency_max) == (4, 90.0, 125.5, 9.0)
    assert (stats.wait_1s, stats.wait_10s, stats.wait_60s) == (1, 2, 3)


def test_flushes_add_to_the_same_minute_row():
    recorder = ApiUsageRecorder(StateStore.in_memory().engine)
    recorder(record())
    recorder(record(at=T0 + timedelta(seconds=30), wait=4.0))
    assert recorder.flush() == 1 and recorder.pending() == {}
    recorder(record(at=T0 + timedelta(seconds=59), latency=1.5))
    recorder.flush()
    [(key, stats)] = ApiUsageReader(recorder.engine).rows(T0)
    assert key.minute == T0 and key.source == "travel" and key.status_class == "2xx"
    assert (stats.count, stats.wait_max, stats.latency_max) == (3, 4.0, 1.5)


def test_reader_merges_unflushed_counts():
    recorder = ApiUsageRecorder(StateStore.in_memory().engine)
    recorder(record())
    recorder.flush()
    recorder(record(status=429))
    reader = ApiUsageReader(recorder.engine, recorder)
    totals = reader.totals()
    assert (totals.requests, totals.rate_limited, totals.first_minute, totals.last_minute) == (2, 1, T0, T0)
    assert sum(s.count for _, s in reader.rows(T0)) == 2


def test_usage_survives_a_restart_and_an_existing_database_gets_the_table(tmp_path):
    path = tmp_path / "state.db"
    engine = StateStore.sqlite(path).engine
    with engine.begin() as connection:  # as a database made before this table existed
        connection.execute(text("DROP TABLE api_usage"))
        connection.execute(text("INSERT INTO actors VALUES ('a', 'k', 'RUNNING', NULL, '{}', '2026-01-01')"))
    recorder = ApiUsageRecorder(engine)
    recorder(record())
    recorder(record(at=T0 + timedelta(minutes=3), source=None))
    recorder.flush()
    engine.dispose()
    reopened = StateStore.sqlite(path).engine  # the "restart"
    totals = ApiUsageReader(reopened).totals()
    assert (totals.requests, totals.first_minute, totals.last_minute) == (2, T0, T0 + timedelta(minutes=3))
    with reopened.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM actors")).scalar() == 1


def test_views_fill_minutes_and_rank_endpoints():
    rows = _rows([record(), record(), record(at=T0 + timedelta(minutes=2), endpoint="/my/ships/{ship}/orbit")])
    series = minute_series(rows, T0, T0 + timedelta(minutes=2, seconds=10))
    assert [p.requests for p in series] == [2, 0, 1]
    endpoints = by_endpoint(rows)
    assert [(e.endpoint, e.requests, round(e.share, 2)) for e in endpoints] == [
        ("/my/ships/{ship}/navigate", 2, 0.67), ("/my/ships/{ship}/orbit", 1, 0.33)]


def test_summary_compares_with_the_limit():
    records = [record(wait=0.1)] * 60 + [record(at=T0 + timedelta(minutes=1), status=429, wait=20.0,
                                                 priority=Priority.BACKGROUND, source=None)] * 6
    summary = usage_summary(_rows(records), T0 - timedelta(hours=1), T0 + timedelta(minutes=2))
    assert (summary.requests, summary.rate_limited, summary.per_minute_peak) == (66, 6, 60)
    assert summary.span_minutes == 2.0 and summary.per_minute_avg == 33.0 and summary.limit_share_peak == 0.5
    assert summary.peak_minute == T0 and summary.by_status == {"2xx": 60, "429": 6}
    assert summary.by_source[""].requests == 6 and summary.by_priority[Priority.MOVEMENT].requests == 60
    assert summary.wait_p95_at_most == 60.0 and summary.wait_max == 20.0


def _rows(records: list[RequestRecord]):
    recorder = ApiUsageRecorder(StateStore.in_memory().engine)
    for r in records:
        recorder(r)
    return ApiUsageReader(recorder.engine, recorder).rows(T0 - timedelta(hours=1))


async def test_the_scheduler_reports_every_attempt_through_the_internal_client():
    clock, seen, records = FakeClock(T0), [], []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "2"})
        clock.advance(0.25)
        return httpx.Response(200, json=Data(data={}).model_dump())

    async with ApiScheduler(clock=clock) as scheduler, httpx.AsyncClient(
            base_url="https://fake.test/v2", transport=httpx.MockTransport(handler)) as http:
        scheduler.add_observer(records.append)
        scheduler.add_observer(lambda r: 1 / 0)  # a failing observer changes nothing
        request_priority.set(Priority.INCOME)
        request_source.set("trade")
        await InternalClient(http, scheduler).post(_Empty, "/my/ships/AGENT-1/navigate")
    assert [(r.method, r.endpoint, r.status, r.source) for r in records] == [
        ("POST", "/my/ships/{ship}/navigate", 429, "trade"), ("POST", "/my/ships/{ship}/navigate", 200, "trade")]
    assert records[0].priority == records[1].priority == Priority.INCOME  # the caller's, though the retry jumped
    assert records[1].queue_wait >= 2.0 and records[1].latency == 0.25


async def test_a_send_that_raises_is_an_error_record():
    clock, records = FakeClock(T0), []

    async def fail() -> httpx.Response:
        raise httpx.ConnectError("down")

    async with ApiScheduler(clock=clock) as scheduler:
        scheduler.add_observer(records.append)
        with pytest.raises(httpx.ConnectError):
            await scheduler.submit(fail, "GET /v2/my/agent")
    assert [(r.method, r.endpoint, status_class(r.status), r.source) for r in records] == [
        ("GET", "/my/agent", "error", None)]


class _Empty(BaseModel):
    pass


async def test_running_flushes_on_its_interval_and_carries_on_after_a_failed_flush(monkeypatch, caplog):
    recorder, calls = ApiUsageRecorder(StateStore.in_memory().engine), []

    def flush():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("disk full")

    monkeypatch.setattr(recorder, "flush", flush)
    async with recorder.running(interval=0):
        for _ in range(100):
            await asyncio.sleep(0)

    assert len(calls) >= 3 and "api usage flush failed" in caplog.text
