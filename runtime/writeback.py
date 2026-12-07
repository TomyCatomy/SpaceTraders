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
from typing import Any

from models.systems.market import Transaction
from runtime.actor import StepContext

_SHIP_PARTS = ("nav", "fuel", "cargo", "cooldown")


def _method(ctx: StepContext, name: str):
    return getattr(ctx.cache, name, None) if ctx.cache is not None else None


def note_response(ctx: StepContext, ship: str | None, response: Any) -> None:
    """
    Write back everything a ship or contract action response carries: the ship's nav / fuel / cargo / cooldown (for
    `ship`; skipped when None), the agent, a market transaction and a contract.
    """
    now = ctx.clock.now()
    parts = {p: getattr(response, p, None) for p in _SHIP_PARTS}
    parts = {p: v for p, v in parts.items() if v is not None}
    if ship is not None and parts and (patch := _method(ctx, "note_ship_parts")) is not None:
        patch(ship, now, **parts)
    if (agent := getattr(response, "agent", None)) is not None and (note := _method(ctx, "note_agent")) is not None:
        note(agent, now)
    transaction = getattr(response, "transaction", None)  # a market's only: shipyard transactions are not prices
    if isinstance(transaction, Transaction) and (note := _method(ctx, "note_transaction")) is not None:
        note(transaction, now)
    contract = getattr(response, "contract", None)
    if contract is not None and (note := _method(ctx, "note_contract")) is not None:
        note(contract, now)


def note_ship(ctx: StepContext, ship: Any) -> None:
    """A full ship made known directly: a reconcile GET, or the ship a purchase returns."""
    if (note := _method(ctx, "note_ship")) is not None:
        note(ship, ctx.clock.now())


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
