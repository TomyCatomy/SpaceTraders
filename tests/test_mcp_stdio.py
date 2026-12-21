"""The "real client" check: the MCP server as a stdio subprocess (what Claude Code launches), over a served HQ."""
import asyncio
import contextlib
import json
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from support.hq import running_hq

ROOT = Path(__file__).resolve().parents[1]


class _Local(uvicorn.Server):
    def capture_signals(self):  # pytest's own signal handling stays
        return contextlib.nullcontext()


@asynccontextmanager
async def served(app):
    """`app` (its lifespan already running) on a free local port; yields the base URL."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    sock.setblocking(False)
    server = _Local(uvicorn.Config(app, lifespan="off", log_level="warning"))
    task = asyncio.create_task(server.serve([sock]))
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        await task
        sock.close()


async def test_a_stdio_mcp_client_lists_and_calls_tools_over_hq():
    async with running_hq() as hq, served(hq.app) as url:
        params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=ROOT,
                                       env={"HQ_URL": url, "PATH": "/usr/bin:/bin"})
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"overview", "operations", "start_operation", "prospects"} <= names
            overview = await client.call_tool("overview", {})
            assert not overview.is_error and json.loads(overview.content[0].text)["ships_by_state"]["idle"] == 2
            operations = await client.call_tool("operations", {})
            assert not operations.is_error and json.loads(operations.content[0].text) == []
