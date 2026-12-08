"""Shared helpers of the multi_ship tests."""
import asyncio
from enum import StrEnum
from typing import Literal

from actors.cyclical import CyclicalState, Prepare
from actors.jobs import ShipInfo
from actors.multi_ship import (
    MultiShipControl,
    MultiShipState,
    ShipPrerequisites,
)
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.store import StateStore
from runtime.supervisor import Supervisor


class HoldPhase(StrEnum):
    PARK = "PARK"
    END = "END"


class WorkError(Exception):
    pass


class HoldState(BaseState):
    """Holds its ship until nudged, then ends DONE (or FAILED with `fail`). No API calls."""
    kind: Literal["test_pool_hold"] = "test_pool_hold"
    phase: HoldPhase = HoldPhase.PARK
    ship: str = ""
    fail: bool = False

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship else set()


async def hold_park(s: HoldState, ctx: StepContext) -> Outcome:
    s.awaiting_nudge = True
    return HoldPhase.END


async def hold_end(s: HoldState, ctx: StepContext) -> Outcome:
    if s.fail:
        raise WorkError("told to fail")
    return None


class Hold(Actor[HoldState]):
    State = HoldState
    steps = {HoldPhase.PARK: hold_park, HoldPhase.END: hold_end}

    @staticmethod
    async def reconcile(s: HoldState, ctx: StepContext) -> None:
        s.awaiting_nudge = s.phase is HoldPhase.END  # a reloaded copy keeps waiting for its nudge

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, WorkError)


class NoShipState(BaseState):
    kind: Literal["test_pool_no_ship"] = "test_pool_no_ship"
    phase: HoldPhase = HoldPhase.PARK


def ship(symbol: str, role: str = "HAULER", cargo: int = 40, mounts: list[str] | None = None) -> ShipInfo:
    return ShipInfo(symbol=symbol, role=role, frame="FRAME_LIGHT_FREIGHTER", system="X1-TEST",
                    waypoint="X1-TEST-A1", nav_status="DOCKED", cargo_capacity=cargo, fuel_capacity=100,
                    mounts=mounts or [])


FLEET = {s.symbol: s for s in [ship("H1"), ship("H2"), ship("H3"), ship("H4"),
                               ship("M1", role="EXCAVATOR", mounts=["MOUNT_MINING_LASER_II"]),
                               ship("TINY", cargo=0)]}


def supervisor_for(store: StateStore | None = None) -> Supervisor:
    server = FakeServer()
    return Supervisor(StepContext(make_api(server.transport()), server.clock), store or StateStore.in_memory())


async def spin(times: int = 50) -> None:
    for _ in range(times):
        await asyncio.sleep(0)


def control(supervisor: Supervisor) -> MultiShipControl:
    return MultiShipControl(supervisor, lambda: FLEET)


def pool(supervisor: Supervisor, actor_id: str) -> MultiShipState:
    return supervisor.get(actor_id)  # type: ignore[return-value]


def copies(supervisor: Supervisor, actor_id: str) -> dict[str, HoldState]:
    """ship -> the live state of its running copy."""
    out = {}
    for child_id in supervisor.store.children_of(actor_id):
        state = supervisor.get(child_id)
        if state is not None and not state.finished:
            out[state.ship] = state
    return out


def holders(supervisor: Supervisor, symbol: str) -> list[str]:
    return supervisor.leases.holders(ship_lease(symbol))


HAULERS = ShipPrerequisites(roles=["HAULER"], min_cargo_capacity=10)


def cycle() -> CyclicalState:
    """One cycle: an init part, then the task; each holds the ship until nudged."""
    return CyclicalState(ship="", prepare=Prepare.INIT, init=HoldState(), task=HoldState())
