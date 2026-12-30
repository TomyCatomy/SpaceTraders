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

Argument names are the same everywhere: `ship` is a ship symbol (`ship`, `prospects`, `extraction_sites` `ships`),
`operation_id` an operation's id (every operation tool; `to_operation_id` in `move_ships`), `rule_id` a rule's,
`waypoint` a site. A wrong or missing name is one short error (`code: bad_arguments`, what is unknown or missing, what
the tool takes), not pydantic's dump.

- Status: `overview` (start here; `attention` items carry `fix` requests; identical items are listed once with a
  `count`, and fix bodies over 120 characters are cut: `detail=true` has them whole), `budget`, `stalled`.
- Budgets: `budgets`, `set_budget` (no `routes`: money held back; `refill_seconds`: an
  allowance per period), `drop_cash` (one-time money), `delete_budget`, `cancel_funding`.
- Fleet: `ships` (filters `state`, `operation_id`, `system`), `ship` (with `mounts`: mining laser vs gas siphon),
  `hold_ships`, `release_ships`, `buy_ships`, `ship_orders`.
- Operations: `operations`, `operation` (params include each extraction site's `drift`), `operation_kinds` (with
  `kind`: the full params schema), `start_operation`, `stop_operation`, `pause_operation`, `resume_operation`,
  `patch_operation` (title, labels, live params, `target`). `start_operation` `ships` is role -> entries, each a ship
  symbol, `{"ship", "site", "mode"}` or `{"buy": {"type", "count", "site", "mode", "max_price",
  ...}}`: `site` and `mode` go inside `buy`. A malformed entry is a short `bad_arguments` error naming the field
  (`ships.extractor.0.buy.type: missing`; the error gives an example `ships` shape). `start_operation` also takes
  `title`, `labels` (stored, listed; `patch_operation` replaces them) and `take`: ships working in a pool leave it
  first (a `ship_in_operation` refusal's first `fix` is this very request with `take`).
- Writes (`add_ships`, `remove_ships`, `move_ships`, `set_site_sale`, `remove_site`, pause / resume / stop, hold /
  release) answer a short confirmation (`ok`, `operation_id`, `ships`, `changed`); `detail=true`: HQ's full answer.
  Tools answer one JSON text (no `structuredContent` copy of it as a string).
- Members and sites: `operation_ships`, `add_ships` (`buy` entries are the inner `{"type", ...}` objects),
  `remove_ships`, `move_ships`, `operation_sites` (with `yields` per site, the `available` modes and each good's `effective` mode),
  `set_site_sale` (`sale`, `goods` {GOOD: transport|here|best|auto|keep|jettison}, `keep` / `jettison` lists, `backup`
  per kept good, `prefer_goods`; an unavailable mode is refused with the available ones as `fix`), `remove_site`.
- Automation: `automation`, `set_automation`, `rules`, `add_rule`, `update_rule`, `delete_rule`, `order_rules`
  (`rule_ids`), `preview_rules`.
- Prospects: `prospects` (kind all / trade / extraction / ships, `system`, `ship`, `drift`, `rank`, `limit`; with
  `ship` and kind extraction every site has `reach`: how that ship gets there, seconds, FUEL kept; `drift` = the
  ship may drift one way), `extraction_sites` (`system`, `ships`, `drift`, `mode`: ranked sites with each ship's
  access).
- Income: `earnings` (total, per ship / operation / kind), `earnings_rates` (net credits per hour per ship),
  `ledger` (`group` of actor_kind / kind / good / ship / actor_id / operation_id / hour with `since` / `until`, else the
  newest entries), `outcomes` (opportunities taken: expected vs actual profit; `kind`, `operation_id`, `since` / `hours`;
  `summary` per kind, rows as short lists under `cols`), `price_history` (market, good, system, hours; newest first, unchanged repeats dropped, `latest_at`),
  `market` (one cached market: imports/exports/exchange, last prices), `markets` (good, optional system, role: who exports /
  imports it; no system: every cached one), `trades` (the trade log, `GET /trades`: each buy lot with its stage, cost,
  revenue and net; `totals` = completed trades only, which is what "trading performance" means), `construction` (a site's materials required / fulfilled / remaining), `api_usage` (requests per
  minute against the limit, by priority, source and status).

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
