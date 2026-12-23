"""`HqClient`: a lost reply is reported, never sent again; a refusal keeps HQ's reason and kind."""
import httpx
from support.hq import running_hq

from actors.dispatcher import DispatcherPolicy
from scripts.startup.api import ErrorKind, HqClient, Policy, Rule, StopOperation
from scripts.startup.rules import rule_commands


async def test_a_lost_reply_is_reported_and_not_sent_again():
    sent = []

    def lose(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.path)
        raise httpx.ReadError("cut", request=request)

    client = HqClient("http://hq", transport=httpx.MockTransport(lose))
    result = await client.execute(StopOperation(operation_id="op"))
    await client.rescan()  # best effort: no error
    await client.close()
    assert not result.ok and result.error_kind == ErrorKind.UNAVAILABLE
    assert sent == ["/operations/op", "/automation/rescan"]


async def test_a_refusal_keeps_the_reason():
    body = {"ok": False, "error": "it ended", "error_kind": "conflict"}
    client = HqClient("http://hq", transport=httpx.MockTransport(lambda _: httpx.Response(409, json=body)))
    result = await client.execute(StopOperation(operation_id="op", release=True))
    await client.close()
    assert not result.ok and (result.error, result.error_kind) == ("it ended", ErrorKind.CONFLICT)


async def test_hq_takes_the_update_of_a_changed_rule():
    def rule(ship: str) -> Rule:
        return Rule.starting("survey_sites", id="startup-survey", ships=[ship])

    async with running_hq(policy=DispatcherPolicy(rules=[rule("A-5").model_dump()], rescan_seconds=None)) as hq:
        wanted = {"rules": [rule("A-6").model_dump()], "rescan_seconds": None}
        stored = hq.dispatcher.observation()["policy"]
        (_, _, update), = rule_commands(Policy.model_validate(wanted), stored)
        client = HqClient("http://hq", httpx.ASGITransport(hq.app))
        result = await client.execute(update)
        await client.close()
        assert result.ok, result.error
        assert hq.dispatcher.observation()["policy"]["rules"][0]["match"]["ships"] == ["A-6"]
