"""The automation rules as the script writes and reads them, and the commands that change the stored ones."""
from typing import Any, Literal, Self

from pydantic import BaseModel, model_validator


class Match(BaseModel):
    roles: list[str] = []
    frames: list[str] = []
    ships: list[str] = []
    system: str | None = None
    min_cargo_capacity: int | None = None


class Join(BaseModel):
    operation: str | None = None
    kind: str | None = None
    role: str | None = None
    same_system: bool = False


class Start(BaseModel):
    kind: str
    role: str | None = None
    params: dict[str, Any] = {}
    pool: bool = False


class Do(BaseModel):
    join: Join | None = None
    start: Start | None = None
    hold: Literal[True] | None = None
    else_start: Start | None = None


class Limits(BaseModel):
    max_members: int | None = None
    max_operations: int | None = None
    max_per_hour: int | None = None


class Rule(BaseModel):
    id: str = ""
    name: str = ""
    enabled: bool = True
    match: Match = Match()
    when: Literal["idle"] = "idle"
    do: Do
    limits: Limits = Limits()

    @classmethod
    def starting(cls, kind: str, *, id: str = "", params: dict[str, Any] | None = None, **match: Any) -> "Rule":
        """A rule that starts `kind` with `params` on the ships `match` (`roles`, `frames`, `ships`, ...) fits."""
        return cls(id=id, match=Match(**match), do=Do(start=Start(kind=kind, params=params or {})))

    @property
    def job(self) -> str | None:
        start = self.do.start or self.do.else_start
        return start.kind if start else None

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
        start = self.do.start or self.do.else_start
        return start.params if start else {}


class Policy(BaseModel):
    enabled: bool = True
    rules: list[Rule] = []
    rescan_seconds: float | None = 600

    @model_validator(mode="after")
    def _ids(self) -> Self:
        """Rules without an id get `r<position>`, as the dispatcher gives them."""
        for number, rule in enumerate(self.rules, 1):
            rule.id = rule.id or f"r{number}"
        return self


class AddRule(BaseModel):
    rule: dict[str, Any]
    position: int | None = None


class UpdateRule(BaseModel):
    rule_id: str
    changes: dict[str, Any]


class DeleteRule(BaseModel):
    rule_id: str


class OrderRules(BaseModel):
    ids: list[str]


class SetAutomation(BaseModel):
    changes: dict[str, Any]
