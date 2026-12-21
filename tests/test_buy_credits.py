"""BuyGood waits for credits instead of failing (actors/supply/credits.py); the contract it buys for still completes."""
from datetime import timedelta

import httpx

from actors.cyclical import Prepare
from actors.deliver import DeliverContractState
from actors.supply import CREDITS_WAIT, BuyGood, BuyGoodState, DirectTradeSupplierState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore

A1, S1, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-D4"
BUY = "POST /my/ships/SHIP-1/purchase"
RICH_AFTER = timedelta(seconds=150)


def world(credits: int = 0, units: int = 20) -> FakeServer:
    """IRON_ORE at S1 costs 40 (15 per lot); contract C1 at D4 wants `units`. Credits arrive RICH_AFTER after start."""
    server = FakeServer(credits=credits)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", A1)
    server.contract("C1", ("IRON_ORE", D4, units), accepted=True)
    start, handle = server.clock.now(), server.handle

    def handle_with_income(request: httpx.Request) -> httpx.Response:
        if server.clock.now() - start >= RICH_AFTER and server.credits < 100_000:
            server.credits += 100_000
        return handle(request)
    server.handle = handle_with_income
    return server


def trade(units: int = 20) -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good="IRON_ORE", ship="SHIP-1", market=S1, units=units, pipeline=units,
                                    prepare=Prepare.INIT,
                                    dropoff=DeliverContractState(contract_id="C1", good="IRON_ORE"))


def buy(**kwargs) -> BuyGoodState:
    return BuyGoodState(ship="SHIP-1", good="IRON_ORE", at=S1, units=20, **kwargs)


async def test_a_buyer_without_credits_waits_and_the_contract_completes():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), trade())
    assert final.status is Status.DONE, final.last_error
    assert (final.acquired, final.dropped) == (20, 20)
    assert server.snapshot()["contracts"]["C1"] == (True, False, [20])
    assert server.calls.count(BUY) == 2  # nothing was ever refused: no purchase before the credits came


async def test_a_limited_buyer_waits_too_and_buys_what_it_can_afford():
    server = world(credits=45)  # one unit now, then short until the income arrives
    final, _ = await run_actor(server, StateStore.in_memory(), buy(paced=True))
    assert final.status is Status.DONE, final.last_error
    assert final.gained == 20
    assert server.calls.count(BUY) >= 2 and final.waiting_credits is False


async def test_the_waiting_buyer_is_parked_not_stalled():
    state = buy(waiting_credits=True, price_seen=40)
    assert "waiting for credits" in state.parked()
    assert buy().parked() is None
    assert CREDITS_WAIT >= timedelta(seconds=30)


def test_insufficient_credits_is_not_permanent_for_a_buyer():
    refused = httpx.HTTPStatusError("no", request=httpx.Request("POST", "http://x"),
                                    response=httpx.Response(400, json={"error": {"code": 4600, "message": "m"}}))
    assert not BuyGood.is_permanent(refused)
    other = httpx.HTTPStatusError("no", request=httpx.Request("POST", "http://x"),
                                  response=httpx.Response(400, json={"error": {"code": 4601, "message": "m"}}))
    assert BuyGood.is_permanent(other)


async def test_buy_good_waiting_for_credits_is_crash_safe():
    report = await assert_crash_safe(world, lambda: buy())
    assert report.scenarios == report.expected_scenarios


async def test_a_refused_purchase_is_retried_not_failed():
    server = world(credits=100_000)
    handle, refused = server.handle, []

    def refuse_once(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/purchase") and not refused:
            refused.append(request)  # the credits moved between the read and the buy
            return httpx.Response(400, json={"error": {"code": 4600, "message": "insufficient funds"}})
        return handle(request)
    server.handle = refuse_once
    final, _ = await run_actor(server, StateStore.in_memory(), buy())
    assert final.status is Status.DONE, final.last_error
    assert final.gained == 20 and len(refused) == 1
