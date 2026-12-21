"""BuyShips' default: the cheapest known source across systems (jumping there, several jumps if need be)."""
from support.cheapest import A1, FAR, G1, G2, G3, M2, MINER, NB, Y1, Y3, new_ships, seeded, three_systems

from actors.buy_ships import BuyShipsState, order_view
from actors.jump import JumpLink, jump_path
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


async def run(state: BuyShipsState, priced=(Y1, M2, Y3)):
    server = three_systems()
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=seeded(priced))
    assert final.status is Status.DONE, final.last_error
    return server, final


async def test_the_cheapest_yard_two_jumps_away_is_chosen_by_default():
    server, final = await run(BuyShipsState(order={MINER: 1}))
    assert final.anywhere and final.yards == {MINER: Y3} and final.ship == "SHIP-1"
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G3)]
    assert list(new_ships(server).values()) == [Y3] and final.spent == 20_000
    ranked = order_view(final)["sources"][MINER]
    assert [(c["shipyard"], c["price"], c["presence"]) for c in ranked] == [
        (Y3, 20_000, "SHIP-1"), (M2, 40_000, "SHIP-1"), (Y1, 60_000, "SHIP-1")]
    assert ranked[0]["presence_trip"]["jumps"] == 2 and ranked[0]["presence_trip"]["via"] == [G2, G3]
    assert ranked[0]["presence_trip"]["antimatter"] == 10_000 and ranked[0]["total"] == 20_000  # no delivery


async def test_an_explicit_shipyard_keeps_the_old_behaviour():
    server, final = await run(BuyShipsState(order={MINER: 1}, shipyard=Y1))
    assert not final.anywhere and final.sources == {} and server.jumps == []
    assert list(new_ships(server).values()) == [Y1] and final.spent == 60_000


async def test_a_given_system_keeps_the_choice_within_it():
    server, final = await run(BuyShipsState(order={MINER: 1}, system="X1-TEST"))
    assert not final.anywhere and server.jumps == [] and list(new_ships(server).values()) == [Y1]


async def test_delivery_prefers_the_dearer_yard_near_where_the_ship_is_needed():
    server, final = await run(BuyShipsState(order={MINER: 1}, delivery=True, deliver_to=Y1))
    assert final.yards == {MINER: Y1} and server.jumps == []
    best, *rest = final.sources[MINER]
    assert best.shipyard == Y1 and best.delivery_trip.jumps == 0 and best.total < rest[0].total
    far = next(c for c in final.sources[MINER] if c.shipyard == Y3)
    assert far.delivery_trip.via == [G2, G1] and far.delivery_trip.antimatter == 10_000
    assert far.total == 20_000 + far.presence_trip.cost + far.delivery_trip.cost
    assert far.delivery_trip.time_credits == round(far.delivery_trip.seconds * 20)  # DELIVERY_TIME_VALUE


async def test_yards_without_a_known_price_are_skipped():
    server, final = await run(BuyShipsState(order={MINER: 1}), priced=(Y1, M2))
    assert final.yards == {MINER: M2} and [c.shipyard for c in final.sources[MINER]] == [M2, Y1]
    assert server.jumps == [("SHIP-1", G1, G2)] and list(new_ships(server).values()) == [M2]


async def test_with_no_known_price_anywhere_the_home_system_is_read_as_before():
    server, final = await run(BuyShipsState(order={MINER: 1}), priced=())
    assert final.sources == {} and server.jumps == [] and list(new_ships(server).values()) == [Y1]


async def test_a_cross_system_purchase_is_crash_safe():
    await assert_crash_safe(three_systems, lambda: BuyShipsState(order={MINER: 1}), cache=seeded())


def test_jump_path_takes_the_fewest_jumps_one_link_at_a_time():
    links = [JumpLink(origin=a, dest=b) for a, b in [(G1, G2), (G2, G1), (G2, G3), (G3, G2)]]
    assert [link.dest for link in jump_path(links, "X1-TEST", FAR)] == [G2, G3]
    assert jump_path(links, NB, NB) == [] and jump_path(links, "X1-TEST", FAR, max_jumps=1) is None
    assert jump_path(links, "X1-TEST", "X1-NOWHERE") is None
    assert A1 not in {link.origin for link in links}
