"""The haul script's timed reads: what it asks HQ for while a leg runs, and an HQ without the route."""
from dataclasses import replace
from datetime import UTC, datetime

from support.explore import market
from support.haul import CONFIG, FREIGHTER, A, H, controller, haul_hq, server, ticking

ON = replace(CONFIG, timed_reads=True)


async def test_the_next_decisions_markets_are_asked_for(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        asked = []

        async def record(owner, reads):
            asked.append((owner, reads))
            return True

        hq.want_reads = record
        script = controller(hq, found, tmp_path, lambda: ON)
        await ticking(script, lambda: script.state.legs and asked)

        owner, reads = asked[-1]
        leg = script.state.legs[FREIGHTER]
        assert owner == "haul" and {r["market"] for r in reads} >= {market(H)}
        arrive = max(f[4] for f in leg.flows if f[2] == "B")
        assert min(datetime.fromisoformat(r["by"]) for r in reads) >= datetime.fromtimestamp(arrive - 1, UTC)
        assert script.wanted._systems[FREIGHTER] >= {H}

        await ticking(script, lambda: script.state.hauls)
        assert {r["market"] for _, rs in asked for r in rs} >= {market(A), market(H)}


async def test_switched_off_or_without_the_route_it_hauls_as_before(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        calls = []

        async def refuse(owner, reads):
            calls.append(reads)
            return False

        hq.want_reads = refuse
        script = controller(hq, found, tmp_path, lambda: replace(CONFIG, timed_reads=False))
        await ticking(script, lambda: script.state.legs)
        assert calls == []
        script.settings = lambda: ON
        mine = [s for s in await hq.ships() if s.symbol == FREIGHTER]
        for _ in range(3):  # at one moment: refused once, then left alone for a while
            await script.wanted.publish(script.state, mine, ON, found.clock.now())
        assert len(calls) == 1
        await ticking(script, lambda: script.state.hauls)
        assert script.state.hauls[0].actual > 0
