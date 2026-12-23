"""The planner of trades along a trip: what is bought where, within the room of every leg, and which stops pay."""
from actors.along import plan_deals, worthwhile
from actors.along.legs import riding, route
from actors.routing import Hop
from actors.trade import Quote
from actors.travel.lots import Lot
from runtime.clock import FakeClock

T0 = FakeClock().now()
A, B, C = "X1-T-A", "X1-T-B", "X1-T-C"


def quotes(*rows) -> dict:
    """(market, good, listing, buy, sell) rows, 10 units a transaction."""
    return {(m, g): Quote(market=m, good=g, listing=kind, purchase_price=buy, sell_price=sell, trade_volume=10, at=T0)
            for m, g, kind, buy, sell in rows}


KNOWN = quotes((A, "IRON", "EXPORT", 10, 8), (C, "IRON", "IMPORT", 60, 50),
               (B, "GOLD", "EXPORT", 100, 90), (C, "GOLD", "IMPORT", 200, 180))


def bought(deals) -> dict[tuple[str, int, int], int]:
    out = {}
    for d in deals:
        out[d.good, d.start, d.end] = out.get((d.good, d.start, d.end), 0) + d.units
    return out


def test_the_dearer_good_takes_the_shared_leg_and_the_other_the_rest():
    deals = plan_deals(KNOWN, [A, B, C], [30, 30], price_step=0)
    assert bought(deals) == {("GOLD", 1, 2): 30}  # GOLD earns 80 a unit on the leg IRON would share
    deals = plan_deals(KNOWN, [A, B, C], [60, 60], price_step=0)
    assert bought(deals) == {("GOLD", 1, 2): 30, ("IRON", 0, 2): 30}  # at most three transactions a side


def test_nothing_is_traded_that_loses_is_foreign_or_fuel():
    assert not plan_deals(KNOWN, [C, A], [40])  # the wrong way round
    assert not plan_deals(KNOWN, [A, C], [40], exclude={"IRON"})
    assert not plan_deals(quotes((A, "FUEL", "EXPORT", 1, 1), (C, "FUEL", "IMPORT", 9, 9)), [A, C], [40])


def test_our_own_buying_and_selling_move_the_price():
    deals = plan_deals(KNOWN, [A, C], [40], price_step=0.5)
    assert [(d.units, d.cost, d.revenue) for d in deals] == [(10, 100, 500), (10, 150, 250)]


def test_a_stop_must_add_at_least_the_threshold():
    plan = dict(quotes=KNOWN, stops=[A, B, C], room=[60, 60], price_step=0)
    assert len(bought(worthwhile(1, **plan))) == 2
    assert bought(worthwhile(2_000, **plan)) == {("GOLD", 1, 2): 30}  # A adds only 1,200
    assert worthwhile(10_000, **plan) == []
    assert bought(worthwhile(2_000, fixed={A}, **plan)) == {("GOLD", 1, 2): 30, ("IRON", 0, 2): 30}


def test_the_room_allows_for_fuel_bought_and_lots_riding():
    ahead = [Hop(waypoint=B, buy_fuel=6), Hop(waypoint=C, cargo_refuel=4)]
    stops, room = route(A, ahead, fuel=1, capacity=40, others=5)
    assert stops == [A, B, C] and room == [28, 28]
    held = [Lot(good="IRON", units=8, sell_at=B, bought_at=A), Lot(good="GOLD", units=2, sell_at=C, bought_at=A)]
    assert riding(room, stops, held) == [18, 26]
