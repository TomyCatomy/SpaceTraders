"""A slow HQ does not end the expand run: a read it does not answer in time is asked again, or its step skipped."""
import logging

import httpx
from support.expand import hooks, options
from support.expand_markets import rich_neighbour, serving
from support.explore import A
from support.hq import on_loop
from support.startup import InProcessHQ
from support.startup_kill import killed_when, trade_pools

from runtime.store import StateStore
from scripts.common.api import HqUnavailable
from scripts.common.controller import ScriptController
from scripts.common.progress import Record
from scripts.common.runtime import HqRuntime, SystemClock
from scripts.expand import run_expand


class SlowRoutes(InProcessHQ):
    """The first `slow` reads of each kind of `GET /prospects/trade` time out, as a busy HQ's do."""
    slow = 2

    def __init__(self, app, asked: dict[str, int]):
        super().__init__(app)
        self.asked = asked

    async def handle_async_request(self, request):
        if request.url.path == "/prospects/trade":
            kind = request.url.params["kind"]
            self.asked[kind] = self.asked.get(kind, 0) + 1
            if self.asked[kind] <= self.slow:
                raise httpx.ReadTimeout("slow", request=request)
        return await super().handle_async_request(request)


async def test_timed_out_route_reads_are_logged_and_the_run_still_trades(tmp_path, caplog):
    server, store, asked = rich_neighbour(), StateStore.in_memory(), {}
    run = options(tmp_path, settle_seconds=10_000_000.0, buy_traders=True)
    hook = hooks(server, store)
    hook.hq_serving, hook.hq_transport = serving(store), lambda app: SlowRoutes(app, asked)

    with caplog.at_level(logging.WARNING, logger="expand"), on_loop():
        await killed_when(lambda: any(s.kind == "trade" and s.rounds_done for s in store.load()),
                          run_expand, run, hook, server)

    assert asked["intra"] > SlowRoutes.slow and asked["inter"] >= 1
    assert f"the routes of {A} were not read: GET /prospects/trade: ReadTimeout" in caplog.text
    assert "routes between systems were not read" in caplog.text
    assert len(server.ships_of_frame("FRAME_SHUTTLE")) == 1 and len(trade_pools(store)) == 1


class _FailsOnce(ScriptController):
    ticks = 0

    async def tick(self) -> bool:
        self.ticks += 1
        if self.ticks == 1:
            raise HqUnavailable("GET /observation: ReadTimeout")
        return True


class _NoEvents:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass


class _Hq:
    def events(self, types):
        return _NoEvents()


async def test_any_unanswered_read_is_tried_again_on_the_next_tick():
    async def timeout(sub, seconds):
        raise TimeoutError

    controller = _FailsOnce(HqRuntime(_Hq(), SystemClock(), "AGENT"), Record(agent="AGENT", phase="X"), 60.0)
    await controller.run(timeout)
    assert controller.ticks == 2
