"""Releasing lent ships through the borrower's remove / move (any kind that borrows), and refusing it on the lender."""
from actors.dispatcher.lending_back import _GivingBack
from actors.dispatcher.loan_pick import pick_with_lent, released
from actors.members import ReleaseLoans
from actors.operations import is_operation
from actors.operations import note as note_record
from runtime.control import CommandResult, MoveMembers, RemoveMembers, request
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.state.members import AllocationError, Removal, ShipOnLoan


class _LoanRelease(_GivingBack):
    """Dispatcher layer: `RemoveMembers` / `MoveMembers` on a borrower accept the ships it borrowed (the members
    protocol's `release_loans`, also while it is paused). A ship that is not mid-lot goes back to its lender (or on to
    the move's target) at once; one in the middle of a lot finishes it first, is marked `released` on its loan, and
    is returned when the borrower's lease on it is gone (`_return_freed`, after the borrower's next step or at start).
    On the lender the same ships are refused (`ship_on_loan`) with the borrower's request as the fix. A lent ship
    always goes back to its lender: `release` (idle instead of held) does not apply to it. With `count` / `role` the
    operation's own ships are picked first, then lent ones. The borrower's `borrow` falls by the ships released
    (`BaseState.cut_borrow`, noted in its history), so it does not borrow replacements."""

    def _loaned_to(self, operation_id: str, ships: list[str] | None) -> list[str]:
        loans = self._dispatcher_state().loans
        return [ship for ship in ships or [] if ship in loans and loans[ship].borrower == operation_id]

    def _refuse_lent_out(self, operation_id: str, ships: list[str] | None) -> None:
        loans = self._dispatcher_state().loans
        out = {ship: loans[ship] for ship in ships or [] if ship in loans and loans[ship].pool == operation_id}
        if out:
            fix = [request(f"take {ship} back from {loan.borrower}", "POST",
                           f"/operations/{loan.borrower}/ships/remove",
                           {"ships": [ship]}) for ship, loan in out.items()]
            raise ShipOnLoan(f"{sorted(out)} are lent out of {operation_id}: release them at the borrower", fix,
                             sorted({loan.borrower for loan in out.values()}))

    def _counted(self, command):
        """A `count` / `role` command as the explicit ships it means, lent ones included (after the own ones)."""
        picked = pick_with_lent(self._members_control().state(command.operation_id), command,
                                self._dispatcher_state().loans)
        return command if picked is None else command.model_copy(update={"ships": picked, "count": None})

    async def _remove_members(self, command: RemoveMembers) -> CommandResult:
        command = self._counted(command)
        self._refuse_lent_out(command.operation_id, command.ships)
        lent = self._loaned_to(command.operation_id, command.ships)
        if not lent:
            return await super()._remove_members(command)
        removal = await self._release_loaned(command.operation_id, lent, finish=True)
        rest = [ship for ship in command.ships or [] if ship not in lent]
        result = await super()._remove_members(command.model_copy(update={"ships": rest})) if rest else None
        ships = [*lent, *(result.ships if result else [])]
        finishing = [*(removal.finishing or []), *(result.finishing if result else [])]
        return self._done(ships, command.operation_id, self._supervisor.get(command.operation_id), finishing)

    async def _move_members(self, command: MoveMembers) -> CommandResult:
        command = self._counted(command)
        self._refuse_lent_out(command.operation_id, command.ships)
        lent = self._loaned_to(command.operation_id, command.ships)
        if not lent or command.to is None or command.to == command.operation_id:
            return await super()._move_members(command)
        rest = [ship for ship in command.ships or [] if ship not in lent]
        self._members_control().check_add(command.to, command.to_role, [*lent, *rest], site=command.site,
                                          mode=command.mode, sale=command.sale, drift=command.drift)
        await self._release_loaned(command.operation_id, lent, finish=False, give_back=False)  # refuses if busy
        try:
            result = await super()._move_members(command.model_copy(update={"ships": rest})) if rest else None
        except AllocationError:
            await self._return_freed(self._supervisor.get(command.operation_id))
            raise
        await self._forget_loans(lent)
        await self._add_moved(command.model_copy(update={"ships": lent}), lent)
        ships = [*lent, *(result.ships if result else [])]
        return self._done(ships, command.to, self._supervisor.get(command.to), result.finishing if result else None)

    async def _release_loaned(self, borrower: str, ships: list[str], *, finish: bool,
                              give_back: bool = True) -> Removal:
        self._members_control().state(borrower)  # running (paused is fine)
        change = ReleaseLoans(self._supervisor, ships, finish)
        await self._supervisor.update(borrower, change)
        await self._change_loans(lambda loans: [loans[s].__setattr__("released", True) for s in ships if s in loans])
        if change.removal.note:
            await self._change_dispatcher(lambda d: self._note_release(d, borrower, change.removal.note))
        self._supervisor.nudge(borrower)
        if give_back:
            await self._return_freed(self._supervisor.get(borrower))
        return change.removal

    def _note_release(self, d, borrower: str, note: str) -> None:
        record = d.operations.get(borrower)
        live = self._supervisor.get(borrower)
        if record is None and live is not None and is_operation(live):  # no record yet: adopt it, so the note is kept
            record = note_record(d.operations, live, self._supervisor.ctx.clock.now(), adopted=True)
        if record is not None:
            d.operations[borrower] = released(record, note, self._supervisor.ctx.clock.now())

    async def _return_freed(self, state: BaseState | None) -> None:
        """Give back the released or returned ships of this borrower that it no longer holds (leases are the truth)."""
        if state is None or not self._to_return(state):
            return
        async with self._lend_lock:
            holders = self._supervisor.leases.snapshot()
            live = self._supervisor.get(state.actor_id) or state  # it may have been lent one again meanwhile
            for ship in self._to_return(live):
                if not holders.get(ship_lease(ship)):
                    await self._give_back(ship)

    def _to_return(self, state: BaseState) -> list[str]:
        """Ships on loan to this borrower that the operator released or it returned itself."""
        returned = state.returned_loans()
        return [ship for ship, loan in self._dispatcher_state().loans.items()
                if loan.borrower == state.actor_id and (loan.released or ship in returned)]

    async def _forget_loans(self, ships: list[str]) -> None:
        """The ships leave their loans for good (moved on): the loan ends and the pool stops waiting for them."""
        async with self._lend_lock:
            for pool in {loan.pool for s, loan in self._dispatcher_state().loans.items() if s in ships}:
                await self._unlend(pool, [s for s in ships if self._dispatcher_state().loans[s].pool == pool])
            await self._change_loans(lambda loans: [loans.pop(ship, None) for ship in ships])
