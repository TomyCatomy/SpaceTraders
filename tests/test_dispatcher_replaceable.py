"""What `replace` refuses, and how it says to free the ship."""
import pytest
from support.allocation import start_pool
from support.dispatcher import wait_for
from support.hq import running_hq

from actors.dispatcher.replaceable import NotReplaceable, replaceable
from runtime.leases import ship_lease


async def test_a_ship_run_by_a_pool_copy_is_refused_naming_the_pool():
    async with running_hq() as hq:
        pool = await start_pool(hq.dispatcher, ["SHIP-1"])

        def held_by_a_copy() -> bool:
            holders = hq.supervisor.leases.holders(ship_lease("SHIP-1"))
            return any(hq.supervisor.get(h).parent_id == pool for h in holders)
        await wait_for(held_by_a_copy)
        with pytest.raises(NotReplaceable, match=f"is in pool {pool}: take it out"):
            replaceable(hq.supervisor, hq.dispatcher._dispatcher_state(), "SHIP-1")
