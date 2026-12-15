"""The automation rule: which idle ships it applies to (`match`), what it does with one (`do`) and its guards."""
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from actors.jobs import ShipInfo

LEGACY_MATCH = ("roles", "frames", "ships")  # the fields of the old `JobRule`, next to `job` and `params`


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field is a 422, not silently ignored


class Match(_Strict):
    """Every given filter must hold; an empty one matches any ship."""
    roles: list[str] = []  # registration roles, e.g. ["HAULER", "COMMAND"]
    frames: list[str] = []  # frame symbols, e.g. ["FRAME_PROBE"]
    ships: list[str] = []  # ship symbols
    system: str | None = None
    min_cargo_capacity: int | None = Field(default=None, ge=0)

    def matches(self, ship: ShipInfo) -> bool:
        return ((not self.roles or ship.role in self.roles) and (not self.frames or ship.frame in self.frames)
                and (not self.ships or ship.symbol in self.ships) and (self.system in (None, ship.system))
                and (self.min_cargo_capacity is None or ship.cargo_capacity >= self.min_cargo_capacity))


class Join(_Strict):
    """Add the ship to a running operation: the given one, or any of `kind` with room for the role (the one furthest
    below its target first). `same_system`: only an operation that has a member in the ship's system."""
    operation: str | None = None
    kind: str | None = None
    role: str | None = None  # default: the operation's only live role
    same_system: bool = False

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.operation is None) == (self.kind is None):
            raise ValueError("`join` needs exactly one of `operation` and `kind`")
        return self


class Start(_Strict):
    """Start a job of `kind` (the job registry, which has the operation kinds' names) on the ship."""
    kind: str
    role: str | None = None
    params: dict[str, Any] = {}


class Do(_Strict):
    """Exactly one of `join`, `start`, `hold`; `else_start` (with `join`) starts one when nothing can be joined."""
    join: Join | None = None
    start: Start | None = None
    hold: Literal[True] | None = None
    else_start: Start | None = None

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if sum(x is not None for x in (self.join, self.start, self.hold)) != 1:
            raise ValueError("`do` needs exactly one of `join`, `start` and `hold`")
        if self.else_start is not None and self.join is None:
            raise ValueError("`else_start` goes with `join`")
        return self


class Limits(_Strict):
    """Guards against start storms (the rule is skipped when one is reached)."""
    max_members: int | None = Field(default=None, ge=1)  # a join is skipped for an operation that has this many
    max_operations: int | None = Field(default=None, ge=1)  # running operations this rule started
    max_per_hour: int | None = Field(default=None, ge=1)  # operations it started in the last hour


class Rule(BaseModel):
    """
    One automation rule; the dispatcher tries them in list order for each idle ship, the first that does not decline
    wins. The old `JobRule` form (`job`, `roles`, `frames`, `ships`, `params`) is still accepted and becomes a `start`.
    An empty `id` is filled by the policy (`r1`, `r2`, ...) or the route.
    """
    model_config = ConfigDict(extra="forbid")

    id: str = ""
    name: str = ""
    enabled: bool = True
    match: Match = Match()
    when: Literal["idle"] = "idle"
    do: Do
    limits: Limits = Limits()

    @model_validator(mode="before")
    @classmethod
    def _legacy(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "job" not in data:
            return data
        rest = {k: v for k, v in data.items() if k not in ("job", "params", *LEGACY_MATCH)}
        match = {k: data[k] for k in LEGACY_MATCH if k in data}
        return {**rest, "match": match, "do": {"start": {"kind": data["job"], "params": data.get("params", {})}}}

    # What the old `JobRule` exposed, for front ends that read a policy back (the startup script's log).
    @property
    def job(self) -> str | None:
        return self.do.start.kind if self.do.start else None

    @property
    def roles(self) -> list[str]:
        return self.match.roles

    @property
    def frames(self) -> list[str]:
        return self.match.frames

    @property
    def ships(self) -> list[str]:
        return self.match.ships

    @property
    def params(self) -> dict[str, Any]:
        return self.do.start.params if self.do.start else {}

    def matches(self, ship: ShipInfo) -> bool:
        return self.match.matches(ship)

    def kinds(self) -> list[str]:
        """The job kinds the rule may start."""
        return [s.kind for s in (self.do.start, self.do.else_start) if s is not None]


JobRule = Rule  # the old name
