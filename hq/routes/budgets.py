"""The budgets beside the default one: create or replace, list, remove, and what a request could get now."""
from typing import Annotated

from fastapi import APIRouter, Query

from hq.budget_bodies import BudgetBody, DropBody
from hq.deps import Services
from hq.errors import HQError
from hq.overview import credits_of
from runtime.budget import MAIN, Budget, BudgetSpec, ClaimKind, cargo_value, unit_price

router = APIRouter(tags=["budget"])


def _budget(hq: Services) -> Budget:
    if hq.budget is None:
        raise HQError(503, "no budget is wired into this process", "budget_unavailable")
    return hq.budget


@router.get("/budget/budgets", response_model=list[BudgetSpec])
async def list_budgets(hq: Services) -> list[BudgetSpec]:
    """The budgets beside the default one, by name (the default budget `main` has the rest of the credits)."""
    return sorted(_budget(hq).listed(), key=lambda s: s.name)


@router.put("/budget/budgets/{name}", response_model=BudgetSpec)
async def set_budget(hq: Services, name: str, body: BudgetBody) -> BudgetSpec:
    """Create budget `name`, or replace it whole. It is stored, so it holds its money after a restart. With no
    `routes`, nothing may spend it. `refill_seconds`: the target is an allowance per period (what is left of it and
    of drops stays when the budget is replaced). 422 `reserved_name` for `main`."""
    if name == MAIN:
        raise HQError(422, f"{MAIN!r} is the default budget: it cannot be redefined", "reserved_name")
    budget = _budget(hq)
    spec = BudgetSpec(name=name, **body.model_dump(exclude={"cargo"}))
    if body.cargo is not None:
        spec.held = _aboard(hq, spec, body)
    return budget.define(spec)


@router.post("/budget/budgets/{name}/drops", response_model=BudgetSpec)
async def drop_cash(hq: Services, name: str, body: DropBody) -> BudgetSpec:
    """Give budget `name` cash once, on top of its target: it stays until spent. 404 `no_budget`."""
    spec = _budget(hq).drop(name, body.amount, body.id)
    if spec is None:
        raise HQError(404, f"there is no budget {name!r}", "no_budget")
    return spec


@router.delete("/budget/budgets/{name}", response_model=list[BudgetSpec])
async def remove_budget(hq: Services, name: str) -> list[BudgetSpec]:
    """Remove budget `name`: its money is the default budget's again. 404 `no_budget`."""
    if not _budget(hq).remove(name):
        raise HQError(404, f"there is no budget {name!r}", "no_budget")
    return await list_budgets(hq)


@router.get("/budget/room")
async def room(hq: Services, key: str, kind: ClaimKind) -> dict[str, int | None]:
    """What funding request `key` of `kind` (made or not) could hold reserved now; null: the credits are unknown."""
    budget, credits = _budget(hq), credits_of(hq)
    return {"room": None if credits is None else budget.room(key, kind, credits)}


@router.get("/budget/unit-price")
async def price_per_unit(hq: Services, system: str,
                         kinds: Annotated[list[str], Query()]) -> dict[str, float | None]:
    """The average price per unit (FUEL aside) the actors of `kinds` paid in the last 3 h; while they bought nothing,
    the average price of the goods sold in `system`. null: no price is known."""
    if hq.cache is None:
        raise HQError(404, "no cache configured", "no_cache")
    return {"per_unit": unit_price(hq.cache, hq.clock.now(), system, kinds)}


def _aboard(hq: Services, spec: BudgetSpec, body: BudgetBody) -> int:
    if hq.cache is None:
        raise HQError(404, "no cache configured", "no_cache")
    cargo = body.cargo
    ships = list(dict.fromkeys([*cargo.ships, *cargo.destinations]))
    return cargo_value(hq.cache, spec, hq.clock.now(), ships, cargo.destinations, per_unit=cargo.per_unit)
