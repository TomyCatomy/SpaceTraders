"""The haul script end to end: it takes a freighter out of a trade pool, hauls through a gate, and gives it back."""
from dataclasses import replace

from support.explore import market
from support.haul import CONFIG, FREIGHTER, A, H, controller, haul_hq, server, ticking


async def test_a_freighter_leaves_its_pool_and_hauls_through_the_gate(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        pool = await hq._post("/operations", {"kind": "trade", "ships": {"ship": [FREIGHTER]}})
        assert pool[0] == 201, pool[1]
        script = controller(hq, found, tmp_path)
        await ticking(script, lambda: script.state.hauls)

        haul = script.state.hauls[0]
        assert (haul.ship, haul.buy, haul.sell, haul.goods) == (FREIGHTER, market(A), market(H), ["IRON"])
        assert haul.actual > 0 and haul.expected > 0
        assert found.ships[FREIGHTER].location.startswith(H)
    text = (tmp_path / "haul.md").read_text()
    assert "per ship-hour" in text and market(H) in text


async def test_a_restarted_script_carries_on_with_the_leg_under_way(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        first = controller(hq, found, tmp_path)
        await ticking(first, lambda: first.state.legs)
        started = first.state.legs[FREIGHTER].actor_id

        second = controller(hq, found, tmp_path)
        assert second.state.legs[FREIGHTER].actor_id == started
        await ticking(second, lambda: second.state.hauls)

    assert second.state.hauls[0].actual > 0


async def test_switched_off_it_starts_nothing_and_releases_the_ship(tmp_path):
    found, cfg = server(), [CONFIG]
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path, lambda: cfg[0])
        await ticking(script, lambda: script.state.legs)
        cfg[0] = replace(CONFIG, enabled=False)

        await ticking(script, lambda: not script.state.legs)
        assert await script.tick() is False
        ship = next(s for s in await hq.ships() if s.symbol == FREIGHTER)

    assert ship.state == "idle" and not script.state.taken and len(script.state.hauls) <= 1


async def test_a_ship_an_operator_holds_is_neither_hauled_with_nor_released(tmp_path):
    found, cfg = server(), [CONFIG]
    async with haul_hq(found) as hq:
        assert await hq.hold([FREIGHTER])
        script = controller(hq, found, tmp_path, lambda: cfg[0])
        for _ in range(3):
            await script.tick()
        cfg[0] = replace(CONFIG, enabled=False)
        await script.tick()
        ship = next(s for s in await hq.ships() if s.symbol == FREIGHTER)

    assert ship.state == "held" and not script.state.legs


async def test_antimatter_bought_as_cargo_is_sold_like_any_good(tmp_path):
    """Live, the script did not count ANTIMATTER as cargo: two loads (1.9M) were bought and never sold."""
    found = server()
    found.add_good(market(A), "ANTIMATTER", "EXPORT", price=5_000, volume=40)
    found.add_good(market(H), "ANTIMATTER", "IMPORT", price=7_500, volume=40, sell=7_000)
    found.ships[FREIGHTER].cargo["ANTIMATTER"] = 80
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path)
        await ticking(script, lambda: script.state.legs)
        assert (script.state.legs[FREIGHTER].side, script.state.legs[FREIGHTER].goods) == ("sell", ["ANTIMATTER"])
        await ticking(script, lambda: script.state.hauls)

    assert script.state.hauls[0].actual > 0
