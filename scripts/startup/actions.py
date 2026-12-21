"""What a decision asks for (`Action`): a command for the dispatcher, a phase change, a milestone, or only waiting."""
from dataclasses import dataclass
from typing import Any

from runtime.control import StartActor
from runtime.state import BaseState
from scripts.startup.progress import Phase


@dataclass(frozen=True)
class Action:
    key: str  # what it is about; also the retry-pacing key of its command
    text: str  # the decision and why, for the report
    command: Any = None  # a runtime.control command for `Dispatcher.execute` (what HQ's operation routes send)
    advance: Phase | None = None  # go on to this phase (after the command, if it succeeded)
    milestone: str | None = None  # record this milestone (after the command, if it succeeded)
    mode: str | None = None  # the command ship's new mode (choice.py), recorded after the command, if it succeeded
    plan: Any = None  # the GatePlan to store in Progress (after the command, if it succeeded)
    quiet: bool = False  # routine (e.g. re-reading the credits): not a Decision in the report unless it fails

    @property
    def waiting(self) -> bool:
        return (self.command is None and self.advance is None and self.milestone is None
                and self.mode is None and self.plan is None)


def wait(key: str, text: str) -> Action:
    """Nothing to do now; `text` says what is awaited (logged when it changes)."""
    return Action(key, text)


def start(key: str, text: str, state: BaseState, milestone: str | None = None) -> Action:
    """Start `state` as a top-level actor (HQ's POST /actors)."""
    return Action(key, text, StartActor(state=state.model_dump(mode="json")), milestone=milestone)


def advance(phase: Phase, text: str) -> Action:
    return Action(f"phase:{phase}", text, advance=phase)
