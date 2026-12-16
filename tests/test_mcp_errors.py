"""The MCP server's error passthrough, output trimming, resources and the HQ-unreachable case."""
import json

import httpx
from mcp.client import Client
from support.dispatcher import A
from support.hq import park, running_hq
from support.mcp import Agent, agent_for

from mcp_server import HQClient, create_server
from mcp_server.compact import cut, drop_empty, shrink


async def test_a_refusal_passes_hq_error_body_with_fix_and_blocked_by():
    async with running_hq() as hq, agent_for(hq) as agent:
        a = await park(hq, "SHIP-1", A)
        refused = await agent.refused("start_operation", kind="station", ships={"ship": ["SHIP-1"]},
                                      params={"waypoint": A, "stay": True})
        assert refused["ok"] is False and refused["http"] == 409
        assert refused["code"] == "needs_replace" and refused["error"]
        assert refused["fix"] and all("path" in f for f in refused["fix"])
        assert a in json.dumps(refused)  # names the operation holding the ship
        direct = (await hq.http.post("/operations", json={"kind": "station", "ships": {"ship": ["SHIP-1"]},
                                                          "params": {"waypoint": A, "stay": True}})).json()
        assert refused["fix"] == direct["fix"] and refused["code"] == direct["code"]


async def test_unknown_things_and_bad_bodies_are_tool_errors_with_a_code():
    async with running_hq() as hq, agent_for(hq) as agent:
        assert (await agent.refused("operation", operation_id="nope"))["code"] == "unknown_operation"
        assert (await agent.refused("pause_operation", operation_id="nope"))["code"] == "unknown_operation"
        assert (await agent.refused("operation_kinds", kind="nope"))["code"] == "unknown_kind"
        bad = await agent.refused("start_operation", kind="nope", ships={})
        assert bad["code"] == "unknown_kind"
        invalid = await agent.refused("patch_operation", operation_id="x")  # nothing to change
        assert invalid["code"] and "detail" not in invalid


async def test_lists_are_cut_and_detail_gives_everything():
    async with running_hq() as hq, agent_for(hq) as agent:
        rows = await agent.call("ships", limit=1)
        assert len(rows) == 2 and rows[0]["symbol"] == "SHIP-1" and rows[1] == "+1 more"
        assert len(await agent.call("ships", limit=1, detail=True)) == 2  # detail: untouched
        text = (await agent.raw("ships")).content[0].text
        assert " " not in text and "null" not in text  # compact separators, no empty fields


async def test_trimming_helpers():
    assert drop_empty({"a": None, "b": [], "c": 0, "d": False, "e": {"f": ""}, "g": [{"h": None}]}) == {
        "c": 0, "d": False, "g": [{}]}
    assert cut([1, 2, 3], 2) == [1, 2, "+1 more"] and cut([1, 2], 2) == [1, 2] and cut([1, 2], 0) == [1, 2]
    assert shrink({"xs": list(range(5))}, 2) == {"xs": [0, 1, "+3 more"]}


async def test_resources_serve_kinds_and_overview():
    async with running_hq() as hq, agent_for(hq) as agent:
        uris = {str(r.uri) for r in (await agent.client.list_resources()).resources}
        assert uris == {"hq://operation-kinds", "hq://overview"}
        kinds = await agent.client.read_resource("hq://operation-kinds")
        assert "station" in kinds.contents[0].text
        assert "ships_by_state" in (await agent.client.read_resource("hq://overview")).contents[0].text


async def test_an_unreachable_hq_is_a_tool_error():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(refuse), base_url="http://127.0.0.1:1")
    async with Client(create_server(HQClient(http))) as client:
        refused = await Agent(client).refused("overview")
        assert refused["code"] == "hq_unreachable" and "127.0.0.1:1" in refused["error"]


async def test_the_default_url_is_localhost(monkeypatch):
    monkeypatch.delenv("HQ_URL", raising=False)
    assert str(HQClient.from_env().http.base_url).startswith("http://127.0.0.1:8000")
    monkeypatch.setenv("HQ_URL", "http://hq.local:9")
    assert "hq.local:9" in str(HQClient.from_env().http.base_url)
