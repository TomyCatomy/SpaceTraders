"""The automation routes: the switch and the rules, one by one (design: docs/design/operations.md, section 5)."""
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from actors.automation import Rule
from hq.automation_bodies import AutomationPatch, DraftBody, KnownRule, OrderBody, RuleBody, RulePatch
from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.schemas import Accepted
from runtime.control import AddRule, CommandResult, DeleteRule, OrderRules, SetAutomation, UpdateRule

router = APIRouter(prefix="/automation", tags=["automation"])
RESULT: dict[str, Any] = {"responses": COMMAND_ERRORS}


@router.get("")
async def get_automation(hq: Services) -> dict[str, Any]:
    """`enabled` (off: no rule starts or joins anything; running operations go on), `rescan_seconds`,
    `fleet_max_age_seconds`, the number of rules."""
    return hq.dispatcher.automation()


@router.patch("", **RESULT)
async def patch_automation(hq: Services, body: AutomationPatch) -> Any:
    """Switch automation on or off, change how often it rescans (null: only on events) or how old a fleet list a
    scan may reuse (seconds; 0: always read the API). Returns the settings."""
    result = await hq.dispatcher.execute(SetAutomation(changes=body.changes()))
    return hq.dispatcher.automation() if result.ok else command_response(result)


@router.post("/rescan", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted)
async def rescan(hq: Services, fresh: bool = True) -> Accepted:
    """Scan the ships now instead of at the next event or rescan time, reading them from the API. `fresh=false` only
    wakes the dispatcher: it may use a cached fleet list (at most `fleet_max_age_seconds` old)."""
    hq.dispatcher.rescan(fresh)
    return Accepted()


@router.get("/rules")
async def list_rules(hq: Services) -> list[dict[str, Any]]:
    """The rules in the order they are tried, each with how many operations it started (`started`, `running`)."""
    return hq.dispatcher.rules()


@router.post("/rules", status_code=status.HTTP_201_CREATED, **RESULT)
async def add_rule(hq: Services, body: RuleBody) -> Any:
    """Add a rule (`position`: where, default last). 201 with the rule and `Location`; 422 `bad_rule` when the rule
    does not validate as a part of the policy (an unknown job kind, a duplicate id)."""
    rule = body.model_dump(mode="json", exclude={"position"})
    result = await hq.dispatcher.execute(AddRule(rule=rule, position=body.position))
    if not result.ok:
        return command_response(result)
    found = result.state["rule"]
    return JSONResponse(hq.dispatcher.rule(found["id"]), status_code=201,
                        headers={"Location": f"/automation/rules/{found['id']}"})


@router.post("/rules/order", **RESULT)
async def order_rules(hq: Services, body: OrderBody) -> Any:
    """Put the rules in this order: `ids` lists every rule id once (else 422 `bad_rule`). Returns the rules."""
    result = await hq.dispatcher.execute(OrderRules(ids=body.ids))
    return hq.dispatcher.rules() if result.ok else command_response(result)


@router.post("/rules/preview", **RESULT)
async def preview_draft(hq: Services, body: DraftBody | None = None) -> dict[str, Any]:
    """Dry run of a rule that is not stored: the idle ships it would act on if it stood at `position` (default
    last). With no body: what the stored rules would do with every idle ship (`would`: start, join, hold, decline,
    no_match) and the targets' next fill. Nothing is started, joined or bought."""
    if body is None:
        return hq.dispatcher.preview()
    draft = Rule.model_validate({**body.rule.model_dump(mode="json"), "id": body.rule.id or "draft"})
    return hq.dispatcher.preview(draft=draft, position=body.position)


@router.get("/rules/{rule_id}")
async def get_rule(rule: KnownRule) -> dict[str, Any]:
    return rule


@router.patch("/rules/{rule_id}", **RESULT)
async def patch_rule(hq: Services, rule: KnownRule, body: RulePatch) -> Any:
    """Replace the given fields of a rule (422 `bad_rule` when the result does not validate). Returns the rule."""
    result = await hq.dispatcher.execute(UpdateRule(rule_id=rule["id"], changes=body.changes()))
    return hq.dispatcher.rule(rule["id"]) if result.ok else command_response(result)


@router.delete("/rules/{rule_id}", response_model=CommandResult, **RESULT)
async def delete_rule(hq: Services, rule: KnownRule) -> JSONResponse:
    """Remove a rule; the operations it started go on."""
    return command_response(await hq.dispatcher.execute(DeleteRule(rule_id=rule["id"])))


@router.post("/rules/{rule_id}/preview", **RESULT)
async def preview_rule(hq: Services, rule: KnownRule) -> dict[str, Any]:
    """Dry run of a stored rule: the idle ships it would act on now (`would`: start, join or hold) and the operation
    or job; nothing is started, joined or bought."""
    found = hq.dispatcher.preview(rule["id"])
    if found is None:
        raise HQError(404, f"unknown rule {rule['id']}", "unknown_rule")
    return found
