"""
Write-back: steps hand the cache what their API responses show, so later fetches with a `max_age` are answered
from it (runtime/cache.py, "Write-back").

    result = await ctx.api.fleet.purchase(s.ship, good, units)
    note_response(ctx, s.ship, result)      # cargo -> cached ship, agent -> cached credits, transaction -> price

Every helper is a plain cache write, never an API call (step lint: API calls stay in the step). Each one uses a cache
method only if `ctx.cache` has it (duck-typed, like the survey actor's `store_surveys`), so actors work unchanged
without a cache or with one that does not take write-backs. Timestamps are the context clock's time, read here right
after the response arrived. The cache ignores anything older than what it has, so a replayed step writing the same
knowledge again is harmless; actors still keep in their state whatever they decide on.
"""
from datetime import datetime
from typing import Any

from models.systems.market import Transaction
from runtime.actor import StepContext, current_actor
from runtime.leases import ship_lease
from runtime.ledger import ledger_entries

_SHIP_PARTS = ("nav", "fuel", "cargo", "cooldown")


def _method(ctx: StepContext, name: str):
    return getattr(ctx.cache, name, None) if ctx.cache is not None else None


def note_response(ctx: StepContext, ship: str | None, response: Any) -> None:
    """
    Write back everything a ship or contract action response carries: the ship's nav / fuel / cargo / cooldown (for
    `ship`; skipped when None), the agent, a market transaction, a contract and a construction site; and the credits
    moved, into the ledger (runtime/ledger.py), with the actor that held the ship.
    """
    now = ctx.clock.now()
    parts = {p: v for p in _SHIP_PARTS if (v := getattr(response, p, None)) is not None}
    if ship is not None and parts and (patch := _method(ctx, "note_ship_parts")) is not None:
        patch(ship, now, **parts)
    transaction = getattr(response, "transaction", None)  # a market's only: shipyard transactions are not prices
    _note(ctx, "note_agent", getattr(response, "agent", None), now)
    _note(ctx, "note_transaction", transaction if isinstance(transaction, Transaction) else None, now)
    _note(ctx, "note_contract", getattr(response, "contract", None), now)
    _note(ctx, "note_construction", getattr(response, "construction", None), now)
    entries = ledger_entries(ship, response, ledger_holder(ctx, ship), operation_of(ctx, ship), source_of(ctx))
    _note(ctx, "note_ledger", entries or None, now)


def ledger_holder(ctx: StepContext, ship: str | None) -> tuple[str, str] | None:
    """The top-level actor the movement counts for: the root of the ship's lease holders (the job or pool it works
    for), else the root of the actor whose step is running (a contract payment, a ship purchase)."""
    supervisor = ctx.supervisor
    if supervisor is None:
        return None
    holders = supervisor.leases.holders(ship_lease(ship)) if ship else []
    state = supervisor.get(holders[0] if holders else current_actor.get() or "")
    state = _root(supervisor, state) if state is not None else None
    return (state.actor_id, state.kind) if state is not None else None


def operation_of(ctx: StepContext, ship: str | None = None) -> str | None:
    """The operation the running step works for: the root of the actor whose step it is (a lent pool ship counts for
    its borrower, and a contract payment for the contract), else of the ship's lease holder."""
    supervisor = ctx.supervisor
    if supervisor is None:
        return None
    holders = supervisor.leases.holders(ship_lease(ship)) if ship else []
    state = supervisor.get(current_actor.get() or (holders[0] if holders else ""))
    return _root(supervisor, state).actor_id if state is not None else None


def source_of(ctx: StepContext) -> str | None:
    """The kind of the actor whose step is running: the innermost sub-actor of the running top-level one."""
    state = ctx.supervisor.get(current_actor.get() or "") if ctx.supervisor is not None else None
    while state is not None and state.sub is not None and not state.sub.finished:
        state = state.sub
    return state.kind if state is not None else None


def _root(supervisor, state):
    while state.parent_id and (parent := supervisor.get(state.parent_id)) is not None:
        state = parent
    return state


def _note(ctx: StepContext, method: str, value: Any, now: datetime) -> None:
    if value is not None and (note := _method(ctx, method)) is not None:
        note(value, now)


def note_ship(ctx: StepContext, ship: Any) -> None:
    """A full ship made known directly: a reconcile GET."""
    if (note := _method(ctx, "note_ship")) is not None:
        note(ship, ctx.clock.now())


def note_bought(ctx: StepContext, ship: Any) -> None:
    """The ship a purchase returns: it joins the cached fleet list, which therefore stays usable."""
    if (note := _method(ctx, "note_bought")) is not None:
        note(ship, ctx.clock.now())


def note_scrapped(ctx: StepContext, ship: str) -> None:
    """A ship that no longer exists: forgotten, and the fleet list with it."""
    if (forget := _method(ctx, "forget_ship")) is not None:
        forget(ship)


def note_contract(ctx: StepContext, contract: Any) -> None:
    """A whole contract returned on its own (negotiate)."""
    if (note := _method(ctx, "note_contract")) is not None:
        note(contract, ctx.clock.now())


def note_market(ctx: StepContext, system: str, market: Any) -> None:
    """A full market read made directly, not through FetchMarket."""
    if (note := _method(ctx, "note_market")) is not None:
        note(system, market, ctx.clock.now())


def note_cargo(ctx: StepContext, ship: str, cargo: Any) -> None:
    """Another ship's hold, as an action response showed it (a transfer's `targetCargo`)."""
    if cargo is not None and (patch := _method(ctx, "note_ship_parts")) is not None:
        patch(ship, ctx.clock.now(), cargo=cargo)


def note_jump_cooldown(ctx: StepContext, origin: str, dest: str, seconds: int) -> None:
    """The reactor cooldown a jump reported, from the system of `origin` to that of `dest` (waypoint symbols)."""
    if (note := _method(ctx, "note_jump_cooldown")) is not None:
        note("-".join(origin.split("-")[:2]), "-".join(dest.split("-")[:2]), seconds, ctx.clock.now())
