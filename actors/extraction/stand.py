"""SiteStand: a ship standing by in orbit at an extraction site while the site actor moves cargo in or out of it."""
from enum import StrEnum
from typing import Callable, Literal

from actors.multi_step import StandByActor, StandByState
from actors.supply import free_room
from runtime.actor import Actor
from runtime.parts import apply_to_parts, wake
from runtime.state import BaseState


class SiteRole(StrEnum):
    GIVE = "GIVE"  # an extractor with a full hold: over once it holds nothing but `keep`
    STORE = "STORE"  # the store: stands by until released
    TAKE = "TAKE"  # a transport's start condition: over once its hold is full (or released); fulfilled holding goods


class SiteStandState(StandByState):
    """Flies to `at`, orbits, nudges the site actor (`supplier`) and waits; the site writes the hold after each
    transfer. Goods are everything aboard but `keep`, whatever the good."""
    kind: Literal["site_stand"] = "site_stand"
    role: SiteRole = SiteRole.STORE
    keep: list[str] = ["FUEL"]

    def goods(self) -> dict[str, int]:
        return {g: n for g, n in self.cargo.items() if n > 0 and g not in self.keep}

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


def set_cargo(ship: str, cargo: dict[str, int]) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change: the hold of `ship` as a transfer response showed it, for its waiting node."""
    def change(node: BaseState) -> None:
        if isinstance(node, SiteStandState) and node.ship == ship and node.sub is None and not node.finished:
            node.cargo = dict(cargo)
            wake(node)
    return apply_to_parts(SiteStandState, change)
