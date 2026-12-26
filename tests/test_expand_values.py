"""Route lists are slow to get, so a tick reads a few and keeps them; the rest are estimated from the quote at once.
A read HQ answers with a 500 is tried again."""
from datetime import timedelta

import httpx
import pytest
from support.expand_ships import CFG, NOW

from scripts.common.api import HqUnavailable
from scripts.expand import ExpandProgress, hq
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.markets.depth import discounted
from scripts.expand.markets.look_types import SystemTrade
from scripts.expand.markets.values import set_values


class Routes:
    def __init__(self, fail=()):
        self.asked, self.fail = [], fail

    async def intra_routes(self, system, *spec):
        self.asked.append(system)
        if system in self.fail:
            raise HqUnavailable("GET /prospects/trade: ReadTimeout")
        return []


def systems(count: int) -> dict[str, SystemTrade]:
    return {f"X1-{i}": SystemTrade(f"X1-{i}", quote=100_000 + i) for i in range(count)}


async def _values(source, found, progress, at=NOW):
    await set_values(source, found, progress, at, CFG, (15, 40, 300))


async def test_a_few_are_read_a_tick_best_first_and_the_rest_estimated():
    source, found, progress = Routes(), systems(5), ExpandProgress(agent="A")
    await _values(source, found, progress)
    assert source.asked == ["X1-4", "X1-3", "X1-2"]
    assert found["X1-4"].values == () and found["X1-0"].values == (discounted(100_000, CFG),)
    await _values(source, found, progress)
    assert source.asked[3:] == ["X1-1", "X1-0"]
    await _values(source, found, progress, NOW + timedelta(seconds=CFG.route_age))
    assert len(source.asked) == 5 + CFG.route_reads


async def test_a_failed_read_keeps_the_estimate_and_a_pool_its_size():
    members = [{"ship": s, "role": "ship"} for s in ("T-1", "T-2")]
    trade = SystemTrade("X1-A", quote=100_000, pool=Operation(id="p", kind="trade", status="running", ships=members))
    await _values(Routes(fail={"X1-A"}), {"X1-A": trade}, ExpandProgress(agent="A"))
    assert trade.values == (discounted(100_000, CFG),) * 2


async def test_a_500_is_tried_again(monkeypatch):
    monkeypatch.setattr(hq, "RETRY_SECONDS", 0)
    for failures, answered in ((2, True), (3, False)):
        left = [500] * failures

        def serve(request):
            return httpx.Response(left.pop(), text="boom") if left else httpx.Response(200, json=[])

        client = ExpandHq("http://hq", httpx.MockTransport(serve))
        if answered:
            assert await client.explorations() == []
        else:
            with pytest.raises(HqUnavailable):
                await client.explorations()
        await client.close()
