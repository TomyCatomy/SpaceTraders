"""supply_market: the loss cap counts stock bought and not sold, and the counters follow the running lots."""
from types import SimpleNamespace

from support.supply_market import D4, plan, run, world

from actors.market_drop import SellAtMarketState
from actors.supply import BuyGoodState
from actors.supply_market.haul import _inflight
from runtime.state import Status


async def test_the_cap_holds_back_the_lots_that_would_lose_past_it():
    server = world(sell=20, ships=2)  # every lot loses about 800
    start = server.credits
    final, _ = await run(server, plan(units=400, buyers=["SHIP-2"], max_loss_per_unit=100, max_total_loss=2000))
    assert final.status is Status.DONE, final.last_error
    assert 0 < final.sold < 400 and "max_total_loss 2000" in final.reason
    assert start - server.credits <= 2000  # without the projection the next two lots were bought: 3,200 lost


def test_the_counters_add_what_the_running_batches_did_lot_by_lot():
    state = plan(units=70)
    haul = state.haul_state([])
    haul.acquired, haul.earned, haul.delivered = 40, 3000, 40
    haul.live = {"acquired": 15, "delivered": 15, "earned": 1215}
    state.sub = haul
    assert state.live_counts() == {"acquired": 55, "delivered": 55, "earned": 4215, "sold": 55}


def test_inflight_counts_the_buys_and_sales_of_a_running_batch(monkeypatch):
    haul = plan(units=70).haul_state([])
    haul.batches = {"B1": object()}
    buying = BuyGoodState(ship="SHIP-1", good="IRON_ORE", at="X", units=40, start_held=0, held=15)
    selling = SellAtMarketState(ship="SHIP-1", market=D4, good="IRON_ORE", dropped=15, earned=1215)
    batch = SimpleNamespace(finished=False, sub=None)
    nodes = [buying, selling]
    ctx = SimpleNamespace(supervisor=SimpleNamespace(get=lambda _id: batch))
    monkeypatch.setattr("actors.supply_market.haul.history", lambda _live: nodes)
    assert _inflight(ctx, haul) == {"acquired": 15, "delivered": 15, "earned": 1215}
