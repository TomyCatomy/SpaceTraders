# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Async Python client library for the [SpaceTraders v2 API](https://api.spacetraders.io/v2). Early stage: no README yet; the entry points are the HQ HTTP API (`python -m hq`) and the startup script (`python -m scripts.startup`). Uses `typing.Self`, so Python 3.11+. `.gitignore` excludes `.idea/`, `Scripts/` (a Windows venv), `.env`, `state.db*` and `state.cache.db*`.

Imports are absolute from the repo root (`from client...`, `from models...`), so run code from the repository root.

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
python -m scripts.startup --symbol NEW1 --faction COSMIC --token-file tokens/NEW1.token --target-credits 1000000
                             # register a new agent (account token: $SPACETRADERS_ACCOUNT_TOKEN or .env) and run it
                             # to a complete gate + spare cash; run the same command again to resume (--help).
                             # --serve-hq [HOST:]PORT also serves HQ's HTTP API on the run (for the MCP server)
```

HQ (the headquarters HTTP API, FastAPI + uvicorn): `python -m hq` from the repo root. Env vars: `HQ_HOST` (default `127.0.0.1`), `HQ_PORT` (8000), `HQ_DB` (`state.db`; HQ resumes every unfinished actor stored there, so one process per database), `HQ_CORS_ORIGINS` (comma-separated), `HQ_INITIAL_POLICY` (JSON; only used when no dispatcher is stored), `HQ_ENV_FILE` (`.env`), `HQ_EVENTS_HEARTBEAT` (15 s), `HQ_EVENTS_QUEUE` (1000), `SPACETRADERS_AGENT_TOKEN` (else read from the env file; HQ never registers an agent). OpenAPI docs at `/docs`. **No authentication**: never bind it beyond localhost until auth exists.

MCP server (`mcp_server/`, usage: `docs/mcp.md`): `python -m mcp_server` (stdio) or `python -m mcp_server --http` (streamable HTTP, `127.0.0.1:8765/mcp`; `--host`/`--port`, `MCP_HOST`/`MCP_PORT`). It calls a running HQ over HTTP (`HQ_URL`, default `http://127.0.0.1:8000`), nothing in it imports `hq`/`runtime`/`actors`; no authentication either, keep it on localhost. Tools in `mcp_server/tools/` (one module per group, `register(mcp, hq)`), shapes in `views.py`, trimming in `compact.py`; tests `tests/test_mcp_*.py` (helpers `tests/support/mcp.py`).

CI (`.github/workflows/ci.yml`) runs `ruff check .` and `pytest --crash-full` on pushes to `master` and on PRs. Tests use `httpx.MockTransport`; no network access is needed. `scripts/live_smoke.py` runs against the real API with the agent token from `.env`.

## Architecture

Five top-level packages, plus `scripts/` (design and roadmap: `docs/architecture.md`; live run journals: `docs/live-runs/`):

Code layout: files stay small (at most 150 lines; test files at most 250) and functions short (about 10 lines; a
function that needs much shared state becomes a class). A module that outgrew that is a package of the same name:
its `__init__` keeps the overview docstring and re-exports the public names (with `__all__`), and each submodule
holds one concern under a one-line docstring, so read the `__init__` first and then only the submodule you need.
Large classes are split into a chain of layers, one per submodule, each extending the previous one (e.g.
`Supervisor`, `ActorRunner`, `ApiScheduler`, `CacheReader`, `SqlFetchCache`, `FakeServer`). Submodules of one package
may import each other's `_private` names; code outside a package imports from its `__init__`.

- `client/` – API wrappers. `Client.get_client(auth_token, faction, agent_symbol)` is the async factory entry point. It builds one shared `InternalClient` and injects it into the per-domain wrappers exposed as attributes: `agent`, `contracts`, `fleet`, `systems`. If the given token is invalid or missing (`is_valid_auth_token` probes `/my/agent` and treats 401 as invalid), it registers a new agent with a random symbol and sets the returned token.
- `models/` – pydantic models for requests and responses, grouped by domain (`agents/{requests,responses}`, `contracts`, `factions`, `fleet`, `systems`). Checked against the official OpenAPI spec (`https://api.spacetraders.io/v2/documentation/json`); some class names differ from the spec's.
- `runtime/` – actor runtime: `state/` (persistent `BaseState` trees), `actor/` (`Actor` base, `ActorRunner`, `Call`, `Spawn`), `store.py` (SQLAlchemy `StateStore`: `actors` and `leases` tables), `db.py` (`RuntimeBase`/`CacheBase`: `runtime` and `cache` schemas; on SQLite the cache is `state.cache.db`, attached), `cache_tables/` (cache tables: ships, systems, waypoints, waypoint traits, markets, market goods with prices, shipyards and their ship types with prices, agents, contracts, `price_history`: every priced read, one point per good, `constructions`: sites as last seen, for views only), `fetch_cache.py` (`FetchCache` hook, set as `StepContext.cache`), `cache/` (`SqlFetchCache(store.engine)`, the persistent `FetchCache`, with `invalidate_list(key)`; `CacheReader` queries such as `cheapest(good)`; write-back `note_*` methods), `writeback.py` (`note_response` / `note_ship` / ...: steps write what action responses show into the cache, if it takes them, including the credits moved into the `ledger` (`ledger.py`: entries per ship and per top-level actor; `CacheReader.earnings`)), `control/` (`Command`s and `DispatcherControl`, the dispatcher's control API; `operations.py`: `StartOperation` (with `replace`: stops the single-ship operation holding a ship; refuses pool / extraction / multi-ship holders), `AddMembers`, `RemoveMembers`, `MoveMembers`, `StopOperation`, `UpdateOperation`; `automation.py`: the rule commands; `allocation.py`: `hold_ships`, `release_ships`; `extraction.py`: `set_extraction_sale`, `remove_extraction_site`; `buying.py`:
`buy_ships` (`BuyShipsOrder`: buy and hand over, `then` checked before buying)), `events/` (`supervisor.events`: a non-blocking `EventBus` of `RuntimeEvent`s, published after every committed step, control change, start and finish; bounded per-subscriber queues that drop and send `lagged` instead of blocking), `supervisor/`, `leases.py`, `clock.py`, `step_lint/`, `api_usage/` (`ApiUsageRecorder`: a scheduler observer
  counting every sent request per minute, endpoint template, method, priority, source (top-level actor kind) and
  status class into the runtime table `api_usage`, flushed every 60 s and on exit; `ApiUsageReader` and the pure
  views behind HQ `/requests*`).
- `runtime/budget/` – the budget, the one owner of the agent's credits (design: `docs/design/budget.md`): `Budget`
  (`StepContext.budget`, None = off; persistent `budget_claims` table; `ask` / `spent` / `release` / `release_owner` /
  `sweep` / `room`), the pure ranking (`ranking.py`: contract goods, then ship purchases by expected payback per credit
  (`scoring.py`), then the gate; trade working cash unranked and lean), `BudgetTag` (how BuyGood is told to ask),
  `budget_view` (HQ `GET /budget`, `waiting_on_cash` attention items). Spenders: BuyGood with a tag (contract goods,
  gate), BuyShips (`actors/buy_ships/budget.py`), TradeState (`actors/trade/budget.py`); never check your own floor.
  Claims are released at the end of their owner's runner, swept by the dispatcher's PLAN, and lapse after 30 min.
- `actors/` – concrete actors: `fetch/` (`FetchShip`, `FetchShips`, `FetchWaypoints`, `FetchMarket`, `FetchShipyard`, `FetchJumpGate`, `FetchConstruction` (never cached), `FetchAgent`, `FetchContract`, `FetchContracts`: one read each as a `Call`-able sub-actor with a typed `result` and a `max_age`), `navigate/` (`NavigateTo`, one hop; sets the flight mode, buys FUEL as cargo and refuels from it when told), `travel/` (`TravelTo`, multi-hop with refuel
  stops, FUEL carried in the hold, an escape fuel reserve on arrival and DRIFT when CRUISE cannot get there; with
  `allow_burn` (off by default) BURN hops too, the fastest route with more refuel stops; with a `time_value`
  (credits/s) routes are ranked by time at that value plus fuel burned, so BURN only where it pays; a
  `SequenceBase` whose steps are its hops, one `NavigateTo` each; a `dest` in another system needs `allow_jump`
  (default off: NoRouteError) and then runs a `Journey` (`journey.py`: TravelTo our gate, `JumpTo`, TravelTo on; one
  jump only)), `jump/` (`JumpTo`, kind `jump`: one jump from the gate the ship is at, waiting out a cooldown, never
  repeated after a lost response; `JumpLink` / `cached_links` / `gate_view`: links and jump costs from the cache,
  `DEFAULT_ANTIMATTER_PRICE`, `DEFAULT_JUMP_COOLDOWN` (a guess, used only where no jump was observed: the jump response's cooldown is cached per system pair in `jump_cooldowns`, `jump_cooldown(reader, origin, dest)` is the one reader planners call); HQ `/systems/{s}/jump-gate`), `sequence.py` (`SequenceBase`: steps run one after
  the other as sub-actors, with hooks `build_step` / `step_done` / `step_failed` / `before_step`; `SequenceActor`
  (`SequenceState`, kind `sequence`): the plain one over a list of actor templates), `cyclical/` (`CyclicalActor`:
  one cycle of a ship's work, then it ends and its parent starts the next; parts `init` / `reset` / `terminate` /
  `start` (a `ConditionState`) / `task`, each an actor or None (skipped); the `prepare` flag INIT / RESET (default) /
  TERMINATE picks init or reset before the condition and task, or terminate instead of them, once no more work
  will come), `sell/` (`SellCargo`: sell what is aboard, each good at the best known market; the suppliers'
  `terminate` part), `contract_plan/` (`PlanContract`: picks or negotiates a PROCUREMENT
  contract, finds a seller per good (cheapest known, else nearest), decides per good once whether running
  extraction operations carry part of it instead of or besides buying (`sourcing.py`: a pure documented rule, an
  operation is used only if its opportunity cost, its normal profit over the time it would be diverted, is below
  what buying the same units costs, and extraction supplies at most what it yields in twice the buy-only time, the
  rest is bought; job param `extraction` `auto` (default) / `never`; recorded as `ContractPlanState.sourcing`, shown on
  HQ `/operations`), builds one supplier per buying ship, accepts, asks the operations to carry their share (phase
  DIVERT: `diversion_request()`, served by the dispatcher through `claim_diversion` like loans, the operation does
  every delivery itself: `actors/extraction/diversion.py`, a claim on its state that puts a DeliverContract before its
  sale, lapses with its window or when the plan ends; FulfillContract counts what the operations still owe as
  pipeline, `ContractState.diverted`), then `Call`s FulfillContract; operations of other systems count too when cached built gate links join them to the plan's system (`xsys.py`: route there and back, 2-way ANTIMATTER in `jump_cost`, cooldowns in the lead; the transport's DeliverContract jumps with `allow_jump` + `via`, delivers and returns to where it started; buyers and sellers stay in the plan's system; ANTIMATTER is not a budget spender); the `contract` job (there is no `mine_contract`
  and no miner/hauler role: mining a contract's good is the extraction operations' work); buyers may leave a
  running haul after their batch (`ContractState.leaving` / `gone`); its `burn` (job param, default true) and `time_value` (default `CONTRACT_TIME_VALUE`, 20
  credits/s, a documented constant) are passed into every supplier part and drop-off, so all of the contract's trips
  may BURN where it pays; with `borrow` (default 3) it asks the Dispatcher, before building suppliers, for up to that
  many pool ships as extra buyers when the bought goods need more holds (`BaseState.ship_request`/`offer_ships`,
  phase BORROW, waits `BORROW_WAIT`); the ships go back to their pools when the plan ends; buyers are paced by the
  contract's payment per unit (`limits.py`: a soft `pace_above` that sizes batches but never stops a buyer, so an
  accepted contract never stalls on price; an explicit `max_unit_price` replaces it as the one, hard, limit); before accepting it records
  `expected_margin` (`margin.py`: payment less goods at known prices and CRUISE fuel) and accepts even at a loss
  (`accepted_at_loss`: no decline endpoint, negotiating is refused while an offer is open; it never waits for a better
  one)), `contract/` (`FulfillContract`: receives an accepted contract and supplier templates; spawns
  capped batches of them so that the batches' reported `pipeline` covers what is still needed, cuts them
  (`cut_supply`) when too much flows, fulfills, then winds the suppliers down with a TERMINATE batch each;
  `stop_contract` gets there early; `impact.py`: limited buyers get per market only the units that market sells
  under their limit, less running batches there; the rest `waiting`, never a failure; a soft limit
  (`SupplierState.soft_limit()`) holds nothing back: every batch the good needs goes, whatever the price), `supply/` (the interfaces: `SupplierState` (a good, a cap `units`,
  a `dropoff`, the reported `pipeline`, the `prepare` flag for its cyclical actors, `price_limit()`), `DropOffState` ("do Y with the
  good on this ship") and `AcquireState`; `BuyGood` (with a price limit: re-reads the price every lot and takes
  turns at a market, `trade_lease`, `turns.py`); `impact.py`: `observed_step` (price step per lot from our ledger),
  `price_now`, `units_under` (units bought before the price passes a limit); `DirectTradeSupplier`: one cyclical actor whose task is
  `SequenceActor([BuyGood, drop-off])`), `multi_step/` (`MultiStepSupplier`: a list of steps of `CyclicalState`
  templates, one per ship; first-step tasks acquire then `OfferState` (stand by at the meeting point), later steps
  wait on a `ReceiveState` condition there; the last step's task ends with the drop-off; the supplier itself does
  every transfer between ready legs and restarts haulers while their givers run), `deliver/` (`DeliverContract`, the contract drop-off, with `allow_jump` / `via` / `back`: a contract in another system, then back to `home`; the
  `deliver` job), `trade/` (`TradeRoute`: the pure planner `plan_trades` picks the best
  good/buy/sell route from cached prices (moved by our ledger trades since each read and by the other trade actors'
  pending plans: `impact.py`, against herding), each leg priced in CRUISE and (with `burn`, default true) BURN, then buys,
  travels (valued at the plan's profit per second) and sells in rounds; DONE with a `reason` when no route
  pays; `history`: each round's plan next to its outcome; the `trade` job; `cross_system` (off by default): also the
  systems our gate links, each jump priced at its ANTIMATTER and its cooldown as time (`plan_trades(jumps=)`)), `dispatcher/` (`DispatcherActor`, a persistent actor assigning jobs to idle
  ships per policy, and `Dispatcher`, the long-running object implementing `DispatcherControl`, with the manual
  allocation commands over `MultiShipControl` and the pool views; ships taken out of pools are `held` from it; `lending.py`: lends idle pool ships and `lendable()` copies (a trade round with an empty
  hold), never a pool's last running copy, to actors that ask (`ship_request`), recorded in `DispatcherState.loans`
  and in the pool's `lent` (the pool does not end while a ship is on loan); when the borrower ends each ship rejoins
  its pool, which runs a copy on it again, or the pool gives it up (`unlend`)), `jobs/` (`JOBS`
  registry: job kind -> state factory; register new job kinds there, never edit the dispatcher; a factory registered
  with `wants_context=True` also gets a `JobContext` with the cache reader, the idle ships and the running actors;
  `station` with `then` (as `/ships/buy`'s) runs a `Station` actor (`actors/station.py`) that hands the ship over on
  arrival through the dispatcher's handover machinery, never idle),
  `scout/` (`ScoutMarkets` spawns one `ScoutProbe` per probe with `wait="any"` and restarts failed ones with
  backoff; each probe parks at or rotates through its markets and re-reads them once per `refresh` at BACKGROUND
  priority (and the shipyard, where the market is one), so prices reach the cache; a probe never leaves a waypoint
  without reading its market and shipyard unless the cache shows a read under a minute old (`here.py`, a user rule),
  and visits where it is first, then never-read shipyards, then never-read markets; the
  `scout` job's probes are `balanced`: after every market each takes its share of `system_shares` (the system's
  closed tour cut into arcs of about equal work, `split.py`, matched to probes keeping what they scout, `shares.py`),
  computed alike by every probe and by the job for newcomers, so shares follow probes as they come and go, with no
  handoff; `CacheReader.first_read(system)` and HQ `/systems/{s}/scouting` show first-read progress and shares),
  `explore/` (`Explore`, kind `explore`, one at a time (lease `explore`): probes expand through the jump gates; claims
  (one probe per system) live in its state; per probe it spawns `TravelTo` (`allow_jump`, `via`), `BuyShips` (on
  arrival at a system, at a normal probe price, within `credit_reserve`, `then` hold) and a `ScoutLeg` (balanced
  `ScoutProbe` rounds until `first_read` is complete: onward probes leave only then); systems without a probe yard are
  supplied from the nearest one that has it; params `credit_reserve` (500,000), `max_probe_price`, `probes_per_system`,
  `max_probes`, `max_systems`, `max_depth`, `keep_scouting`; the `explore` job; HQ `GET /explore`),
  `buy_ships/` (`BuyShips`: buys an order of
  ship types with a "presence" ship at the shipyard (by default the cheapest known yard per type in ANY known system
  the presence ship can reach, jumping there, several jumps via TravelTo `via`; `delivery` (off by default) ranks by
  price + fuel, jumps and ship time at `time_value` to where the ship is first needed (`deliver_to` / `then`), top 3
  in `sources`; a ship bought away from its target goes there by a `station` job first (`deliver.py`); a given
  `shipyard` or `system` keeps the old in-system choice), or with none
  where a ship of ours is already docked there (a `stay` probe), one purchase per step; counts what is still needed from the
  fleet listing, never from counters; the `buy_ships` job grows the fleet to a target; `allow_jump` / job param `jump`:
  the presence ship jumps to a shipyard in another system; `then` (also the `BuyShipsOrder` command and HQ `POST
  /ships/buy`): what each ship bought is for (a job, a hold, a running pool or extraction by role; one for all or a list
  in purchase order), claimed in the purchase commit and handed over by the Dispatcher (`actors/dispatcher/handover.py`,
  recorded in `DispatcherState.handovers`), never idle in between; `known_fleet()` keeps the dispatcher off ships
  the order has not listed yet; the order waits in HAND until each is `handed`; `max_unit_price`), `prospect/` (`ProspectSystems`: reads our jump gate, its construction and connections, and every connected system's waypoints and markets into the cache, no ship needed; `system_prospects` guesses each system's best trade routes from listings at typical known prices, for ranking; HQ `/systems/{s}/prospects`; `opportunities/`: `Prospecting`, read-only views over every known system from real cached prices, reusing `plan_trades` (`plan_routes`), `rank_sites` / `with_earnings` / `nearby_markets`, `known_links` + `multi_jump_links` and `ship_prices`: trade routes intra and inter (net of jumps; per hour over the full cycle buy->sell + return sell->buy, return jump included: `leg_seconds`, `return_seconds`, `cycle_seconds`, `return_cost`, `cycle.py`; `plan_trades` unchanged; with `ship` (a cached ship; `reach.py`, 404 unknown, 422 no cached position) each route also has `reach_seconds` / `reach_cost` (that ship's one-off trip to the buy market, jumps included, priced by `cycle.best_leg`) and `first_cycle_per_hour`, and `rank=first_cycle` orders by it), extraction sites with spot markets and drone sellers, ship price outliers, one ranked list; HQ `/prospects*`), `construction/` (`SupplyConstruction`, the construction drop-off: travel to the site,
  dock, supply what is aboard, capped at what is still required), `build_gate/` (`BuildGate` + `gate` job: reads the
  site each round and buys each missing material at the cheapest known seller with DirectTradeSuppliers whose BuyGood
  re-reads the market every lot and stops above the round's unit price (`stop_above`: `max_unit_price`, else the known
  price x 1.25), within `credit_reserve`, at most `units_under(...)` per material less running batches (the rest
  waits); borrows pool ships like contracts; no ship of its own needed via `POST
  /actors`), `stay.py` (`Stay`: hold a ship at a waypoint until cancelled, e.g. a probe at a shipyard; the `stay`
  job), `multi_ship/` (`MultiShipState` pools: an actor template run once on each ship of a changing set
  that meets `ShipPrerequisites`, DONE when every copy has ended and no ship is on loan (`lent`); a copy that ends
  DONE `out_of_work()` (a trade run with no paying route) runs again after `NO_WORK_RERUN` (`reruns`), so such a pool
  ends only when its ships are taken out; `CyclicalMultiShipState` takes only cyclical
  templates, with an optional init actor per ship; `MultiShipControl` adds ships by id or id list, removes them by
  id or by count (returning the freed ids; `allow_finish_task` lets a cyclical copy finish its task first), and
  raises an `AllocationError` on any erroneous request; the base for allocating ships by utility),
  `routing/` holds
  the pure fuel/time formulas and the Dijkstra planner (modes CRUISE, BURN, DRIFT; fastest first, fuel not part of
  the cost, unless a `time_value` makes the cost credits: `CostModel`; DRIFT stays last; BURN formulas checked live); the test FakeServer uses the same formulas and logs `flights`. `survey/`
  (`SurveyWaypoint` + `survey` job): a surveyor ship surveys an asteroid, paced by its cooldown, into the cache's
  `surveys` tables (`CacheReader.best_survey` / `waypoint_yield`, `SqlFetchCache.drop_survey`). `mining/`
  (`MineGood`, the mining acquisition: extract at an asteroid with the best cached survey, survey when it can and none
  has the good, jettison other yields, until `units` gained or the hold is full). `extract/` (`ExtractCargo`, kind `extract_cargo`: extract (MINE, best
  survey by value) or siphon (SIPHON, `fleet.siphon`) at one site until free room is under one yield, jettisoning
  only goods no market buys). `extraction/` (`Extraction`: extraction sites, one actor over every site's extractors,
  parked store ship and surveyor, and the transports they share; it does every transfer; transports sell with
  `SellCargo(route=True)`, a per-trip sale route priced with our own impact; `rank_sites` / `survey_candidates`; the
  `extraction` and `survey_sites` jobs; store and transports from params or pool loans; far sites: trips carry FUEL,
  a site's `drift` / `SurveyState.one_way` fly there keeping only the fuel to drift out; `access.py`: how each ship
  reaches a site, for the ranking and HQ `extraction-sites?ships=&drift=`; a transport leaves once the site will fill
  it on arrival (`departure.py`, from each extractor's measured `rates.py`); goods worth less than `min_value_share`
  x the site's best are jettisoned; `ExtractionControl` adds, removes (after their cycle) and moves ships of a
  running extraction by role, like MultiShipControl, with `drift` for far sites (`reach.py`: found per ship and site
  from `access.py` when not given); a site left without extractors winds down (`closing.py`: store and surveyor
  released, site dropped, no site left: DONE; `remove_extraction_site`, HQ `DELETE /operations/{id}/sites/{w}`); `sizing.py`: `transports_needed`; `earnings.py`: credits per
  hour per extractor per site; `sale.py`: a site's `sale` mode, chosen per extractor cycle:
  `transport` (default), `here` (no store or transports: the extractors sell their own cargo at the markets within
  `SELL_HERE_DISTANCE` (10, `nearby.py`) that buy its goods, `SellCargo(markets=sell_at)`, checked when set:
  `NoSaleMarket`), `auto` (here, or transports once they net 25% more; never extractors travelling), `best` (manual
  only: extractors carry their cargo away; discouraged); job param / `AddMembers` / `MoveMembers` `sale`,
  switched live by `set_extraction_sale` (HQ `PATCH /operations/{id}/sites/{w}`); HQ `extraction-sites`
  `market_here`); `diversion.py`: a contract plan's claim on units of a good (`ExtractionState.diversions`), carried to
  the contract by the transports (or the extractors of a sell-here site) before they sell the rest, lapsing with its
  window or its holder. FakeServer: `add_gas_giant`.
- `actors/operations/` – the operation read model (design: `docs/design/operations.md`, step 1): `Operation` records in `DispatcherState.operations` (id = top-level actor id; kind, title, members by role, params, origin, one status enum, lifecycle history; kept by the dispatcher's PLAN step, which also backfills from the stored actors; immutable, pruned), `kinds.py` (operation kinds, roles, limits), `describe.py` (status, params per state kind; members come from `BaseState.members()`), `sync.py` (`note`, `adopt`, `refresh`), `views.py`; HQ `GET /operations`, `/operations/{id}`, `/operations/kinds`. Step 6 adds the start door: `OPERATION_KINDS` (`kinds.py`: roles, params models in `params.py` with `x-live`, `needs.py`,
  limits), `POST /operations` (`StartOperation`, `actors/dispatcher/start*.py`: ships by role, `{buy}` entries through the
  handover machinery, an operation with only buy entries is a record plus `DispatcherState.starts` until its first ship
  builds the actor), `PATCH` of live params (`live.py`); trade and scout are pools, `station` with `stay` parks a ship.
- `actors/automation/` – automation (design: `docs/design/operations.md`, "Step 7 as built"): `Rule` (`match`, `do` = one of `join` / `start` / `hold`, `limits`) in `DispatcherPolicy.rules`, and `Target` (ships / per-role counts, optional `buy` with a required `credit_reserve`) in `DispatcherState.targets`. The dispatcher's PLAN (`actors/dispatcher/choose.py`, `fill.py`, `join.py`) fills a target's shortfall from idle ships, then by one purchase, before it tries the rules; a rule's start passes `check_limits` like `POST /operations`; START (`execute.py`) joins or orders. HQ: `/automation`, `/automation/rules*` (CRUD, order, preview), `PATCH /operations/{id}` `target`. There is no whole-policy route: rules are edited one by one.
- `hq/` – the headquarters HTTP API (FastAPI): `app.py` (`create_app(services=None, settings=None)`: lifespan and routers), `routes/` (the endpoints, one module per area: health, actors (low-level: `GET /actors`, `/actors/{id}`, `/leases`, `POST /actors` starts a raw actor from a state as JSON; lifecycle is `/operations/{id}`), events, cache (with `/earnings`, `/ledger` (`group=` actor_kind/kind/good/ship/actor_id/hour, repeatable, with `since`, `until`: grouped sums in SQL, `runtime/cache/ledger_groups.py`) and `/price-history`), shipyards (`/shipyards/{waypoint}`, `/ship-types/{type}/prices`), prospects (`/systems/{system}/prospects`, `/systems/{system}/jump-gate`), opportunities (`/prospects`: every kind ranked, `/prospects/trade`, `/prospects/extraction`, `/prospects/ships`; `system`, `kind`, `limit`, `max_age`), scouting (`/systems/{s}/scouting`), extraction (`/systems/{s}/waypoints?type=`, `/surveys`, `/systems/{s}/extraction-sites`, `/systems/{s}/survey-candidates`, `/earnings/rates`: net credits per hour per ship), orders (`POST /ships/buy`, `GET /ships/orders`), explore (`GET /explore`), requests (`/requests`, `/requests/endpoints`, `/requests/summary`: API usage
across restarts; `/health`'s `scheduler.recorded`), stalled (`GET /actors/stalled?minutes=`: running actors whose steps
make no progress (never one that waits by design: a state's `parked()` note puts it under `parked` instead) (`runtime/state/progress.py`: `progress_at`, `idle_steps`, `progress_ignores`, `progress_note()`;
`runtime/stalled.py`) and ships no actor holds, with where they are; counts in `/health`'s `stalled`), fleet (`/fleet/ships[/{ship}]`: one state per ship, `idle | working | incoming | held`, derived on read by `ship_state()` in `actors/dispatcher/ship_states.py` from the scan, the handover / loan records and the leases, with the operation and role holding it and its backoff; `POST /fleet/ships/hold|release` refuse working and incoming ships with a `code` and `fix` requests), overview (`GET /overview`: credits, net per hour, ships by state, running operations, `attention` items each with a ready-made `fix` request: `hq/overview.py`, `hq/attention.py`), construction (`/systems/{s}/waypoints/{w}/construction`, from the
  cache)), `deps.py` (dependencies; `CommandResult.error_kind` maps to 404/409/422/503/501), `sse.py` (the `/events` stream), `services.py` (`HQServices`: dispatcher, `CacheReader`, scheduler, clock; `live_services(settings)` wires the real process), `settings.py` (env vars), `schemas.py` (response models), `__main__.py` (uvicorn; `HQServer` ends event streams on the shutdown signal). `GET /events` streams the event bus as Server-Sent Events (snapshot first, `Last-Event-ID` replay from a 1000-event history, heartbeat comments). Operation routes (design step 5; `hq/routes/operation_{lifecycle,ships,sites}.py`): `POST /operations/{id}/pause|resume`, `DELETE /operations/{id}?release=` (stop, ships held), `PATCH` (title, labels), `/operations/{id}/ships` (GET, POST add, `/remove`, `/move`, `DELETE .../{ship}`) and `/sites` (GET, `PATCH|DELETE .../{waypoint}`) over the commands in `runtime/control/operations.py` (`actors/dispatcher/operation_ops.py`, `moves.py`) and the members protocol, never by kind; every `fix` request names them. The routes of the old pool, extraction, policy and job model are gone (design, "Step 9 as built"). HQ calls the `Dispatcher`; nothing in `runtime/` or `actors/` imports `hq`. Tests (`tests/test_hq_*.py`, helpers in `tests/support/hq.py`) pass their own services factory (FakeServer, in-memory store) and call the app over `httpx.ASGITransport` (which buffers whole responses, so the `/events` tests drive the ASGI app directly with `EventStream`).

- `scripts/startup/` – the startup script (docstring in its `__init__`; `docs/architecture.md` "Startup script"):
  registers an agent (token to a 0600 file, never printed) and runs it on HQ's runtime in-process (`runtime.py`)
  through fixed phases BOOT -> PROBES -> TRADE -> FLEET -> EXTRACTION -> GATE -> EARN -> DONE (TRADE: `trade_ships`
  cargo ships bought one at a time into one trade pool; from there the command ship picks contracts or trading in
  the pool by measured net per hour, `choice.py`; extraction takes its transport from the pool and BuildGate
  borrows its buyers from it); a controller (a front end like HQ, not an actor) observes, sets the automation rules
  (`rules.py`: AddRule / DeleteRule / OrderRules, a rule equal to a stored one keeps it) and sends operation commands
  (`StartOperation` with buy entries, `AddMembers` incl. `buy`, `RemoveMembers`, `StopOperation`; `StartActor` only for
  reads, fleet purchases and the ship-less gate); every threshold is a
  `StartupConfig` field (`config.py`, justified by live numbers, `--config` JSON overrides); decisions, milestones
  and credits go to a JSON report (also its resume record) and a markdown summary. Tests: `tests/test_startup_*.py`
  (FakeServer world in `tests/support/startup.py`, `POST /register` in the fake; kill-and-resume).
Tests share a harness in `tests/harness/` (`FakeServer`, a package of one mixin per area under `fake_server/`; waypoints
of several systems (a waypoint's system comes from its symbol), jump gates with construction (`add_gate`), jumps
(`jumps.py`: one ANTIMATTER and a cooldown each; `jumps` logs them); crash injection, `assert_crash_safe`), imported as `harness.*`. Helpers shared by test files live in `tests/support/<topic>.py` (imported as `support.<topic>`); test files never import each other. Every actor gets a crash-replay test, and `tests/test_step_lint.py` checks its steps.

### Request flow (spans several files)

Domain wrappers (`client/agent.py`, etc.) call `InternalClient` (`client/httpx_wrapping/internal_client.py`) with a pydantic `response_type`. `InternalClient`:
- Validates every response against the `Data` envelope (`models/data.py`: `{data, meta}`), then validates `data` into `response_type`. `raise_for_status()` is called first, so errors surface as `httpx.HTTPStatusError`.
- `get_paginated_list` uses `Meta.total` from page 1, then fetches pages 2..N via a `page` query param. It builds a dynamic `RootModel` list type per call and supports `max_count`.
- `post_data` wraps the body in `Data(data=...)`, while `post` sends the model as is. Bodies are serialized with `exclude_none=True`.

Rate limiting: `client/scheduler/` defines `ApiScheduler`, a process-wide priority queue with a per-second token bucket plus the server's 30-request burst pool. `InternalClient` routes requests through it when constructed with one (`Client.get_client(..., scheduler=...)`). The API limit is per IP, so share one scheduler per process. Every response's `X-RateLimit-*` headers (and a 429's `error.data`) sync the per-second estimate; the burst pool is not reported, so a new scheduler starts with an empty pool (`initial_pool`) and one request in flight until the first response (measured semantics: `docs/architecture.md`). Request priority comes from the `request_priority` ContextVar, set per actor by the runner (with `request_source`, the top-level actor's kind). `scheduler.add_observer(fn)` reports each sent attempt as a `RequestRecord` (endpoint template, status, latency, queue wait); `live_services` wires `runtime/api_usage/` in, and client/ never imports it.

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
  result)` after the call; `note_ship` for reconcile GETs). A cached ship's `fetched_at` is its stalest part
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
- Cache tables have no migrations: after changing `runtime/cache_tables/`, delete `state.cache.db` (it is rebuilt from the API). A cached `FetchMarket` answer is the latest read as returned (price-less unless a ship was there); last known prices are in `CacheReader.market()`/`prices()` with their own `prices_at`. List fetches are served only from complete list snapshots, never from item rows; call `invalidate_list` after changing a list's membership (buying a ship).
- `FakeClock.sleep` jumps the shared time forward for every sleeper, so parallel actors in tests interleave step by
  step rather than in real time order; an outcome that depends on timing between parallel actors is not stable under
  crash replay (see `MiningWorld` in `tests/test_mining_lines.py`).
- Transfers need both ships at the same waypoint and both docked or both in orbit (4271); extract and survey share the
  reactor cooldown, and so does a jump.
- Leaving the system: `navigate` never does (4202); a jump (`fleet.jump`) needs orbit at a built gate and a built,
  connected destination gate, buys one ANTIMATTER at the origin gate (ledger kind JUMP, about 5,000) and starts a
  cooldown. Only actors given `allow_jump` / `cross_system` / `jump` ever jump.
