"""A big leg on an old buy price waits for a read of it, for a bounded time."""
from dataclasses import replace

from support.explore import market
from support.haul import CONFIG, FREIGHTER, A, controller, haul_hq, server, ticking

from scripts.common.haul.check import OWNER
from scripts.common.haul.wanted_hq import WantedStatus

CHECKED = replace(CONFIG, check_profit=10_000, check_age=3600.0, check_wait=180.0, timed_reads=False)


class Asks:
    """HQ's two routes of the timed reads, answering what the test says."""

    def __init__(self, hq, taken: bool = True):
        self.taken, self.bodies, self.status = taken, [], {}
        hq.want_reads, hq.wanted_status = self.want, self.stand

    async def want(self, owner, reads):
        assert owner == OWNER
        self.bodies.append(reads)
        return self.taken

    async def stand(self):
        return self.status


async def waiting(hq, found, tmp_path, config=CHECKED):
    """A script whose freighter has just seen a big leg on a price two hours old."""
    found.clock.advance(2 * 3600)
    script = controller(hq, found, tmp_path, lambda: config)
    await ticking(script, lambda: script.state.checks or script.state.legs)
    return script


async def test_it_waits_and_goes_once_the_price_is_read(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        asks = Asks(hq)
        script = await waiting(hq, found, tmp_path)
        assert not script.state.legs and script.pause() == CHECKED.sale_tick_seconds
        assert [r["market"] for r in asks.bodies[-1]] == [market(A)] and asks.bodies[-1][0]["required"]

        asks.status = {market(A): WantedStatus(market=market(A), fresh=False, probe="SEEN-X1-A")}
        found.clock.advance(60)
        await script.tick()
        assert not script.state.legs  # a probe is on its way

        asks.status = {market(A): WantedStatus(market=market(A), fresh=True)}
        await script.tick()
        assert script.state.legs[FREIGHTER].side == "buy"
        assert not script.state.checks and asks.bodies[-1] == []


async def test_nobody_to_read_it_or_a_probe_too_slow_ends_the_wait(tmp_path):
    for probe, wait in ((None, 40), ("SEEN-X1-A", 200)):
        found = server()
        async with haul_hq(found) as hq:
            asks = Asks(hq)
            (tmp_path / str(wait)).mkdir()
            script = await waiting(hq, found, tmp_path / str(wait))
            asks.status = {market(A): WantedStatus(market=market(A), fresh=False, probe=probe)}
            await script.tick()
            assert not script.state.legs

            found.clock.advance(wait)
            await script.tick()

            leg = script.state.legs[FREIGHTER]
            assert leg.side == "buy" and leg.discounted < leg.expected  # still on the old price


async def test_no_wait_where_hq_takes_no_asks_or_the_leg_is_small(tmp_path):
    for n, (config, taken) in enumerate(((CHECKED, False), (replace(CHECKED, check_profit=10**9), True))):
        found = server()
        async with haul_hq(found) as hq:
            asks = Asks(hq, taken)
            (tmp_path / str(n)).mkdir()
            script = await waiting(hq, found, tmp_path / str(n), config)
            assert script.state.legs[FREIGHTER].side == "buy" and not script.state.checks
            assert len(asks.bodies) == (0 if taken else 1)
