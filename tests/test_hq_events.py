"""HQ: the GET /events stream."""
import asyncio
import json
from typing import Any

from support.dispatcher import B, C
from support.hq import running_hq

from hq.app import close_event_streams
from hq.settings import HQSettings
from runtime.events import EventType, RuntimeEvent

HANG_GUARD = 60  # seconds; only against hanging, so generous: a loaded machine must never trip it


class EventStream:
    """
    Reads a streaming response message by message by calling the ASGI app directly (httpx's ASGITransport only
    returns once the whole body is there, which an event stream never is). Leaving the block disconnects.
    """

    def __init__(self, app, path: str, headers: dict[str, str] | None = None):
        self.app, self.path, self.request_headers = app, path, headers or {}
        self.status: int | None = None
        self.headers: dict[str, str] = {}
        self._chunks: asyncio.Queue = asyncio.Queue()
        self._buffer = ""
        self._started = asyncio.Event()
        self._disconnect = asyncio.Event()
        self.ended = False

    async def __aenter__(self) -> "EventStream":
        path, _, query = self.path.partition("?")
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
                 "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
                 "root_path": "", "server": ("hq", 80), "client": ("test", 1),
                 "headers": [(k.lower().encode(), v.encode()) for k, v in self.request_headers.items()]}
        sent_request = False

        async def receive():
            nonlocal sent_request
            if not sent_request:
                sent_request = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await self._disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]
                self.headers = {k.decode(): v.decode() for k, v in message["headers"]}
                self._started.set()
            elif message["type"] == "http.response.body":
                if message.get("body"):
                    await self._chunks.put(message["body"].decode())
                if not message.get("more_body"):
                    await self._chunks.put(None)

        self._task = asyncio.create_task(self.app(scope, receive, send))
        await asyncio.wait_for(self._started.wait(), HANG_GUARD)
        return self

    async def __aexit__(self, *exc) -> None:
        self._disconnect.set()
        await asyncio.wait_for(self._task, HANG_GUARD)

    async def next(self, timeout: float = HANG_GUARD) -> dict[str, Any] | None:
        """The next message: {"event", "id", "data"} (data parsed as JSON), {"comment": text}, or None at the end."""
        while "\n\n" not in self._buffer:
            chunk = await asyncio.wait_for(self._chunks.get(), timeout)
            if chunk is None:
                self.ended = True
                return None
            self._buffer += chunk
        block, self._buffer = self._buffer.split("\n\n", 1)
        lines = block.split("\n")
        if all(line.startswith(":") for line in lines):
            return {"comment": "\n".join(line[1:].strip() for line in lines)}
        fields = dict(line.split(": ", 1) for line in lines)
        return {"event": fields["event"], "id": fields.get("id"), "data": json.loads(fields["data"])}

    async def until(self, predicate, limit: int = 500) -> list[dict[str, Any]]:
        """Messages up to and including the first one matching `predicate`."""
        out = []
        for _ in range(limit):
            message = await self.next()
            assert message is not None, f"stream ended; got {out}"
            out.append(message)
            if predicate(message):
                return out
        raise AssertionError("no matching message")


def finished(actor_id: str):
    return lambda m: m.get("event") == "actor.finished" and m["data"]["actor_id"] == actor_id


def seq_of(message: dict[str, Any]) -> int:
    return int(message["id"].rsplit("-", 1)[1])


async def test_event_stream_starts_with_a_snapshot_then_pushes_changes():
    async with running_hq() as hq:
        others = hq.supervisor.events.subscribers  # the dispatcher's own (lending)
        async with EventStream(hq.app, "/events") as stream:
            assert stream.status == 200 and stream.headers["content-type"].startswith("text/event-stream")
            snapshot = await stream.next()
            assert snapshot["event"] == "snapshot"
            assert [a["kind"] for a in snapshot["data"]["actors"]] == ["dispatcher"]
            assert snapshot["data"]["seq"] == hq.supervisor.events.seq == seq_of(snapshot)

            start = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C})
            actor_id = start.json()["actor_id"]
            messages = await stream.until(finished(actor_id))
            mine = [m for m in messages if m["data"].get("actor_id") == actor_id]
            assert mine[0]["event"] == "actor.started" and mine[0]["data"]["claims"] == ["ship:SHIP-1"]
            assert {m["event"] for m in mine[1:-1]} == {"actor.step"}
            assert any("navigate:" in m["data"]["summary"] for m in mine)  # the called sub-actor's phase
            assert mine[-1]["data"]["status"] == "DONE" and mine[-1]["data"]["claims"] == []
            assert all("state" not in m["data"] for m in messages)
            seqs = [seq_of(m) for m in messages]
            assert seqs == sorted(seqs) and seqs[0] > seq_of(snapshot)
            assert all(m["data"]["seq"] == seq_of(m) for m in messages)
        await asyncio.sleep(0)
        assert hq.supervisor.events.subscribers == others  # the disconnect unsubscribed it


async def test_event_stream_filters_and_whole_states():
    async with running_hq() as hq:
        async with EventStream(hq.app, "/events?kind=travel&include_state=true") as stream:
            assert (await stream.next())["data"]["actors"] == []  # the dispatcher is filtered out
            start = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C})
            actor_id = start.json()["actor_id"]
            messages = await stream.until(finished(actor_id))
            assert {m["data"]["kind"] for m in messages} == {"travel"}  # no dispatcher events
            assert all(m["data"]["state"]["kind"] == "travel" for m in messages)
        path = f"/events?actor_id={hq.dispatcher.actor_id}&type=dispatcher.job_started&snapshot=false"
        async with EventStream(hq.app, path) as stream:
            rule = {"do": {"start": {"kind": "station", "params": {"waypoint": B}}}}
            await hq.http.post("/automation/rules", json=rule)
            job = await stream.next()
            assert job["event"] == "dispatcher.job_started" and job["data"]["detail"]["job"] == "station"
            assert job["data"]["actor_id"] == hq.dispatcher.actor_id


async def test_event_stream_heartbeat_and_shutdown(monkeypatch):
    timeouts, wait_for = [], asyncio.wait_for

    async def recording(awaitable, timeout):
        timeouts.append(timeout)
        return await wait_for(awaitable, timeout)

    monkeypatch.setattr(asyncio, "wait_for", recording)
    async with running_hq(settings=HQSettings(events_heartbeat_seconds=0.05)) as hq:
        async with EventStream(hq.app, "/events?snapshot=false&kind=nothing") as stream:
            assert await stream.next() == {"comment": "keep-alive"}
            assert await stream.next() == {"comment": "keep-alive"}
            assert timeouts.count(0.05) >= 2  # the stream waits the configured heartbeat (not timed: load varies)
            close_event_streams(hq.app)  # what the server does on a shutdown signal (and the lifespan on exit)
            assert await stream.next() is None and stream.ended


async def test_event_stream_catches_up_from_last_event_id():
    async with running_hq() as hq:
        async with EventStream(hq.app, "/events") as stream:
            last_id = (await stream.next())["id"]
        start = await hq.http.post("/actors", json={"kind": "travel", "ship": "SHIP-1", "dest": C})
        actor_id = start.json()["actor_id"]
        await hq.supervisor.wait(actor_id)
        async with EventStream(hq.app, "/events", headers={"Last-Event-ID": last_id}) as stream:
            missed = await stream.until(finished(actor_id))
            assert missed[0]["event"] == "actor.started" and seq_of(missed[0]) == seq_of({"id": last_id}) + 1
        for stale in ("other-1", "garbage", f"{hq.supervisor.events.epoch}-999999"):
            async with EventStream(hq.app, "/events", headers={"Last-Event-ID": stale}) as stream:
                assert (await stream.next())["event"] == "snapshot"
        async with EventStream(hq.app, "/events?snapshot=false", headers={"Last-Event-ID": "other-1"}) as stream:
            assert (await stream.next())["event"] == "lagged"


async def test_a_lagging_client_is_told_and_gets_a_fresh_snapshot():
    async with running_hq(settings=HQSettings(events_queue_size=2)) as hq:
        async with EventStream(hq.app, "/events") as stream:
            assert (await stream.next())["event"] == "snapshot"
            bus = hq.supervisor.events
            for n in range(5):  # faster than the stream can send: no await in between
                bus.publish(RuntimeEvent(type=EventType.STEP, at=bus.now(), actor_id=f"x{n}", kind="travel"))
            messages = [await stream.next() for _ in range(4)]
            assert [m["event"] for m in messages] == ["actor.step", "actor.step", "lagged", "snapshot"]
            assert messages[2]["data"]["detail"] == {"dropped": 3}
