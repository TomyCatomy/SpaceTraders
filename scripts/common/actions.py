"""What a decision asks for (`Action`): an HQ command, a phase change, a milestone, or only waiting."""
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Action:
    key: str  # what it is about; also the retry-pacing key of its command
    text: str  # the decision and why, for the report
    command: Any = None  # an HQ command (`scripts.common.api`)
    advance: Any = None  # go on to this phase (after the command, if it succeeded)
    milestone: str | None = None  # record this milestone (after the command, if it succeeded)
    quiet: bool = False  # routine: not a Decision in the report unless it fails

    @property
    def waiting(self) -> bool:
        return self.command is None and self.advance is None and self.milestone is None


def wait(key: str, text: str) -> Action:
    """Nothing to do now; `text` says what is awaited (logged when it changes)."""
    return Action(key, text)
