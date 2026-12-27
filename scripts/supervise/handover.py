"""At the gate, before expand starts: end what of the startup run no longer makes sense. Extraction, its ships and
the gate's feeds are expand's to end; contracts and shuttles go on until the freighters out-earn them
(`scripts/expand/growth/cut.py`)."""
import logging

from scripts.common.api import DeleteRule, HqClient, HqUnavailable, Policy

log = logging.getLogger("supervise")
OVER = ("startup-survey", "startup-command-survey")  # surveys serve the extraction that is over


async def hand_over(hq: HqClient) -> list[str]:
    """Delete the rules above; safe to repeat. Raises `HqUnavailable` if HQ does not take a change."""
    view = await hq.observation()
    done = []
    for rule in Policy.model_validate(view.policy).rules:
        if not rule.id.startswith(OVER):
            continue
        result = await hq.execute(DeleteRule(rule_id=rule.id))
        if not result.ok:
            raise HqUnavailable(f"rule {rule.id} not deleted: {result.error}")
        log.info("handover: deleted rule %s", rule.id)
        done.append(rule.id)
    return done
