# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Async Python client library for the [SpaceTraders v2 API](https://api.spacetraders.io/v2). It wraps every HTTP endpoint of the API's OpenAPI spec (v2.3.0) except the socket.io departure-events stream. Python 3.11+. `.gitignore` excludes `.idea/`, `Scripts/` (a Windows venv) and `.env`. See README.md for usage.

Imports are absolute from the repo root (`from client...`, `from models...`), so run code from the repository root.

## Commands

```
pip install -e ".[dev]"      # dependencies are declared in pyproject.toml
ruff check .                 # lint (rules E, F, I; line length 120; E501 ignored in generated models/api.py)
pytest                       # all tests (asyncio_mode=auto, so async tests need no decorator)
pytest tests/test_internal_client.py::test_get_unwraps_data_envelope   # single test
pip install -e ".[codegen]" && python scripts/generate_models.py [--fetch]   # regenerate models/api.py
```

CI (`.github/workflows/ci.yml`) runs `ruff check .` and `pytest` on pushes to `master` and on PRs. Tests use `httpx.MockTransport`; no network access is needed.

## Architecture

Two top-level packages:

- `client/` – API wrappers. `Client.get_client(auth_token, faction, agent_symbol, account_token, ...)` is the async factory entry point. It builds one shared `InternalClient` and the per-tag wrappers exposed as attributes: `agent` (Agents + Accounts), `factions`, `contracts`, `fleet`, `systems`, `server` (status, error codes, supply chain). If the agent token is missing or invalid (`is_valid_auth_token` probes `/my/agent` and treats 401 as invalid), it registers a new agent using `account_token` and `faction` (a `ValueError` if either is missing), then exposes the new token as `client.token` and the full response as `client.registration`. `Client` is an async context manager; `aclose()` closes the httpx client.
- `models/` – `models/api.py` is generated (do not edit) from `spec/openapi.json`, a copy of https://api.spacetraders.io/v2/documentation/json, by `scripts/generate_models.py`. The script hoists inline schemas into named ones before running datamodel-code-generator: request bodies become `<OperationId>Request`, response payloads `<OperationId>Response` (array items `<OperationId>Item`), nested inline objects/enums `<Parent><Field>`; primitive aliases like `WaypointSymbol` are inlined to `str`. Enums are `StrEnum`. Field names stay camelCase like the API.

### Request flow

Domain wrappers call `InternalClient` (`client/httpx_wrapping/internal_client.py`) with a `response_type` (any type pydantic's `TypeAdapter` accepts, e.g. `Ship` or `list[ShipMount]`) and a generated request model. `InternalClient`:
- `request()` sends the body as `model_dump(mode="json", exclude_none=True)`, drops `None` query params, retries 429 after `Retry-After` up to `max_retries`, and raises `client.errors.ApiError` (subclass of `httpx.HTTPStatusError`, with `status_code`, game `code`, `message`, `data`, `request_id`) on error responses.
- `call()`/`get()`/`post()`/`patch()` validate the `{data, meta}` envelope and return `data` as `response_type`; a 204 returns `None` (used by `get_cooldown`). `call_raw()` is for the two unwrapped endpoints (`/` and `/error-codes`).
- `get_paginated_list` requests `limit=20` (the API maximum) page by page until `Meta.total` or an empty page, and truncates to `max_count` (`None` or negative = all).

`client/httpx_wrapping/rate_limit_transport.py` defines `RateLimitTransport`, which wraps another transport and spaces request starts at `max_per_second` (default 2, the API's sustained limit; it also has a 30-request burst pool). `get_client` installs it unless `max_requests_per_second=None`.

### Tests

`tests/test_endpoints.py` has one case per wrapper method asserting method, path and JSON body (the mock answers every request with an error, so no valid response is needed), and `test_every_spec_operation_is_wrapped` fails when an operation in `spec/openapi.json` has no case. Add a case whenever you add or regenerate endpoints.
