"""Further stops of a haul leg in the same systems, and the wider search when nothing near pays."""
from dataclasses import replace

from support.explore import market
from support.haul import CONFIG, FREIGHTER, A, H, controller, finished, haul_hq, server, ticking

from actors.sequence import SequenceActor
from runtime.state import state_from_dict
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote, Ship
from scripts.common.haul.orders import buy_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.universe import Universe

CFG = HaulConfig(age_haircut=0.0, min_profit=1_000, max_stops=4, chain=1)
NOW = 100_000.0
SHIP = Ship("F1", "X1-H-M", 490, 30)


def universe(second: int = 20) -> Universe:
    """A exports IRON at one market and COPPER at another, `second` away; H imports each at its own market. Both far
    from the gates, and small tradeVolumes: one good does not fill the hold."""
    found = Universe()
    found.coords = {"X1-A-G": (0, 0), "X1-A-M": (500, 0), "X1-A-N": (500 + second, 0), "X1-H-G": (0, 0),
                    "X1-H-M": (500, 0), "X1-H-N": (520, 0)}
    found.set_gate("X1-H", "X1-H-G", {"X1-A": ("X1-A-G", 100)})
    found.set_gate("X1-A", "X1-A-G", {"X1-H": ("X1-H-G", 100)})
    found.set_market("X1-A-M", [Quote("X1-A-M", "IRON", "EXPORT", 1000, 900, 40, NOW)])
    found.set_market("X1-A-N", [Quote("X1-A-N", "COPPER", "EXPORT", 1000, 900, 40, NOW)])
    found.set_market("X1-H-M", [Quote("X1-H-M", "IRON", "IMPORT", 4200, 4000, 100, NOW)])
    found.set_market("X1-H-N", [Quote("X1-H-N", "COPPER", "IMPORT", 3200, 3000, 100, NOW)])
    return found


def best(found: Universe, cfg: HaulConfig = CFG):
    return Planner(found, Impact(cfg), cfg, NOW).purchases(SHIP, funds=10_000_000)[0]


def test_stops_at_neighbouring_markets_fill_more_of_the_hold():
    single, double = best(universe(), replace(CFG, max_stops=2)), best(universe())

    assert single.more == () and [lot.good for lot in single.lots] == ["IRON"]
    assert {double.buy, *double.more} == {"X1-A-M", "X1-A-N"} and double.sell in ("X1-H-M", "X1-H-N")
    assert {lot.good for lot in double.lots} == {"IRON", "COPPER"}
    assert {lot.market for lot in double.lots} == {"X1-A-M", "X1-A-N"}
    assert {flow.market for flow in double.flows} == {"X1-A-M", "X1-A-N", "X1-H-M", "X1-H-N"}
    assert sum(lot.units for lot in double.lots) > sum(lot.units for lot in single.lots)
    assert double.profit > single.profit and double.seconds > single.seconds


def test_a_stop_too_far_to_pay_for_its_time_is_not_taken():
    assert best(universe(second=100_000)).more == ()


def test_the_purchase_order_travels_to_each_stop_and_buys_its_goods_there():
    leg = best(universe())
    order = buy_order("F1", leg)

    assert isinstance(state_from_dict(order), SequenceActor.State)
    steps = [(s["kind"], s.get("dest") or s["at"]) for s in order["steps"]]
    assert steps == [("travel", leg.buy), ("acquire_buy", leg.buy),
                     ("travel", leg.more[0]), ("acquire_buy", leg.more[0])]


def test_farther_jumps_are_searched_only_when_nothing_near_pays_well():
    near = replace(CFG, max_jumps=0)

    assert not Planner(universe(), Impact(near), replace(near, widen_jumps=0), NOW).purchases(SHIP, 10_000_000)
    assert best(universe(), replace(near, widen_jumps=4)).via_buy


async def test_goods_of_two_markets_are_bought_and_sold_at_two_without_a_failed_try(tmp_path):
    second, other = f"{market(A)}2", f"{market(H)}2"
    found = server()
    for waypoint, near in ((second, market(A)), (other, market(H))):
        found.add_waypoint(waypoint, found.waypoints[near].x + 5, found.waypoints[near].y)
    found.add_good(market(A), "IRON", "EXPORT", price=100, volume=40)
    found.add_good(second, "COPPER", "EXPORT", price=100, volume=40)
    found.add_good(other, "COPPER", "IMPORT", price=320, volume=100, sell=300)
    for number, waypoint in enumerate((second, other)):
        found.add_ship(f"SEEN-{number}", waypoint, role="SATELLITE", frame="FRAME_PROBE", fuel=0, fuel_capacity=0,
                       cargo_capacity=0)
    async with haul_hq(found) as hq:
        for system, waypoint in ((A, second), (H, other)):
            actor, refused = await hq.start_leg({"kind": "fetch_market", "system": system, "waypoint": waypoint})
            assert refused is None, refused
            await finished(hq, actor)
        script = controller(hq, found, tmp_path, lambda: replace(CONFIG, max_stops=4))
        await ticking(script, lambda: script.state.hauls)
        sold = {(e.waypoint, e.good) for e in await script.hq.ledger(kind="SELL")}

    haul = script.state.hauls[0]
    assert sold == {(market(H), "IRON"), (other, "COPPER")} and not found.ships[FREIGHTER].cargo.get("COPPER")
    assert haul.tries == 0 and haul.also == [second] and haul.actual > 0
