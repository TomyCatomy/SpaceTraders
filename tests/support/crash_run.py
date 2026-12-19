"""Shared helpers of the crash-replay tests that run a dispatcher: a process that stays dead after its crash."""
import asyncio

import httpx

from harness.crash import Crash, CrashingTransport
from support.buy_and_hand import until


class DeadAfterCrash(CrashingTransport):
    """Once crashed, the process is dead: no later request reaches the server."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.crash_at is not None and self.count > self.crash_at:
            raise Crash("dead")
        return await super().handle_async_request(request)


async def until_or_crash(supervisor, dispatcher, condition) -> None:
    """`until(condition)`, but raising what kills an actor (a Crash), as `settle` does."""
    poller = asyncio.ensure_future(until(condition))
    watcher = asyncio.ensure_future(supervisor.wait(dispatcher.actor_id))
    done, _ = await asyncio.wait({poller, watcher}, return_when=asyncio.FIRST_COMPLETED)
    for task in (poller, watcher):
        task.cancel()
    await asyncio.gather(poller, watcher, return_exceptions=True)
    (watcher if watcher in done else poller).result()
