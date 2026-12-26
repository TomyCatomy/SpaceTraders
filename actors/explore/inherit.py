"""A new (or restarted) exploration takes over what a FAILED one before it knew: the claimed systems, the gates and
the probes, so that nothing is discovered or bought again. A failed one is taken over once."""
import asyncio

from actors.buy_ships import BuyShipsState
from actors.explore.absorb import _take
from actors.explore.state import ExploreState
from runtime.actor import StepContext
from runtime.leases import ship_lease
from runtime.state import Status


async def inherit(s: ExploreState, ctx: StepContext) -> None:
    """Looks once after a load or failed step: a failed exploration can only appear while this one does not run."""
    if s.looked or ctx.supervisor is None:
        return
    s.looked = True
    found = ctx.supervisor.store.load(kind=s.kind)
    taken = set(s.inherited) | {done for other in found for done in getattr(other, "inherited", [])}
    dead = [o for o in found if o.status is Status.FAILED and o.parent_id is None and o.actor_id != s.actor_id
            and o.actor_id not in taken]
    if not dead:
        return
    await _stop_orphans(ctx, {o.actor_id for o in dead})
    await _drop_orders(s, ctx)
    for old in sorted(dead, key=lambda o: len(o.systems)):  # the one that knew most has the last word
        _take_knowledge(s, old)
        _take_probes(s, ctx, old)
        s.inherited.append(old.actor_id)
    s.note(f"took over {len(s.systems)} systems and {len(s.probes)} probes of failed explorations")


async def _stop_orphans(ctx: StepContext, dead: set[str]) -> None:
    """Their legs, trips and orders still run, holding the probes."""
    orphans = [a.actor_id for a in ctx.supervisor.store.load(Status.RUNNING) if a.parent_id in dead]
    await asyncio.gather(*(ctx.supervisor.cancel(actor_id) for actor_id in orphans))


async def _drop_orders(s: ExploreState, ctx: StepContext) -> None:
    """Our own purchases under way are not wanted with the probes that now join; what they bought is kept."""
    store = ctx.supervisor.store
    ordering = [p for p in s.fleet.values() if p.child and isinstance(store.get(p.child), BuyShipsState)]
    await asyncio.gather(*(ctx.supervisor.cancel(p.child) for p in ordering))
    for probe in ordering:
        probe.supply = 0  # a cancelled order is not a yard that sold short
        _take(s, ctx, probe, store.get(probe.child))


def _take_knowledge(s: ExploreState, old: ExploreState) -> None:
    """Claims never reached are left open again (a probe on its way there claims them where it arrives)."""
    s.systems.update({name: rec.model_copy() for name, rec in old.systems.items() if rec.reached})
    s.gates = {**s.gates, **old.gates, **{name: rec for name, rec in s.gates.items() if rec.links}}
    s.to_map = [name for name, rec in s.systems.items() if rec.reached and not rec.mapped]
    s.neighbour_todo = [n for n in dict.fromkeys([*s.neighbour_todo, *old.neighbour_todo]) if n not in s.gates]
    s.spent, s.bought = s.spent + old.spent, s.bought + old.bought
    s.supply_blocked = {**old.supply_blocked, **s.supply_blocked}
    for p in s.fleet.values():  # one of ours where its probe claimed first is free to go on
        if p.system in s.systems and s.systems[p.system].claimed_by != p.ship:
            p.role = "onward"


def _take_probes(s: ExploreState, ctx: StepContext, old: ExploreState) -> None:
    """They join like seed probes, read where they are; one another actor has taken meanwhile is left to it."""
    removed = {ship for ship, p in old.fleet.items() if p.removed}
    for ship in dict.fromkeys([*old.probes, *old.fleet]):
        if ship in removed or ship in s.fleet or ship in s.probes:
            continue
        if not ctx.supervisor.leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)}):
            s.probes.append(ship)
