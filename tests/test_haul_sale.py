"""Selling with a floor, end to end: a price collapsed on arrival or mid-sale moves the rest on; nothing is stuck."""
from contextlib import asynccontextmanager

from support.explore import market
from support.haul import FREIGHTER, H, controller, finished, haul_hq, server, ticking

from harness.fake_server import FakeServer

M, SECOND = market(H), f"{market(H)}2"


def two_buyers() -> FakeServer:
    """`server()` with a second IRON importer in H, paying 300 to the first one's 400."""
    found = server()
    found.add_waypoint(SECOND, 70, 0)
    found.add_good(SECOND, "IRON", "IMPORT", price=320, volume=100, sell=300)
    found.add_ship("SEEN-2", SECOND, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0, cargo_capacity=0)
    return found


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


async def sales(script) -> dict[str, int]:
    """market -> units sold there."""
    found: dict[str, int] = {}
    for e in await script.hq.ledger(kind="SELL"):
        found[e.waypoint] = found.get(e.waypoint, 0) + e.units
    return found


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


async def test_with_every_market_collapsed_the_goods_still_go(tmp_path):
    found = two_buyers()
    async with buying(found, tmp_path) as script:
        for where in (M, SECOND):
            found.waypoints[where].goods["IRON"].sell = 30
            found.waypoints[where].goods["IRON"].sell_step = 29
        await ticking(script, done(script, found))
        sold = await sales(script)

    assert sum(sold.values()) > 0 and not script.state.open and script.state.hauls[0].actual < 0
