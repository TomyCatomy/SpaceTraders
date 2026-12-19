"""Helpers of the mcp_server tests: the MCP server over an HQ app (FakeServer services), called in-process."""
import json
from contextlib import asynccontextmanager
from typing import Any

from mcp.client import Client

from mcp_server import HQClient, create_server


class Agent:
    """An MCP client; `call` returns the tool's parsed JSON (and fails on a tool error), `refused` the error body."""

    def __init__(self, client: Client):
        self.client = client

    async def raw(self, tool: str, **args: Any):
        return await self.client.call_tool(tool, args)

    async def call(self, tool: str, **args: Any) -> Any:
        result = await self.raw(tool, **args)
        text = result.content[0].text
        assert not result.is_error, text
        return json.loads(text)

    async def refused(self, tool: str, **args: Any) -> dict[str, Any]:
        result = await self.raw(tool, **args)
        text = result.content[0].text
        assert result.is_error, text
        return json.loads(text[text.index("{"):])  # the SDK prefixes "Error executing tool <name>: "


@asynccontextmanager
async def agent_for(hq):
    """An `Agent` talking to the MCP server whose HQ is the test app behind `hq.http`."""
    async with Client(create_server(HQClient(hq.http))) as client:
        yield Agent(client)
