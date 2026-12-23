"""SiteStand: a ship standing by in orbit at an extraction site while the site actor moves cargo in or out of it."""
from enum import StrEnum
from typing import Any, Callable, Literal

from pydantic import field_validator

from actors.holdroom import excess_units
from actors.multi_step import StandByActor, StandByState
from actors.supply import free_room
from runtime.actor import Actor
from runtime.parts import apply_to_parts, wake
from runtime.state import BaseState


class SiteRole(StrEnum):
    GIVE = "GIVE"  # an extractor with a full hold: over once it holds nothing but `keep`
    TAKE = "TAKE"  # a transport's start condition: over once its hold is full (or released); fulfilled holding goods


class SiteStandState(StandByState):
    """Flies to `at`, orbits, nudges the site actor (`supplier`) and waits; the site writes the hold after each
    transfer. Goods are everything aboard but `keep`, whatever the good."""
    kind: Literal["site_stand"] = "site_stand"
    role: SiteRole = SiteRole.TAKE

    @field_validator("role", mode="before")
    @classmethod
    def _legacy_store(cls, value: Any) -> Any:
        return SiteRole.TAKE if value == "STORE" else value  # a former store's leg: released (leaving.py)

    keep: list[str] = ["FUEL"]
    only: list[str] | None = None  # offer only these goods (None: all but `keep`): a site that sells itself by default
    keeping: list[str] = []  # kept goods the extractor holds in its own hold, in priority order (up to its room)
    give_excess: list[str] = []  # of `keeping`: the goods whose units beyond the room are offered (backup transport)
    reserve: int = 0  # the room one more extraction needs

    def goods(self) -> dict[str, int]:
        """What may be taken: the goods aboard but `keep` and `keeping` (within `only`), and of the `give_excess`
        goods what the hold cannot keep."""
        out = {g: n for g, n in self.cargo.items() if n > 0 and g not in self.keep and g not in self.keeping
               and (self.only is None or g in self.only)}
        beyond = excess_units(self.cargo, self.keeping, self.cargo_capacity, self.reserve)
        return out | {g: n for g, n in beyond.items() if g in self.give_excess}

    def over(self) -> bool:
        if self.stop_requested or self.released:
            return True
        if self.role is SiteRole.GIVE:
            return not self.goods()
        if self.role is SiteRole.TAKE:
            return free_room(self) <= 0
        return False

    def is_fulfilled(self) -> bool:
        return self.role is SiteRole.TAKE and not self.stop_requested and bool(self.goods())


class SiteStand(StandByActor, Actor[SiteStandState]):
    State = SiteStandState


def set_keeping(ship: str, goods: list[str]) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change: the kept `goods` the extractor `ship` holds in its own hold from now on."""
    def change(node: BaseState) -> None:
        if isinstance(node, SiteStandState) and node.ship == ship and node.sub is None and not node.finished:
            node.keeping = list(goods)
            wake(node)
    return apply_to_parts(SiteStandState, change)


def set_cargo(ship: str, cargo: dict[str, int]) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change: the hold of `ship` as a transfer response showed it, for its waiting node."""
    def change(node: BaseState) -> None:
        if isinstance(node, SiteStandState) and node.ship == ship and node.sub is None and not node.finished:
            node.cargo = dict(cargo)
            wake(node)
    return apply_to_parts(SiteStandState, change)
