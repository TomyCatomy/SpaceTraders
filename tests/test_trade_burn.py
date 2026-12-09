"""Trading with BURN: legs priced in both modes, trips valued at the plan's profit per second."""
from datetime import datetime, timezone

from support.trade import B1, S1, S2, order, seen_quotes, world

from actors.trade import Quote, plan_trades
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
# B (start, buy) -- 10 -- N (pays 80) ... F (60 away, pays 120). CRUISE: N per hour; BURN: F, whose long leg gains most.
COORDS = {"B": (0, 0), "N": (10, 0), "F": (60, 0)}


def quote(market, buy, sell, listing="IMPORT", good="COPPER"):
    return Quote(market=market, good=good, listing=listing, purchase_price=buy, sell_price=sell, trade_volume=10,
                 at=T0)


QUOTES = [quote("B", 50, 45, "EXPORT"), quote("N", 130, 80), quote("F", 200, 120),
          quote("B", 72, 64, "EXCHANGE", "FUEL")]


def plans(**kwargs):
    args = dict(free_cargo=40, credits=None, speed=30, fuel_capacity=400, price_step=0) | kwargs
    return plan_trades(QUOTES, COORDS, "B", **args)


def test_a_route_that_only_wins_with_burn():
    cruise = plans()
    assert [(p.sell_market, p.modes) for p in cruise] == [("N", ("CRUISE", "CRUISE")), ("F", ("CRUISE", "CRUISE"))]
    burn = plans(burn=True)
    assert [(p.sell_market, p.modes) for p in burn] == [("F", ("CRUISE", "BURN")), ("N", ("CRUISE", "BURN"))]
    far = burn[0]
    assert far.fuel == 120 and far.seconds == 40 + 5 and far.fuel_cost == 87  # 120 tank units at 72 per 100
    assert far.profit_per_hour > cruise[0].profit_per_hour and far.fuel_price == 72


def test_a_leg_too_long_to_burn_is_priced_in_cruise():
    best, far = plans(burn=True, fuel_capacity=100)  # BURN to F would take 120 of a 100 tank
    assert (best.sell_market, best.modes) == ("N", ("CRUISE", "BURN"))
    assert (far.sell_market, far.modes, far.fuel) == ("F", ("CRUISE", "CRUISE"), 60)


def test_burn_only_where_it_pays():
    # A margin of 1 per unit: 30 units earn 30, and BURN's extra fuel would eat it.
    quotes = [quote("B", 50, 45, "EXPORT"), quote("N", 60, 51), quote("B", 72, 64, "EXCHANGE", "FUEL")]
    [plan] = plan_trades(quotes, COORDS, "B", free_cargo=40, credits=None, speed=30, fuel_capacity=400, price_step=0,
                         burn=True)
    assert plan.modes == ("CRUISE", "CRUISE")


def thin_margin_world():
    """world() with COPPER selling for 52 at S1 and 51 at S2: a round earns about 31 credits in 69 s."""
    server = world()
    server.waypoints[S1].goods["COPPER"].sell = 52
    server.waypoints[S2].goods["COPPER"].sell = 51
    return server


async def test_a_profitable_round_burns_both_trips():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), order(quotes=seen_quotes(server)))
    assert final.status is Status.DONE, final.last_error
    assert [(dest, mode) for _, dest, mode, _ in server.flights] == [(B1, "BURN"), (S1, "BURN")]
    assert final.history[0].planned_seconds < 69  # priced in BURN (CRUISE: 32 + 32 + 5)


async def test_a_thin_round_cruises_although_burn_is_allowed():
    server = thin_margin_world()
    final, _ = await run_actor(server, StateStore.in_memory(), order(quotes=seen_quotes(server), min_profit=0,
                                                                       price_step=0))
    assert final.status is Status.DONE, final.last_error
    assert final.burn and final.profit == 60
    assert [(dest, mode) for _, dest, mode, _ in server.flights] == [(B1, "CRUISE"), (S1, "CRUISE")]


async def test_burning_and_cruising_rounds_are_crash_safe():
    await assert_crash_safe(world, lambda: order(quotes=seen_quotes(world())))
    await assert_crash_safe(thin_margin_world, lambda: order(quotes=seen_quotes(thin_margin_world()), min_profit=0,
                                                             price_step=0))

