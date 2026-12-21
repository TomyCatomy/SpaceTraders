"""Shared helpers of the pool loan tests: a lendable pool copy, a copy that may find no work, and a borrower."""
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal

from actors.fetch import FetchShipState
from actors.navigate import NavigateState
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, ShipRequest
from support.multi_ship import Hold, HoldState


class LoanHoldState(HoldState):
    """A pool copy that may be lent at any time (like a trade round with an empty hold)."""
    kind: Literal["test_loan_hold"] = "test_loan_hold"
    idle: bool = False  # ends out of work (as a trade run with no paying route)

    def lendable(self) -> bool:
        return True

    def out_of_work(self) -> bool:
        return self.idle


class LoanHold(Hold):
    State = LoanHoldState


WORK_FROM = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=5)  # FakeClock starts at 2026-01-01


class ChorePhase(StrEnum):
    LOOK = "LOOK"
    DECIDE = "DECIDE"
    DONE = "DONE"


class ChoreState(BaseState):
    """Reads its ship; before WORK_FROM there is no work (ends out of work), from then on it flies to `dest`."""
    kind: Literal["test_chore"] = "test_chore"
    phase: ChorePhase = ChorePhase.LOOK
    ship: str = ""
    dest: str = "X1-TEST-B2"
    ran_out: bool = False

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship else set()

    def out_of_work(self) -> bool:
        return self.ran_out


async def chore_look(s: ChoreState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship, max_age=None), then=ChorePhase.DECIDE)


async def chore_decide(s: ChoreState, ctx: StepContext) -> Outcome:
    if ctx.clock.now() < WORK_FROM:
        s.ran_out = True
        return None
    return Call(NavigateState(ship=s.ship, dest=s.dest), then=ChorePhase.DONE)


async def chore_done(s: ChoreState, ctx: StepContext) -> Outcome:
    return None


class Chore(Actor[ChoreState]):
    State = ChoreState
    steps = {ChorePhase.LOOK: chore_look, ChorePhase.DECIDE: chore_decide, ChorePhase.DONE: chore_done}


class BorrowPhase(StrEnum):
    ASK = "ASK"
    HOLD = "HOLD"
    END = "END"


class BorrowerState(BaseState):
    """Asks for `want` ships, holds them until nudged, then ends (and the dispatcher takes them back)."""
    kind: Literal["test_borrower"] = "test_borrower"
    phase: BorrowPhase = BorrowPhase.ASK
    want: int = 3
    offered: list[str] = []
    borrowed: list[str] = []

    def ship_request(self) -> ShipRequest | None:
        missing = self.want - len(self.offered)
        return ShipRequest(count=missing) if self.phase is BorrowPhase.ASK and missing > 0 else None

    def offer_ships(self, ships: list[str]) -> list[str]:
        taken = ships[:self.want - len(self.offered)]
        self.offered += taken
        return taken

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.borrowed}


async def borrower_ask(s: BorrowerState, ctx: StepContext) -> Outcome:
    if len(s.offered) >= s.want:
        s.borrowed = list(s.offered)
        return BorrowPhase.HOLD
    s.awaiting_nudge = True
    return BorrowPhase.ASK


async def borrower_hold(s: BorrowerState, ctx: StepContext) -> Outcome:
    s.awaiting_nudge = True
    return BorrowPhase.END


async def borrower_end(s: BorrowerState, ctx: StepContext) -> Outcome:
    return None


class Borrower(Actor[BorrowerState]):
    State = BorrowerState
    steps = {BorrowPhase.ASK: borrower_ask, BorrowPhase.HOLD: borrower_hold, BorrowPhase.END: borrower_end}
