"""A ship bought straight into a running extraction as a transport."""
from support.buy_and_hand import dispatcher_state, holders, order_done, until
from support.buy_ships import HAULER, HAULER_SPEC
from support.dispatcher import policy, settle
from support.extraction import A1, extraction, seed, world

from actors.dispatcher import Dispatcher
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.control import BuyShipsOrder, ErrorKind
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def test_a_ship_bought_for_an_extraction_joins_it_as_a_transport():
    server, store = world(), StateStore.in_memory()
    server.add_shipyard(A1, HAULER, price=50_000, **HAULER_SPEC)
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server))
    async with Supervisor(ctx, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        state = extraction(max_trips=50)
        supervisor.add(state)
        no_role = await dispatcher.execute(BuyShipsOrder(ship_type=HAULER, shipyard=A1,
                                                         then={"actor": state.actor_id}))
        assert no_role.error_kind is ErrorKind.INVALID and "needs a role" in no_role.error
        then = {"actor": state.actor_id, "role": "transport"}
        result = await dispatcher.execute(BuyShipsOrder(ship_type=HAULER, shipyard=A1, then=then))
        assert result.ok, result.error
        await until(lambda: order_done(dispatcher), limit=200_000)  # a ship of ours is docked at A1: no trip
        [view] = dispatcher.orders(finished=True)
        ship = view["bought"][0]["symbol"]
        assert view["bought"][0]["handed"] == {"to": "extraction", "actor_id": state.actor_id, "job": None,
                                               "reason": None}
        assert supervisor.get(state.actor_id).transports == ["T1", ship]
        assert holders(supervisor, ship) == ["extraction"] and ship not in dispatcher_state(dispatcher).held
