"""Selling with a floor, end to end: a price collapsed on arrival or mid-sale moves the rest on; nothing is stuck."""
from contextlib import asynccontextmanager

from support.explore import market
from support.haul import FREIGHTER, SECOND, A, H, M, controller, finished, haul_hq, sales, ticking, two_buyers

from harness.fake_server import FakeServer


@asynccontextmanager
async def buying(found: FakeServer, tmp_path):
    """The script with its purchase under way, planned to sell at the first importer."""
    async with haul_hq(found) as hq:
        actor, refused = await hq.start_leg({"kind": "fetch_market", "system": H, "waypoint": SECOND})
        assert refused is None, refused
        await finished(hq, actor)
        script = controller(hq, found, tmp_path)
        await ticking(script, lambda: script.state.legs)
        assert (script.state.legs[FREIGHTER].side, script.state.legs[FREIGHTER].sell) == ("buy", M)
        yield script


def done(script, found: FakeServer):
    return lambda: script.state.hauls and not found.ships[FREIGHTER].cargo.get("IRON")


async def test_a_price_collapsed_on_arrival_is_not_sold_at(tmp_path):
    found = two_buyers()
    async with buying(found, tmp_path) as script:
        found.waypoints[M].goods["IRON"].sell = 1
        await ticking(script, done(script, found))
        sold = await sales(script)

    haul = script.state.hauls[0]
    assert list(sold) == [SECOND] and haul.refused == [M] and haul.tries == 1
    assert haul.actual > 0 and len(script.state.hauls) == 1


async def test_a_price_that_collapses_under_our_sales_sends_the_rest_elsewhere(tmp_path):
    found = two_buyers()
    async with buying(found, tmp_path) as script:
        found.waypoints[M].goods["IRON"].sell_step = 399
        await ticking(script, done(script, found))
        sold = await sales(script)

    assert sold[M] == 100 and sold[SECOND] > 0  # one transaction, then away
    assert script.state.hauls[0].refused == [M]


def collapse(found: FakeServer, price: int, *also: str) -> None:
    for where in (M, SECOND, *also):
        found.waypoints[where].goods["IRON"].sell = price
        found.waypoints[where].goods["IRON"].sell_step = 1


async def test_within_the_cap_the_goods_go_under_cost_and_never_lower(tmp_path):
    found = two_buyers()
    async with buying(found, tmp_path) as script:
        collapse(found, 95)  # bought at 100 and up
        await ticking(script, done(script, found))
        prices = [e.amount / e.units for e in await script.hq.ledger(kind="SELL")]
        cost = script.state.hauls[0].paid["IRON"]

    assert prices and min(prices) >= 0.9 * cost and script.state.hauls[0].actual < 0


async def test_under_the_cap_the_goods_stay_aboard_until_a_price_comes_back(tmp_path):
    found = two_buyers()
    async with buying(found, tmp_path) as script:
        collapse(found, 30, market(A))  # the buy market pays too little as well
        await ticking(script, lambda: "holding" in script.state.notes.get(FREIGHTER, ""))
        aboard = found.ships[FREIGHTER].cargo["IRON"]
        calls = len(found.calls)
        for _ in range(20):
            await script.tick()

        assert aboard > 0 and len(found.calls) == calls  # waiting costs no request
        assert await sales(script) == {} and not script.state.legs and script.state.open[FREIGHTER].paid

        collapse(found, 400)
        actor, refused = await script.hq.start_leg({"kind": "fetch_market", "system": H, "waypoint": SECOND})
        assert refused is None, refused
        await finished(script.hq, actor)
        script.state.avoid.clear()  # the pause after a look under the cap is over
        await ticking(script, done(script, found))
        sold = await sales(script)

    assert sum(sold.values()) == aboard and script.state.hauls[0].actual > 0
