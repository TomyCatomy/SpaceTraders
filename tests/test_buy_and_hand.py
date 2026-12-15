"""Buying ships and handing each straight to its user (BuyShipsOrder `then`): never idle for the dispatcher."""
import pytest
from pydantic import ValidationError
from support.allocation import HOLD, start_pool
from support.buy_and_hand import (
    STAY_A1,
    bought,
    dispatcher_state,
    holders,
    order,
    order_done,
    running,
    to_y2,
    until,
)
from support.buy_ships import A1, MINER, T0, Y1, world

from actors.buy_ships import BuyShipsState
from actors.dispatcher import DispatcherState
from actors.dispatcher.choose import _idle, _unseen
from actors.jobs import ShipInfo
from runtime.control import BuyShipsOrder, CancelActor, ErrorKind, parse_command
from runtime.store import StateStore


async def test_without_then_the_dispatcher_takes_the_new_ship():
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        assert (await dispatcher.execute(order())).ok
        await until(lambda: bought(server) and to_y2(store, bought(server)[0]))
    [ship] = bought(server)
    assert to_y2(store, ship)  # the trap works: an idle drone is sent to Y2


async def test_a_bought_ship_starts_its_job_and_never_gets_the_dispatchers():
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        result = await dispatcher.execute(order(then=STAY_A1))
        assert result.ok, result.error
        await until(lambda: order_done(dispatcher) and bought(server)
                    and server.ships[bought(server)[0]].location == A1)
        [ship] = bought(server)
        assert holders(supervisor, ship) == ["stay"] and not to_y2(store, ship)
        [view] = dispatcher.orders(finished=True)
        handed = view["bought"][0]["handed"]
        assert handed["to"] == "job" and handed["job"] == "station" and handed["actor_id"] in dispatcher_state(
            dispatcher).assignments[ship].actor_id
        assert dispatcher_state(dispatcher).handovers == {} and ship not in dispatcher_state(dispatcher).held
        assert dispatcher.orders() == []  # nothing open


async def test_hold_keeps_the_ship_for_the_operator():
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        assert (await dispatcher.execute(order(then={"hold": True}))).ok
        await until(lambda: order_done(dispatcher))
        [ship] = bought(server)
        dispatcher.rescan()
        await until(lambda: ship in dispatcher_state(dispatcher).ships)
        assert ship in dispatcher_state(dispatcher).held and holders(supervisor, ship) == []
        assert not to_y2(store, ship)
        assert dispatcher.orders(finished=True)[0]["bought"][0]["handed"]["to"] == "held"


async def test_a_list_hands_ships_in_purchase_order():
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-2"])
        then = [{"actor": pool}, {"hold": True}]
        assert (await dispatcher.execute(order(count=2, then=then))).ok
        await until(lambda: order_done(dispatcher))
        first, second = [b["symbol"] for b in dispatcher.orders(finished=True)[0]["bought"]]
        assert supervisor.get(pool).ships == ["SHIP-2", first]
        assert holders(supervisor, first) == ["multi_ship", "test_pool_hold"]
        assert second in dispatcher_state(dispatcher).held and holders(supervisor, second) == []
        assert not to_y2(store, first) and not to_y2(store, second)


async def test_a_receiver_that_ended_before_the_purchase_leaves_the_ship_held():
    server, store = world(), StateStore.in_memory()
    async with running(server, store) as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-2"])
        assert (await dispatcher.execute(order(then={"actor": pool}))).ok
        assert (await dispatcher.execute(CancelActor(actor_id=pool))).ok  # SHIP-1 is still on its way to Y1
        await until(lambda: order_done(dispatcher))
        [ship] = bought(server)
        handed = dispatcher.orders(finished=True)[0]["bought"][0]["handed"]
        assert handed["to"] == "held" and "has ended" in handed["reason"]
        assert ship in dispatcher_state(dispatcher).held and not to_y2(store, ship)


@pytest.mark.parametrize("then, kind, message", [
    ({"job": "no_such_job"}, ErrorKind.INVALID, "unknown job kind"),
    ({"actor": "nope"}, ErrorKind.NOT_FOUND, "no actor nope"),
    ({"actor": "DISPATCHER"}, ErrorKind.CONFLICT, "does not take ships"),
    ({"actor": "POOL", "role": "transport"}, ErrorKind.INVALID, "without a role"),
])
async def test_a_bad_then_is_refused_before_anything_is_bought(then, kind, message):
    server = world()
    async with running(server) as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-2"], template=HOLD)
        names = {"DISPATCHER": dispatcher.actor_id, "POOL": pool}
        if "actor" in then:
            then = {**then, "actor": names.get(then["actor"], then["actor"])}
        result = await dispatcher.execute(order(then=then))
        assert not result.ok and result.error_kind is kind and message in result.error
        unknown = await dispatcher.execute(order(ship="SHIP-9", then={"hold": True}))
        assert unknown.error_kind is ErrorKind.NOT_FOUND
        assert dispatcher.orders() == [] and bought(server) == [] and server.credits == 300_000


async def test_one_order_at_a_time_and_the_order_command_parses():
    server = world()
    async with running(server) as (supervisor, dispatcher):
        assert (await dispatcher.execute(order(then={"hold": True}))).ok
        second = await dispatcher.execute(order(ship="SHIP-2", then={"hold": True}))
        assert not second.ok and second.error_kind is ErrorKind.CONFLICT
    command = parse_command({"type": "buy_ships", "ship_type": MINER, "then": {"job": "station", "params": {}}})
    assert isinstance(command, BuyShipsOrder) and command.then.job == "station"
    with pytest.raises(ValidationError):  # a list must have one entry per ship
        BuyShipsOrder(ship_type=MINER, count=2, then=[{"hold": True}])
    with pytest.raises(ValidationError):
        BuyShipsOrder(ship_type=MINER, then={"hold": True, "job": "x"})


def test_ships_a_buyer_has_not_listed_yet_are_not_idle():
    buyer = BuyShipsState(order={MINER: 1}, then={"hold": True}, before=["A"], shipyard=Y1)
    state = dispatcher_state_with(["A", "B"])
    assert _unseen(state, [buyer]) == {"B"}  # B may be its lost purchase
    assert _unseen(state, [BuyShipsState(order={MINER: 1}, before=["A"])]) == frozenset()  # no then: no claim
    assert sorted(_idle(state, {}, T0, _unseen(state, [buyer]))) == ["A"]
    assert buyer.claims() == {"buy_ships"}


def dispatcher_state_with(ships: list[str]) -> DispatcherState:
    return DispatcherState(ships={s: ShipInfo(symbol=s, role="EXCAVATOR", frame="F", system="X1-TEST", waypoint=Y1,
                                              nav_status="DOCKED") for s in ships})

