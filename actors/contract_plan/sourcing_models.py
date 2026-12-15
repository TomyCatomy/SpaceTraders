"""The recorded sourcing decision (sourcing.py), kept on the plan for HQ."""
from pydantic import BaseModel


class Choice(BaseModel):
    """One operation's share: units it will carry, how long that takes, and its opportunity cost."""
    op_id: str
    units: int
    seconds: int
    opportunity_cost: int
    cross: bool = False  # the operation is in another system: its transports jump to the contract and back
    via: list[str] = []  # the gates it jumps to in turn on the way to the contract's system
    back: list[str] = []  # and on the way back to its own


class GoodSourcing(BaseModel):
    good: str
    units: int  # still needed
    buy_units: int  # to be bought (all of it with no choices)
    choices: list[Choice] = []
    window_seconds: int = 0
    buy_cost: int | None = None  # buying all `units`, None: unknown
    buy_seconds: int | None = None
    reason: str = ""


class Sourcing(BaseModel):
    """The plan's decision, for HQ (`/operations`, `/actors`)."""
    mode: str
    goods: list[GoodSourcing] = []

    def choices(self) -> list[tuple[str, Choice]]:
        return [(g.good, c) for g in self.goods for c in g.choices]
