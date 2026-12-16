# MCP server

`mcp_server/` lets an LLM agent operate the fleet through HQ's operations interface with few tokens. It is a thin
front end: every tool is one HTTP request to a running HQ, so HQ stays the single source of truth (validation,
refusals, state); the MCP layer only trims outputs and passes errors through. Start HQ first (`python -m hq`), or, for a live run through the startup script (which owns its database, so no
separate HQ can run on it), `python -m scripts.startup ... --serve-hq 8000`: it serves the same HQ app on the run's own
runtime (local hosts only).

## Run

```
python -m mcp_server                  # stdio (what MCP clients launch)
python -m mcp_server --http           # streamable HTTP at http://127.0.0.1:8765/mcp
```

Env: `HQ_URL` (HQ's base URL, default `http://127.0.0.1:8000`), `MCP_HOST` (127.0.0.1), `MCP_PORT` (8765).

**Security:** HQ has no authentication, and neither has this server. stdio is only as reachable as the client
process; the HTTP transport binds `127.0.0.1` by default. Do not bind `--host 0.0.0.0` (or expose either port)
until HQ has auth.

## Client config

Claude Code, `.mcp.json` in the repository root (checked in; the server is named `spacetraders-hq`):

```json
{
  "mcpServers": {
    "spacetraders-hq": {
      "command": "python",
      "args": ["-m", "mcp_server"],
      "env": {"HQ_URL": "http://127.0.0.1:8000"}
    }
  }
}
```

Or against the HTTP transport: `claude mcp add --transport http spacetraders-hq http://127.0.0.1:8765/mcp`.

## Tools

Reads are marked read-only; stop / remove / delete are marked destructive.

- Status: `overview` (start here; `attention` items carry `fix` requests), `budget`, `stalled`.
- Fleet: `ships` (filters `state`, `operation`, `system`), `ship`, `hold_ships`, `release_ships`, `buy_ships`,
  `ship_orders`.
- Operations: `operations`, `operation`, `operation_kinds` (with `kind`: the full params schema), `start_operation`,
  `stop_operation`, `pause_operation`, `resume_operation`, `patch_operation` (title, labels, live params, `target`).
- Members and sites: `operation_ships`, `add_ships`, `remove_ships`, `move_ships`, `operation_sites`,
  `set_site_sale`, `remove_site`.
- Automation: `automation`, `set_automation`, `rules`, `add_rule`, `update_rule`, `delete_rule`, `order_rules`,
  `preview_rules`.
- Prospects: `prospects` (kind all / trade / extraction / ships, `system`, `ship`, `rank`, `limit`).

Resources: `hq://operation-kinds`, `hq://overview`.

## Output and errors

Compact JSON: empty fields dropped, list rows reduced to what an agent needs, lists cut to `limit` (default 25)
with a trailing `"+N more"`. `detail=true` on a read returns HQ's JSON untouched.

A refusal is a tool error whose text, after the SDK's `Error executing tool <name>:` prefix, is HQ's uniform error
body: `ok`, `http`, `error_kind`, `code`, `error`, `fix` (ready-made requests, each `label`, `method`, `path`,
`body`; call the tool that matches the path) and `blocked_by`. An unreachable HQ is `code: hq_unreachable`.

## Code

`mcp_server/tools/` (one module per group with `register(mcp, hq)`), `views.py` (row shapes), `compact.py`,
`client.py` (`HQClient`, error passthrough), `server.py` (`create_server`). Tests: `tests/test_mcp_tools.py`,
`tests/test_mcp_errors.py`, driven in-process over HQ's ASGI app with FakeServer services
(`tests/support/mcp.py`); no network.
