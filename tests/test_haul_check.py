"""A big leg on old buy or sale prices waits for a read of them, for a bounded time."""
from dataclasses import replace

from support.explore import market
from support.haul import CONFIG, FREIGHTER, SECOND, A, H, M, controller, finished, haul_hq, server, ticking, two_buyers

from scripts.common.haul.check import OWNER
from scripts.common.haul.hq import Vessel
from scripts.common.haul.readable import readable
from scripts.common.haul.universe import Universe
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


def probing(probe: str | None) -> dict[str, WantedStatus]:
    return {m: WantedStatus(market=m, fresh=False, probe=probe) for m in (market(A), market(H))}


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
        assert [r["market"] for r in asks.bodies[-1]] == [market(A), market(H)] and asks.bodies[-1][0]["required"]

        asks.status = probing("SEEN-X1-A")
        found.clock.advance(60)
        await script.tick()
        assert not script.state.legs  # a probe is on its way

        asks.status = {m: WantedStatus(market=m, fresh=True) for m in (market(A), market(H))}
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
            asks.status = probing(probe)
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


async def test_a_sale_price_that_fell_sends_the_ship_elsewhere(tmp_path):
    found = two_buyers()
    async with haul_hq(found) as hq:
        asks = Asks(hq)
        read = {"kind": "fetch_market", "system": H, "waypoint": SECOND}
        await finished(hq, (await hq.start_leg(read))[0])
        script = await waiting(hq, found, tmp_path)
        assert M in {r["market"] for r in asks.bodies[-1]}

        found.add_good(M, "IRON", "IMPORT", price=130, volume=100, sell=110)  # others sold into it
        actor, _ = await hq.start_leg({"kind": "fetch_market", "system": H, "waypoint": M})
        await finished(hq, actor)
        asks.status = {m: WantedStatus(market=m, fresh=True) for m in (market(A), M, SECOND)}
        await script.tick()  # the check of the old pair is over: the new one's markets are asked for
        await script.tick()  # ... and read

        assert script.state.legs[FREIGHTER].sell == SECOND


async def test_recent_prices_are_not_asked_for(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        asks = Asks(hq)
        script = controller(hq, found, tmp_path, lambda: CHECKED)
        await ticking(script, lambda: script.state.checks or script.state.legs)
        assert script.state.legs and not asks.bodies


def test_readable_only_where_a_ship_is_or_a_probe_arrives_in_time():
    universe = Universe()
    universe.coords = {"X1-A-M": (0, 0), "X1-A-NEAR": (90, 0), "X1-A-FAR": (900, 0)}

    def vessel(at: str, hold: int = 0) -> Vessel:
        return Vessel(symbol="P", state="IDLE", registration_role="SATELLITE",
                      location={"system": "X1-A", "waypoint": at}, cargo={"capacity": hold, "units": 0})

    assert readable("X1-A-M", [vessel("X1-A-M", hold=80)], universe, 0)
    assert readable("X1-A-M", [vessel("X1-A-NEAR")], universe, 420)  # 45 + 250 + 15 s
    assert not readable("X1-A-M", [vessel("X1-A-NEAR")], universe, 180)
    assert not readable("X1-A-M", [vessel("X1-A-FAR")], universe, 420)
    assert not readable("X1-A-M", [vessel("X1-A-NEAR", hold=80)], universe, 420)  # not a probe: HQ sends none
