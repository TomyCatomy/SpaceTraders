# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Async Python client library for the [SpaceTraders v2 API](https://api.spacetraders.io/v2). Early stage: there is no README, build config, dependency manifest, linter, tests, or entry point yet. Dependencies in use (install manually): `httpx`, `httpx_auth`, `pydantic` (v2). Uses `typing.Self`, so Python 3.11+. `.gitignore` excludes `.idea/`, `Scripts/` (a Windows venv) and `.env`.

Imports are absolute from the repo root (`from client...`, `from models...`), so run code from the repository root.

## Architecture

Two top-level packages:

- `client/` – API wrappers. `Client.get_client(auth_token, faction, agent_symbol)` is the async factory entry point. It builds one shared `InternalClient` and injects it into the per-domain wrappers exposed as attributes: `agent`, `contracts`, `fleet`, `systems`. If the given token is invalid or missing (`is_valid_auth_token` probes `/my/agent` and treats 401 as invalid), it registers a new agent with a random symbol and sets the returned token.
- `models/` – pydantic models for requests and responses, grouped by domain (`agents/{requests,responses}`, `contracts`, `factions`, `fleet`, `systems`).

### Request flow (spans several files)

Domain wrappers (`client/agent.py`, etc.) call `InternalClient` (`client/httpx_wrapping/internal_client.py`) with a pydantic `response_type`. `InternalClient`:
- Validates every response against the `Data` envelope (`models/data.py`: `{data, meta}`), then validates `data` into `response_type`. `raise_for_status()` is called first, so errors surface as `httpx.HTTPStatusError`.
- `get_paginated_list` uses `Meta.total` from page 1, then fetches pages 2..N via a `page` query param. It builds a dynamic `RootModel` list type per call and supports `max_count`.
- `post_data` wraps the body in `Data(data=...)`, while `post` sends the model as is. Bodies are serialized with `exclude_none=True`.

`client/httpx_wrapping/rate_limit_trasport.py` (filename is misspelled) defines `RateLimitTransport`, a throttling `AsyncHTTPTransport`. It is not currently wired into `Client.get_client`, which creates a plain `httpx.AsyncClient` with `max_connections=10`.

### Gotchas

- Auth header handling is inconsistent: `InternalClient.set_auth_token` sends `Bearer <token>`, but `get_client` sets a `HeaderApiKey(auth_token, "Authorization")` without the `Bearer` prefix when the token validates. Check this before relying on the post-validation path.
- `models/type_aliases.py` is empty.
