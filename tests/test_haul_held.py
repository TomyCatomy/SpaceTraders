"""Goods the freighter keeps: their cost comes from the ledger, and it trades on with the room left."""
from datetime import UTC, datetime

from support.explore import market
from support.haul import FREIGHTER, A, H, controller, finished, haul_hq, server, ticking

from scripts.common.haul.cost import fill_costs
from scripts.common.haul.record import Haul

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _haul() -> Haul:
    return Haul(ship=FREIGHTER, buy=None, sell="", goods=["IRON"], expected=0, actual=0, requests=0, started_at=NOW,
                finished_at=NOW)


async def test_unknown_cost_is_read_from_the_ships_own_purchases(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        actor, refused = await hq.start_leg({"kind": "sequence", "ship": FREIGHTER, "steps": [
            {"kind": "travel", "ship": FREIGHTER, "dest": market(A), "dock": True, "allow_jump": True},
            {"kind": "acquire_buy", "ship": FREIGHTER, "good": "IRON", "units": 100, "at": market(A)}]})
        assert refused is None, refused
        await finished(hq, actor)

        haul = _haul()
        await fill_costs(hq, haul, {"IRON": 100, "GOLD": 3})

    assert haul.paid == {"IRON": 100}  # GOLD was never bought: its cost stays unknown


async def test_goods_no_market_takes_within_the_cap_ride_along_on_another_trade(tmp_path):
    found = server()
    found.add_good(market(H), "COPPER", "IMPORT", price=60, volume=100, sell=50)
    found.ships[FREIGHTER].cargo["COPPER"] = 100
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path)
        script.state.open[FREIGHTER] = _haul().model_copy(update={"goods": ["COPPER"], "paid": {"COPPER": 1_000}})
        await ticking(script, lambda: script.state.legs)
        leg = script.state.legs[FREIGHTER]
        assert (leg.side, leg.goods) == ("buy", ["IRON"])

        await ticking(script, lambda: not script.state.legs and not found.ships[FREIGHTER].cargo.get("IRON")
                      and FREIGHTER in script.state.open)
        sold = {e.good for e in await script.hq.ledger(kind="SELL")}
        haul = script.state.open[FREIGHTER]

    assert sold == {"IRON"} and found.ships[FREIGHTER].cargo["COPPER"] == 100
    assert haul.paid == {"COPPER": 1_000, "IRON": 100} and haul.goods == ["COPPER", "IRON"]
    assert haul.plan is None and script.state.hauls == []
