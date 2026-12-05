# SpaceTraders client

Async Python client for the [SpaceTraders v2 API](https://api.spacetraders.io/v2), covering every HTTP endpoint
in the API's own OpenAPI spec (v2.3.0). Python 3.11+.

```
pip install -e ".[dev]"
```

## Usage

Run code from the repository root (imports are absolute: `from client import Client`).

```python
import asyncio
from client import Client

async def main():
    # Reuse an agent token, or register a new agent with your account token.
    async with await Client.get_client(auth_token=AGENT_TOKEN, account_token=ACCOUNT_TOKEN, faction="COSMIC") as st:
        print(st.token)  # after a registration this is the new agent's token: save it

        ship = (await st.fleet.list_ships())[0]
        await st.fleet.orbit(ship.symbol)
        result = await st.fleet.navigate(ship.symbol, "X1-AB12-C3")
        print(result.nav.route.arrival, result.fuel.current)

asyncio.run(main())
```

`examples/quickstart.py` is a runnable version that reads tokens from environment variables.

| Attribute | Endpoints |
|---|---|
| `agent` | register, my agent, agent events, my account, public agents |
| `factions` | factions, my faction reputation |
| `contracts` | list/get, accept, deliver, fulfill, negotiate |
| `systems` | systems, waypoints (with type/trait filters), market, shipyard, jump gate, construction, supply |
| `fleet` | ships, purchase ship, orbit/dock/navigate/warp/jump, flight mode, refuel, cooldown, cargo buy/sell/jettison/transfer, survey/extract/siphon/refine, chart, scans, mounts, modules, repair, scrap |
| `server` | server status, error codes, supply chain |

The only endpoint not wrapped is `/my/socket.io` (departure events), which is a socket.io stream, not a request.

List methods fetch every page (20 items per request) unless you pass `count`.

### Errors and rate limits

Error responses raise `client.ApiError` (a subclass of `httpx.HTTPStatusError`) with `status_code`, the game error
`code`, `message`, `data` and `request_id`. `await st.server.get_error_codes()` lists the codes.

The API allows 2 requests per second (plus a burst pool of 30). The client throttles to 2 per second by default
(`max_requests_per_second=` to change it, `None` to turn it off), and retries 429 responses after the server's
`Retry-After`.

## Models

`models/api.py` holds pydantic models for every schema in the API, generated from `spec/openapi.json`, a copy of the
spec the server publishes at https://api.spacetraders.io/v2/documentation/json. Don't edit it by hand. To update it:

```
pip install -e ".[codegen]"
python scripts/generate_models.py --fetch   # --fetch downloads the latest spec first
```

Request bodies are named `<Operation>Request` and response payloads `<Operation>Response`
(e.g. `NavigateShipRequest`, `NavigateShipResponse`).

## Development

```
ruff check .
pytest
```

Tests use `httpx.MockTransport` and need no network. `tests/test_endpoints.py` checks the method, path and body of
every wrapper, and fails if an operation in the spec has no wrapper.
