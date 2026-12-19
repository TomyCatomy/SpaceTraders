"""What PLAN picks."""
from dataclasses import dataclass

from actors.dispatcher.policy import JoinChoice
from runtime.state import BaseState


@dataclass
class Chosen:
    """What PLAN picked: a `job` state for `ship` (rule `rule`), a `join` of it into a running operation, or a
    purchase (`state` with `target`) filling an operation's target."""
    ship: str | None = None
    job: str | None = None
    state: BaseState | None = None
    join: JoinChoice | None = None
    rule: str | None = None
    target: str | None = None


@dataclass
class Decision:
    """What the rules would do with one idle ship: `would` is start, join, hold, decline (a rule matched but none
    could act) or no_match."""
    ship: str
    would: str
    rule: str | None = None
    detail: str | None = None
    chosen: Chosen | None = None
