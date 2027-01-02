"""What a startup decision asks for (`Action`): the shared one (`scripts/common/actions.py`) plus what only the startup
records once a command succeeded."""
from dataclasses import dataclass
from typing import Any

from scripts.common import actions
from scripts.common.api import StartActor
from scripts.startup.progress import Phase


@dataclass(frozen=True)
class Action(actions.Action):
    mode: str | None = None  # the command ship's new mode (choice.py), recorded after the command, if it succeeded
    plan: Any = None  # the GatePlan to store in Progress (after the command, if it succeeded)
    borrow: str | None = None  # a pool ship that now feeds (feeders.py), recorded once the command succeeded
    lasting: bool = False  # the loan is not for a scarce input: it stays while a feed waits for the ship
    returned: str | None = None  # ... and one that goes back to the pool
    wants: int = 0  # the price of a ship it needs: saved for (ship_fund.py)

    @property
    def waiting(self) -> bool:
        return super().waiting and self.mode is None and self.plan is None


def wait(key: str, text: str) -> Action:
    """Nothing to do now; `text` says what is awaited (logged when it changes)."""
    return Action(key, text)


def start(key: str, text: str, state: dict[str, Any], milestone: str | None = None) -> Action:
    """Start the actor `state` (JSON with its `kind`) as a top-level one (HQ's POST /actors)."""
    return Action(key, text, StartActor(state=state), milestone=milestone)


def advance(phase: Phase, text: str) -> Action:
    return Action(f"phase:{phase}", text, advance=phase)
