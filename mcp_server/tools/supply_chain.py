"""The supply chain: what makes a good and what it feeds; also what a market's exports are made from."""
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.client import HQClient
from mcp_server.compact import render
from mcp_server.tools.base import READ


def chain_rows(chain: dict[str, Any]) -> dict[str, str]:
    """`{export: "import, import"}`, one short line per good."""
    return {export: ", ".join(imports) for export, imports in sorted(chain["exportToImportMap"].items())}


def made_from(chain: dict[str, Any], exports: list[str], imports: list[str]) -> dict[str, Any]:
    """Per export of a market that the chain knows: its `inputs`, and which of them this market `imports`."""
    out = {}
    for export in exports:
        inputs = chain["exportToImportMap"].get(export)
        if inputs:
            out[export] = {"inputs": inputs, "imported_here": [i for i in inputs if i in imports]}
    return out


async def known_chain(hq: HQClient) -> dict[str, Any] | None:
    """The whole chain, or None if HQ cannot give it (a market view is still useful without it)."""
    try:
        return await hq.request("GET", "/supply-chain")
    except ToolError:
        return None


def register(mcp: MCPServer, hq: HQClient) -> None:
    @mcp.tool(annotations=READ)
    async def supply_chain(good: str | None = None) -> str:
        """The game's supply chain. With `good`: `imports` (what makes it) and `feeds` (the exports it is an input
        of). Without: every export with the imports that make it. Global and cached for a day."""
        data = await hq.request("GET", "/supply-chain", params={"good": good})
        return render(data if good else {"fetched_at": data["fetched_at"], "chain": chain_rows(data)}, limit=0)
