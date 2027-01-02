"""Request bodies of the automation routes (`/automation`)."""
from typing import Annotated, Any, Self

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from actors.automation import Do, Limits, Match, Rule
from hq.deps import Services
from hq.errors import HQError


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field is a 422, not silently ignored


class RuleBody(Rule):
    """A rule to add: `id` is optional (made up), `position` says where it goes among the rules (default last)."""
    position: int | None = Field(default=None, ge=0)


class RulePatch(_Body):
    """The fields of a rule to change; each one given is replaced as a whole (`match`, `do`, `limits` too)."""
    name: str | None = None
    enabled: bool | None = None
    match: Match | None = None
    do: Do | None = None
    limits: Limits | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("nothing to change: give `name`, `enabled`, `match`, `do` or `limits`")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(mode="json", include=self.model_fields_set)


class AutomationPatch(_Body):
    enabled: bool | None = None
    rescan_seconds: float | None = Field(default=None, gt=0)  # null (given) rescans only on events
    fleet_max_age_seconds: float | None = Field(default=None, ge=0)  # how old a reused fleet list may be

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("nothing to change: give `enabled`, `rescan_seconds` or `fleet_max_age_seconds`")
        return self

    def changes(self) -> dict[str, Any]:
        return self.model_dump(include=self.model_fields_set)


class OrderBody(_Body):
    ids: list[str]


class DraftBody(_Body):
    """A rule to try out, as if it stood at `position` (default last) among the stored ones."""
    rule: Rule
    position: int | None = Field(default=None, ge=0)


async def known_rule(hq: Services, rule_id: str) -> dict[str, Any]:
    """The rule the path names, or 404 `unknown_rule`."""
    found = hq.dispatcher.rule(rule_id)
    if found is None:
        raise HQError(404, f"unknown rule {rule_id}", "unknown_rule")
    return found


KnownRule = Annotated[dict[str, Any], Depends(known_rule)]
