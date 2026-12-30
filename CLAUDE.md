# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Async Python client library for the [SpaceTraders v2 API](https://api.spacetraders.io/v2). Early stage, no README; entry points: HQ HTTP API (`python -m hq`) and `python -m scripts.startup`. Python 3.11+ (`typing.Self`). `.gitignore` excludes `.idea/`, `Scripts/`, `.env`, `state.db*`, `state.cache.db*`. Imports are absolute from the repo root (`from client...`), so run code from the repository root.

Faction for the next run (user, 2026-12-30): register the new agent in a random faction other than COSMIC
(pass it as `--faction`); pick among the factions the game lists as recruiting.

Game server uptime monitor: https://status.spacetraders.io/ (check it when the API or the markets seem stuck, before
looking for a bug of our own).

## Commands

```
pip install -e ".[dev]"      # dependencies are declared in pyproject.toml
ruff check .                 # lint (rules E, F, I; line length 120)
pytest                       # all tests, in parallel (pytest-xdist, -n auto); asyncio_mode=auto, so async tests need no decorator
pytest -n0 --pdb             # serially, e.g. to debug
pytest -m "not slow"         # skip the heaviest crash-replay tests (marker `slow`) for a quick loop
pytest --crash-full          # crash-replay tests crash at EVERY request, both modes (CI does this; CRASH_FULL=1 works too).
                             # By default each replay samples at most 8 evenly spread requests per mode
                             # (`tests/harness/sampling.py`); reports expose `expected_scenarios` for the asserts
pytest tests/test_internal_client.py::test_get_unwraps_data_envelope   # single test
python -m scripts.startup --symbol NEW1 --faction COSMIC --token-file tokens/NEW1.token
                             # register a new agent (account token: $SPACETRADERS_ACCOUNT_TOKEN or .env) and run it
                             # until the home gate is complete; run the same command again to resume (--help).
                             # --serve-hq [HOST:]PORT also serves HQ's HTTP API on the run (for the MCP server)
```

- After the gate: `python -m scripts.expand --db startup-NEW1.db --token-file tokens/NEW1.token` (or `--hq URL` of a
  running HQ) explores through the jump gates and trades inside each system it finds (`docs/design/expand.md`).
- A whole run in one command: `python -m scripts.supervise --symbol NEW1 --faction COSMIC --token-file tokens/NEW1.token`
  (HQ, startup, handover, expand until the reset; `docs/design/supervise.md`, investment rules `docs/design/growth.md`).
- HQ (FastAPI + uvicorn): `python -m hq`. Env: `HQ_GAME_URL` (the official API), `HQ_HOST` (127.0.0.1), `HQ_PORT` (8000), `HQ_DB` (`state.db`; HQ resumes every unfinished actor in it, so one process per database), `HQ_CORS_ORIGINS`, `HQ_INITIAL_POLICY` (JSON; only when no dispatcher is stored), `HQ_ENV_FILE` (`.env`), `HQ_GAME_URL` (game API base URL), `HQ_EVENTS_HEARTBEAT` (15 s), `HQ_EVENTS_QUEUE` (1000), `HQ_BACKGROUND_SHARE` (0.5: share of contested API slots for exploring and scouting), `SPACETRADERS_AGENT_TOKEN` (else from the env file; HQ never registers an agent), `HQ_TIMED_READS_PER_MINUTE` (10; 0 off), `HQ_TIMED_READ_LEAD` (60), `HQ_TIMED_MAX_ERRANDS` (20), `HQ_RANKED_READS` (1; 0: probes rotate as before), `HQ_RANKING` (JSON weights). Docs at `/docs`. **No authentication**: never bind beyond localhost.
- MCP server (`mcp_server/`, usage `docs/mcp.md`): `python -m mcp_server` (stdio) or `--http` (`127.0.0.1:8765/mcp`; `--host`/`--port`, `MCP_HOST`/`MCP_PORT`). Calls a running HQ over HTTP (`HQ_URL`, default `http://127.0.0.1:8000`); nothing in it imports `hq`/`runtime`/`actors`; no authentication, keep on localhost. Tools in `mcp_server/tools/` (one module per group, `register(mcp, hq)`), `views.py`, `compact.py`; tests `tests/test_mcp_*.py` (helpers `tests/support/mcp.py`).
- CI (`.github/workflows/ci.yml`): `ruff check .` and `pytest --crash-full` on pushes to `master` and PRs. Tests use `httpx.MockTransport`, no network. `scripts/live_smoke.py` runs against the real API with the agent token from `.env`.

## Architecture

Design and roadmap: `docs/architecture.md`; live run journals: `docs/live-runs/`. **Full per-package descriptions are in `docs/code-map.md`: read the relevant section there before changing a package.**

Code layout: files stay small (at most 150 lines; test files at most 250) and functions short (about 10 lines; a
function that needs much shared state becomes a class). A module that outgrew that is a package of the same name:
its `__init__` keeps the overview docstring and re-exports the public names (with `__all__`), and each submodule
holds one concern under a one-line docstring, so read the `__init__` first and then only the submodule you need.
Large classes are split into a chain of layers, one per submodule, each extending the previous one (e.g.
`Supervisor`, `ActorRunner`, `ApiScheduler`, `CacheReader`, `SqlFetchCache`, `FakeServer`). Submodules of one package
may import each other's `_private` names; code outside a package imports from its `__init__`.

- `client/` – API wrappers (`Client.get_client(...)`, `InternalClient`, `scheduler/` rate limiting).
- `models/` – pydantic request/response models by domain, checked against the official OpenAPI spec.
- `runtime/` – actor runtime: state, `Actor`/`ActorRunner`/`Supervisor`, `StateStore`, cache tables and `FetchCache`, write-back, ledger, control commands, events, api_usage; `runtime/budget/` owns the agent's credits.
- `actors/` – concrete actors: fetch, navigate/travel/jump, contracts, supply, trade, dispatcher, jobs, scout/explore, buy_ships, prospect, construction/build_gate, mining/extraction, `operations/` (read model), `automation/` (rules, targets).
- `hq/` – FastAPI headquarters HTTP API (routes, SSE events, services, settings); calls the `Dispatcher`; nothing in `runtime/` or `actors/` imports `hq`.
- `scripts/common/` (shared: HQ client, serve, decision loop, record, `earning/`) and `scripts/expand/` (`docs/design/expand.md`):
  scripts share code only through `common/` and never import one another. `common/haul/` (the freighters'
  inter-system trading, `docs/design/haul.md`) is run by `scripts.expand` and by `python -m scripts.haul`.
- `scripts/startup/` – startup script (phases BOOT -> ... -> DONE): a pure client of HQ's HTTP API. `scripts/common/serve.py` starts HQ
  in the same process through `hq/launch.py`; `register.py` (using `client/`) is the one other exception.
  `tests/test_startup_imports.py` refuses any other import of `actors`, `client`, `hq`, `models` or `runtime`.
- Tests: shared harness in `tests/harness/` (`FakeServer`, crash injection, `assert_crash_safe`; import as `harness.*`); helpers in `tests/support/<topic>.py` (`support.<topic>`); test files never import each other. Every actor gets a crash-replay test, and `tests/test_step_lint.py` checks its steps.

### Actor rules

- Steps do one thing (at most one API call, no `await` in loops) and return the next phase, `Call(...)` (sub-actor, for reuse), `Spawn([...])` (parallel top-level children, for parallelism; needs a Supervisor; `wait="any"` resumes whenever any child finishes or `busy_until` passes, or on a `Supervisor.nudge` if the step set `awaiting_nudge`, see `newly_finished_children`, and may spawn more), or `None`. Anything that must survive a restart goes on the state, never in locals.
- API calls are written only directly in a step or `reconcile` (`await ctx.api.fleet.dock(...)`), never in helpers, aliases or nested functions. A step may live in another module than its actor's `steps` dict (the lint follows `from X import step`). `runtime/step_lint/` enforces all of this.
- Each step runs on a deep copy of the state (`runtime/state/copying.py` `copy_state`: rebuilds models and containers, shares immutable leaves, about 2x faster than `model_copy(deep=True)`) and commits only on success; `reconcile` runs after a load and after any failed step.
- Step errors whose API error code is in `client/errors.py` `PERMANENT_ERROR_CODES` fail the node at once; others retry with backoff after a reconcile. `busy_until` is waited out plus `StepContext.wait_margin` (1 s).
- Pause/resume/cancel (`Supervisor.pause/resume/cancel`, recursive over spawned actors) apply between steps via `Supervisor.update`; paused actors keep leases and stay paused across restarts; cancel marks the tree `CANCELLED` and keeps rows. `finished_sub`/`finished_children` treat CANCELLED like FAILED.
- New state `kind`s must be unique, and their modules must be imported before stored states are loaded.
- Read game data through fetch actors (`Call(FetchShipState(ship=..., max_age=...))`), not with a GET in your own step, so the cache can serve it later. `max_age=None` means fresh.
- Every actor a supplier runs for a ship is a `CyclicalActor`; extra work (the drop-off Y) is appended to a part
  with a `SequenceActor`. Composite actors expose their parts with `BaseState.pending_parts()` / `done_parts()`;
  reach them with the helpers in `runtime/parts.py` (`for_each_part`, `apply_to_parts`, `history`), never by
  naming another composite's type.
- **Members protocol:** every operation state says which ships it has and takes them live through `BaseState`
  (`runtime/state/protocol.py`): `members()`, `roles()` (`RoleSpec`: live, site, prerequisites), `check_add_members`,
  `add_members`, `pick_members`, `remove_members`, `move_members`, `dependents`. They run inside one
  `Supervisor.update` change, check before they mutate, and are driven only by `MembersControl` (`actors/members/`),
  which leases the result; the dispatcher's add / remove / move commands and handovers (`Handed.to` pool / extraction /
  operation) go through it and never branch on the kind (`actors/dispatcher/members.py`). A new kind implements them on
  its state (a mixin in its package, like `actors/contract_plan/members.py`), keeps `claims()` equal to its members, and
  is added to `tests/test_members_protocol.py`. Design: `docs/design/operations.md`, 4.4 and "Step 3 as built".
- **Errors are uniform:** a refusal is `runtime/control/errors.py` `failure(...)` (or an exception with a `code`, and
  `blocked_by` / `fix`): `CommandResult.code`, `fix` (ready-made requests) and `blocked_by`; HQ routes raise
  `hq/errors.py` `HQError(status, text, code)` instead of a bare `HTTPException`. Every error body has `ok`, `error_kind`,
  `code`, `error`, `fix`, `blocked_by`. Kind limits (`actors/operations/limits.py`) are checked when an actor is started.
- **Ship allocation (the direction):** ships should move between jobs and actors by a utility score, through
  multi-ship actors (`actors/multi_ship/`); see the Roadmap's "Ship allocation by utility" in `docs/architecture.md`.
  The pool interface and manual allocation (the operation member commands and routes, the earnings ledger) are built;
  utility scores and the allocator are not, nor how automatic ranking and manual overrides settle (decided when the
  allocator is built). Next: cyclical pools replace single
  cyclical actors, and re-running a cycle (and how) is asked of the pool, not of the cyclical actor.
- Where a cyclical actor's task is an intra-system trip, by default give it `init` = a `TravelTo` to the trip's
  beginning point and `reset` = the trip back there (the opposite direction). Set them where the cyclical actor is
  built (e.g. `build_suppliers`), never in `CyclicalActor` itself.
- **No direct handoffs.** Moving cargo (or anything else) between two ships is done by the actor above both of them
  (as `MultiStepSupplier` does), never directly between sibling actors, unless it cannot be avoided and the user
  has agreed to it.
- States declare the ships they command with `claims()` (`{ship_lease(self.ship)}`); the Supervisor's `LeaseTable` (`runtime/leases.py`) lets only one unrelated actor hold a ship; the store mirrors leases in the `leases` table, in the same transaction as the state. Conflicts fail `add()`, or the `Call`/`Spawn` step, before any request. Put a ship into the state one step before using it.

### Gotchas

- `models/type_aliases.py` is empty.
- Steps write what action responses show back into the cache with `runtime/writeback.py` (`note_response(ctx, ship,
  result)` after the call; `note_ship` for reconcile GETs, `note_bought` for a bought ship). A cached ship's `fetched_at` is its stalest part
  (nav/fuel/cargo/cooldown), and a ship never read in full gets no write-back. New action steps should do the same.
- Market prices (`tradeGoods`: price, `tradeVolume`) are only returned while one of the agent's ships is at the
  waypoint; `exports`/`imports`/`exchange` are always there. The FakeServer does the same, and can drift prices with
  time (`add_good(..., drift=)`).
- A `Survey` must go back to the API verbatim to extract with it: use `Survey.to_api()` (the raw JSON it was parsed
  from), never a re-dump of the model.
- A ship's flight mode (`fleet.set_flight_mode`) persists for every later navigate. NavigateTo sets the mode of each
  hop (CRUISE unless TravelTo planned BURN or DRIFT) when the ship is not known to be in it, so a ship may be left in
  BURN or DRIFT after a trip; anything that navigates without NavigateTo must set the mode itself.
- BURN (2x fuel, `max(2, 2*round(d))`; time multiplier 12.5) matched a live flight exactly
  (time and fuel). Trips that allow it (`TravelState.allow_burn`, the contract's `burn`) refuel more often; the escape reserve
  stays CRUISE fuel. A tankless ship (probe) is never planned in BURN. A `time_value` prices only fuel burned (at
  `fuel_price`, default the cheapest cached FUEL price, else 100); without one BURN is taken wherever it is faster.
- TravelTo may buy FUEL into the hold (as much as the trip uses, within the free room) and leaves little or none
  there; actors that count free cargo should read the cargo after a trip rather than assume it is as before. At a
  destination farther from fuel than the tank holds it keeps the escape reserve as FUEL in the hold
  (`escape_cargo` units; `TravelState.escape` CARGO_FUEL), or with `drift_escape` 1 fuel to DRIFT out: never sell,
  jettison or transfer FUEL (`keep`). An 80-fuel tank takes one whole FUEL unit and wastes the rest
  (`pour_units`); whether the live API allows `fromCargo` refuels away from a marketplace is unchecked.
- Cache tables have no migrations: after changing `runtime/cache_tables/`, delete `state.cache.db` (it is rebuilt from the API). A cached `FetchMarket` answer is the latest read as returned (price-less unless a ship was there); last known prices are in `CacheReader.market()`/`prices()` with their own `prices_at`. List fetches are served only from complete list snapshots, never from item rows; after changing a list's membership either add to the snapshot (a purchase: `note_bought`, which also covers a fleet read in flight) or `invalidate_list` it (a scrap). Don't invalidate where the change can be applied: the fleet is ~30 requests per full list at 600 ships.
- `FakeClock.sleep` jumps the shared time forward for every sleeper, so parallel actors in tests interleave step by
  step rather than in real time order; an outcome that depends on timing between parallel actors is not stable under
  crash replay (see `MiningWorld` in `tests/test_mining_lines.py`).
- Transfers need both ships at the same waypoint and both docked or both in orbit (4271); extract and survey share the
  reactor cooldown, and so does a jump.
- Leaving the system: `navigate` never does (4202); a jump (`fleet.jump`) needs orbit at a built gate and a built,
  connected destination gate, buys one ANTIMATTER at the origin gate (ledger kind JUMP, about 5,000) and starts a
  cooldown. Only actors given `allow_jump` / `cross_system` / `jump` ever jump.
