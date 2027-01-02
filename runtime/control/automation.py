"""The automation commands: edit the dispatcher's rules one by one (design: docs/design/operations.md, section 5).
A rule is a JSON object as `actors/automation/rules.py` describes; a target is set with `UpdateOperation.target`."""
from typing import Any, Literal

from pydantic import BaseModel, Field


class AddRule(BaseModel):
    """Add a rule (at `position`, default last; an empty `id` is made up). Rules are tried in order."""
    type: Literal["add_rule"] = "add_rule"
    rule: dict[str, Any]
    position: int | None = Field(default=None, ge=0)


class UpdateRule(BaseModel):
    """Change the given top-level fields of a rule (`name`, `enabled`, `match`, `do`, `limits`; a field given is
    replaced as a whole)."""
    type: Literal["update_rule"] = "update_rule"
    rule_id: str
    changes: dict[str, Any] = Field(min_length=1)


class DeleteRule(BaseModel):
    """Remove a rule. Operations it started go on."""
    type: Literal["delete_rule"] = "delete_rule"
    rule_id: str


class OrderRules(BaseModel):
    """Put the rules in this order (every id exactly once)."""
    type: Literal["order_rules"] = "order_rules"
    ids: list[str]


class SetAutomation(BaseModel):
    """Change `enabled`, `rescan_seconds` (null: only on events) and / or `fleet_max_age_seconds`; the rest stays."""
    type: Literal["set_automation"] = "set_automation"
    changes: dict[str, Any] = Field(min_length=1)


AUTOMATION_COMMANDS = (AddRule, UpdateRule, DeleteRule, OrderRules, SetAutomation)
