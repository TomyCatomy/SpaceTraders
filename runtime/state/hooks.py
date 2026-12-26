"""What a top-level node tells whoever allocates ships (the dispatcher): loans, handovers, ships it may own; and what
it does about a change from outside."""
from typing import Any, ClassVar

from runtime.state.diversions import DiversionHooks
from runtime.state.handover import Handed, ShipHandover, Then
from runtime.state.loans import ShipRequest


class ShipHooks(DiversionHooks):
    """Mixed into BaseState: every hook is a no-op by default (diversions' too, runtime/state/diversions.py)."""

    def ship_request(self) -> ShipRequest | None:
        """Ships this top-level node asks to borrow now (runtime/state/loans.py; lent by `offer_ships`)."""
        return None

    def offer_ships(self, ships: list[str]) -> list[str]:
        """A `Supervisor.update` change: ships lent, leased in the node's next step. Returns those it took."""
        return []

    def returned_loans(self) -> list[str]:
        """Borrowed ships this node has given up (it no longer claims them): to be given back to their lenders."""
        return []

    def params_changed(self) -> None:
        """Part of the `Supervisor.update` change that set live params: e.g. end a wait that they outdate."""

    def refresh_tiers(self) -> Any:
        """The age each market's prices may reach, for the probes that scout (actors/scout/tiers.py), or None."""
        return None

    def lendable(self) -> bool:
        """Whether its ship may be lent away now, ending this node at no loss (e.g. nothing aboard to sell)."""
        return False

    finishes_tasks: ClassVar[bool] = False  # `stop_after_task` works (a pool may remove this ship gently)

    def stop_after_task(self) -> bool:
        """A `Supervisor.update` change: end after the task now running (nothing left aboard). False: none runs, so
        the actor can be cancelled at once."""
        return False

    def out_of_work(self) -> bool:
        """Ended DONE only for lack of work now (e.g. no paying trade route): a pool runs it again later."""
        return False

    def ship_handovers(self) -> list[ShipHandover]:
        """Ships this node holds (claims) only to have them handed over now (e.g. ships just bought for a job)."""
        return []

    def hand_over(self, ship: str, handed: Handed | None) -> None:
        """A `Supervisor.update` change: `ship` is no longer this node's (it stops claiming it); `handed` says where
        it went once that is settled (None: still on its way)."""

    def planned_handovers(self) -> list[Then]:
        """What this node will hand its ships to (`ship_handovers` later): checked before it is started by hand."""
        return []

    def known_fleet(self) -> set[str] | None:
        """For a node that may own ships it has not seen yet (a purchase whose response may be lost): the ships it
        has seen. The dispatcher leaves every other ship alone while the node runs. None: no such claim."""
        return None
