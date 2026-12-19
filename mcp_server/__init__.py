"""
The MCP server: HQ's operations interface as tools an LLM agent calls with few tokens.

    python -m mcp_server                      # stdio (the default; for Claude Code, Claude Desktop, ...)
    python -m mcp_server --http               # streamable HTTP on 127.0.0.1:8765, path /mcp

It is a front end like HQ's own HTTP API, and a thin one: every tool is one HQ request (`HQClient`, over HTTP to
`HQ_URL`, default http://127.0.0.1:8000), so HQ stays the single source of truth for validation, refusals and
state; nothing here imports `hq`, `runtime` or `actors`. Outputs are compact JSON (`compact.py`: empty fields
dropped, long lists cut with a "+N more" marker, per-view shapes in `views.py`; `detail=true` returns HQ's full
JSON). A refusal comes back as a tool error whose text is HQ's uniform error body (`code`, `error`, `fix`,
`blocked_by`), so the agent can follow the `fix` requests with the matching tool.

NO AUTHENTICATION, like HQ: stdio is only as reachable as the client process, and the HTTP transport binds
127.0.0.1 by default. Do not bind it beyond localhost until HQ has auth.

Layout: `client.py` (HTTP to HQ, errors), `compact.py` (trimming), `views.py` (shapes), `server.py`
(`create_server`), `tools/` (one module per tool group, each with `register(mcp, hq)`), `resources.py`.
"""
from mcp_server.client import HQClient
from mcp_server.server import create_server

__all__ = ["HQClient", "create_server"]
