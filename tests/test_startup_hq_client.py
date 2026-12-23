"""`HqClient`: a lost reply is reported, never sent again; a refusal keeps HQ's reason and kind."""
import httpx

from scripts.startup.api import ErrorKind, HqClient, StopOperation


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
