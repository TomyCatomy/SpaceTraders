"""Limited buyers at one market take turns (actors/supply/turns.py), so none buys on a price another just moved."""
import asyncio
from enum import StrEnum
from typing import Literal

import httpx

from actors.supply import BuyGoodState, trade_lease
from harness.crash import assert_crash_safe, make_api
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

A1, S1 = "X1-TEST-A1", "X1-TEST-S1"
CREDITS = 100_000


def world() -> FakeServer:
    """SHIP-1 and SHIP-2 at A1, 30 from S1, which sells IRON_ORE at 40, 15 a lot, +5 per lot bought."""
    server = FakeServer(credits=CREDITS)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=40, volume=15, price_step=5)
    for ship in ("SHIP-1", "SHIP-2"):
        server.add_ship(ship, A1)
    return server


class PairPhase(StrEnum):
    SPAWN = "SPAWN"
    DONE = "DONE"


class BuyerPairState(BaseState):
    """Spawns two buyers that arrive at S1 together, each after 15 units at no more than `limit`."""
    kind: Literal["test_buyer_pair"] = "test_buyer_pair"
    phase: PairPhase = PairPhase.SPAWN
    limit: int = 44  # only the first lot (40; the next costs 45)
    ended: list[Status] = []  # how the buyers ended


async def pair_spawn(s: BuyerPairState, ctx: StepContext) -> Outcome:
    return Spawn([BuyGoodState(ship=ship, good="IRON_ORE", at=S1, units=15, stop_above=s.limit)
                  for ship in ("SHIP-1", "SHIP-2")], then=PairPhase.DONE)


async def pair_done(s: BuyerPairState, ctx: StepContext) -> Outcome:
    s.ended = [child.status for child in s.spawned]
    return None


class BuyerPair(Actor[BuyerPairState]):
    State = BuyerPairState
    steps = {PairPhase.SPAWN: pair_spawn, PairPhase.DONE: pair_done}


def slow(server: FakeServer) -> httpx.MockTransport:
    """Requests that take a few loop turns, as real ones do: both ships' market reads are out before a purchase."""
    async def handle(request: httpx.Request) -> httpx.Response:
        for _ in range(20):
            await asyncio.sleep(0)
        return server.handle(request)
    return httpx.MockTransport(handle)


async def test_buyers_arriving_together_never_buy_past_their_limit():
    server = world()
    async with Supervisor(StepContext(make_api(slow(server)), server.clock), StateStore.in_memory()) as supervisor:
        state = BuyerPairState()
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE and final.ended == [Status.DONE, Status.DONE], final.last_error
    gained = sorted(server.ships[ship].cargo.get("IRON_ORE", 0) for ship in ("SHIP-1", "SHIP-2"))
    assert gained == [0, 15]  # the second saw 45 after the first lot and stopped
    assert CREDITS - server.credits == 15 * 40  # nobody paid 45


async def test_the_turn_is_taken_before_the_read_and_given_back_when_done():
    state = BuyGoodState(ship="SHIP-1", good="IRON_ORE", at=S1, units=15, stop_above=44, trading=True)
    assert trade_lease(S1, "IRON_ORE") in state.claims()
    assert trade_lease(S1, "IRON_ORE") not in state.model_copy(update={"status": Status.DONE}).claims()
    assert trade_lease(S1, "IRON_ORE") not in BuyGoodState(ship="SHIP-1", good="IRON_ORE", at=S1, units=5).claims()


async def test_taking_turns_is_crash_safe():
    # Both lots within the limit, so the outcome does not depend on which ship's turn comes first.
    await assert_crash_safe(world, lambda: BuyerPairState(limit=45))
