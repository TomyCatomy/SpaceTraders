"""The supply chain: client, model, fetch actor and cache, HQ route and MCP tools."""
from datetime import timedelta

import httpx
from support.cache import fetch, new_cache, world
from support.hq import running_hq
from support.mcp import agent_for

from actors.fetch import FetchMarketState, FetchSupplyChainState
from client.httpx_wrapping.internal_client import InternalClient
from client.systems import Systems
from models.systems.supply_chain import SupplyChain

CHAIN = {"IRON": ["IRON_ORE", "FUEL"], "MACHINERY": ["IRON", "COPPER"], "EQUIPMENT": ["IRON", "PLASTICS"]}
CALL = "GET /market/supply-chain"


def chain_world():
    server = world()
    server.supply_chain = dict(CHAIN)
    return server


async def test_client_unwraps_the_export_to_import_map():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"data": {"exportToImportMap": CHAIN}})

    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    chain = await Systems(InternalClient(http)).get_supply_chain()
    assert seen == ["/market/supply-chain"] and chain.exportToImportMap == CHAIN


def test_inputs_and_outputs():
    chain = SupplyChain(exportToImportMap=CHAIN)
    assert chain.inputs("IRON") == ["IRON_ORE", "FUEL"] and chain.inputs("FUEL") == []
    assert chain.outputs("IRON") == ["EQUIPMENT", "MACHINERY"] and chain.outputs("MACHINERY") == []


async def test_fetch_is_served_from_the_cache_while_young():
    server, cache = chain_world(), new_cache()
    first = await fetch(server, cache, FetchSupplyChainState())
    assert first.result.exportToImportMap == CHAIN and not first.from_cache
    again = await fetch(server, cache, FetchSupplyChainState(max_age=timedelta(hours=24)))
    assert again.from_cache and again.result == first.result and server.calls.count(CALL) == 1
    assert cache.reader.supply_chain().value == first.result
    server.clock.advance(25 * 3600)
    stale = await fetch(server, cache, FetchSupplyChainState(max_age=timedelta(hours=24)))
    assert not stale.from_cache and server.calls.count(CALL) == 2


async def test_hq_route_reads_once_and_filters_by_good():
    server = chain_world()
    async with running_hq(server) as hq:
        whole = (await hq.http.get("/supply-chain")).json()
        assert whole["exportToImportMap"] == CHAIN
        one = (await hq.http.get("/supply-chain", params={"good": "IRON"})).json()
        assert one["imports"] == ["IRON_ORE", "FUEL"] and one["feeds"] == ["EQUIPMENT", "MACHINERY"]
        assert server.calls.count(CALL) == 1  # the second answer came from the cache


async def test_mcp_tools_and_the_market_marks_its_inputs():
    server = chain_world()
    server.add_good("X1-TEST-A1", "IRON", "EXPORT")
    server.add_good("X1-TEST-A1", "IRON_ORE", "IMPORT")
    async with running_hq(server) as hq, agent_for(hq) as agent:
        assert (await agent.call("supply_chain", good="IRON"))["feeds"] == ["EQUIPMENT", "MACHINERY"]
        assert (await agent.call("supply_chain"))["chain"]["IRON"] == "IRON_ORE, FUEL"

        await fetch(server, hq.cache, FetchMarketState(system="X1-TEST", waypoint="X1-TEST-A1"))
        shown = await agent.call("market", waypoint="X1-TEST-A1")
        assert shown["made_from"] == {"IRON": {"inputs": ["IRON_ORE", "FUEL"], "imported_here": ["IRON_ORE"]}}
