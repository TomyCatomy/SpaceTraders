# Actor runtime architecture

API calls are the scarce resource: SpaceTraders allows **2 requests/second plus a 30-request burst, per IP address**
(`X-RateLimit-Type: IP Address`). Everything below is built around spending those calls well, surviving restarts,
and staying observable.

## Overview

```
 actors (state machines)          runtime                        client
 ┌──────────────┐  step()   ┌──────────────┐  await api.x()  ┌───────────────┐   send   ┌──────────┐
 │ NavigateTo   │◄──────────│ ActorRunner  │────────────────►│ InternalClient│─────────►│ httpx    │
 │ (Tour, ...)  │  outcome  │  per actor   │                 └───────┬───────┘          └──────────┘
 └──────────────┘──────────►│  save/step   │                         │ submit (priority from ContextVar)
                            └──────┬───────┘                 ┌───────▼───────┐
                                   │ save                    │ ApiScheduler  │ one per process
                            ┌──────▼───────┐                 │ priority heap │ token bucket, 429 pause
                            │ StateStore   │ SQLAlchemy      └───────────────┘
                            └──────────────┘
                            Supervisor: starts / resumes / restarts runners, snapshot()
```

### ApiScheduler (`client/scheduler.py`)
- Callers `submit()` a request and await the response. One dispatcher task waits for a token and then pops the
  **highest-priority request waiting at that moment**. Choosing late means urgent work overtakes queued background
  work and cancelled callers cost nothing.
- Priority comes from the `request_priority` ContextVar, which the runner sets once per actor task, so domain
  wrappers need no priority parameter. `request_listener` lets the runner show what an actor is waiting on.
- Two buckets: a per-second bucket (2/s, capacity 2) used first, and the server's extra burst pool (30 requests,
  refilling at 30/60 s) used only when the first is empty: 2.5/s sustained.
- **Rate-limit headers, as measured live** (2026-12, ~80 probe requests of `GET /my/agent`):
  - `X-RateLimit-Remaining` is what is left of the **per-second allowance** in a **fixed one-second window** that
    starts with the first request after the previous window ended: an idle client always sees `1` (2 minus this
    request), then `0`. `X-RateLimit-Reset` is that window's end; every response in the window carries the same
    value (first request + 1 s).
  - The **burst pool is not reported**: 8 back-to-back requests on one connection showed `1, 0, 0, 0, 0, 0, 0, 0`
    with one reset, all 200. So `0` does not mean "next one fails", and the pool's state is invisible until a 429.
  - `Retry-After` on 2xx is always `1` (meaningless). A 429's body has the precise values:
    `error.data = {type, retryAfter (fractional s, e.g. 0.433), limitBurst, limitPerSecond, remaining, reset}`.
  - **Clocks:** `reset` is about 0.93 s after a response arrives here (reset − 1 s falls between send and receive),
    so the limiter's clock matched ours within ~0.1 s. The `Date` header lagged ours by up to ~0.9 s and comes from
    a different clock; it is not used. (That lag is probably what "our clock runs ahead" in `wait_margin` measured.)
  - **The limiter state is per backend connection, not strictly per IP.** Concurrent requests on 4 (8) connections
    showed 4 (5+) distinct reset values that each recurred, i.e. separate windows; fresh connections in a row each
    started a new window (`remaining: 1`) although the previous one had not ended. That is why bursts over several
    connections (e.g. the old "110 requests, no 429" check) looked like a faster pool refill, while one busy
    connection does hit 429s (a contract run got two after ~41 requests in 6 s).
- **Header sync** (`_observe`, on every response with the headers, 2xx and 429): the per-second bucket is capped at
  `remaining` minus the requests we dispatched after this one and before `reset` (the server had not counted them),
  and gets no refill until `reset`, when it is full again (the server's fresh window). This only ever lowers the
  estimate, so stale or out-of-order responses are harmless, and a reset already past is ignored. Server times are
  converted with a clock offset estimated from fresh-window responses (`reset − 1 s` vs. the send/receive midpoint
  of the fastest recent round trip), plus `sync_margin` (0.1 s). Responses without the headers change nothing:
  the local model stays as before.
- **A new process is conservative:** it cannot see what another process (or the previous run) spent, so the pool
  starts empty (`initial_pool=0`, refilling at 0.5/s) and only one request is in flight until the first response
  arrives. Pass `initial_pool=30` when nothing else used the API in the last minute. Measured: two processes
  started together, 20 requests each, ran at ~2.2/s each with no 429.
- On 429 the whole dispatcher pauses (every request would be refused) until the body's `retryAfter` after the
  response arrived (relative, so free of clock offset), else until `reset`, else for the `Retry-After` header;
  both buckets are drained and the request is requeued at the front.
- `InternalClient` routes through it when given one; without a scheduler requests go straight out.

### State (`runtime/state.py`)
- Every actor's state is a pydantic `BaseState` subclass with a unique `kind` and a `phase` StrEnum.
- **Nothing that must survive a restart lives in a local variable.** Loop positions, targets, and results are
  fields on the state.
- States form a tree: a node that called a sub-actor holds it in `sub` (polymorphic, loaded by `kind`), and the
  tree is saved as one document.

### Actors and the runner (`runtime/actor.py`)
- An actor is `State` + `steps: {phase: step_fn}`. Defining the class fails unless `steps` covers every phase.
- A step does one thing (normally one API call) and returns the next phase, `Call(child, then=phase)`, or `None`
  for done. The runner owns the loop, so step locals die by construction.
- **Each step runs on a deep copy** of the state and is committed only if it returns, then saved. A step that
  raises leaves no partial changes.
- `busy_until` on a state makes the runner sleep before the next step (transit, cooldowns), with no polling. It
  sleeps `StepContext.wait_margin` (default 1 s) longer, because those times come from the server's clock and ours
  was measured 0.5 to 1 s ahead of it.
- **Reconcile:** after loading from storage, and after any failed step, the runner calls the actor's
  `reconcile(state, ctx)` before continuing. A crash or a timeout can happen after the server applied a request but
  before we saved, so the actor re-reads the truth (usually one `GET` of the ship) and fixes its phase.
- **Permanent errors fail at once.** `client/errors.py` lists the API error codes that no retry can fix (not enough
  fuel or credits, invalid destination, missing equipment, bad token, ...). Errors that come from a stale view of
  the ship (in transit, not docked, not in orbit, on cooldown) are not on the list. An actor can override
  `is_permanent(error)`.
- Other failures retry with exponential backoff (2s, 4s, ... up to 60s) and mark the node `FAILED` after
  `max_failures`.
  A failed sub-actor is handed back to its parent; `finished_sub()` raises `ChildFailed`, which fails the parent
  immediately unless it passes `allow_failed=True` and handles the failure. To decide, the parent reads the failed
  node's `error_code` (the API error code, or `None`) and `failed_permanently` (failed at once on a permanent error,
  rather than after `max_failures` retries); `last_error` also shows the code. All three reset when a step succeeds.

### Composition: `Call`
A step returns `Call(NavigateState(...), then=Phase.ARRIVED)`. The runner attaches the child to `sub`, drives it to
completion, then resumes the parent at `then`, where `finished_sub(state, NavigateState)` gives the typed result.
The child is detached after that step commits. Children can call children.

### Composition: `Spawn`
A step returns `Spawn([NavigateState(ship=a, ...), NavigateState(ship=b, ...)], then=Phase.COLLECT)` to run work in
parallel. Each child becomes a separate top-level actor with its own row (`parent_id` set), task, priority and
retries. The parent is saved together with its children in one transaction, so a crash can never leave children
the parent does not know about; a resumed parent never spawns duplicates. The waiting node keeps the child ids in
`children` (shown as `waiting_for: "2 spawned actor(s)"`). Once all have finished, the runner puts their final
states in `spawned` and runs the `then` phase, where `finished_children(state, NavigateState)` returns them in spawn
order. It raises `ChildFailed` if any failed, unless `allow_failed=True`. After that step commits, `children` and
`spawned` are cleared.

- Spawn works from any node, including inside a `Call`ed sub-actor. It needs a Supervisor
  (`StepContext.supervisor`, set automatically); without one the node fails at once.
- Children resume on their own after a restart (`resume_all()` loads every unfinished row). A waiting parent also
  starts any unfinished child that has no task.
- `supervisor.remove(parent)` removes its children recursively. Finished children stay in the store as history.
- **Use `Call` for reuse and `Spawn` for parallelism.**

**Waiting for any child: `Spawn(children, then=P, wait="any")`.** The node (`wait_any` set) continues at `P` as soon
as any of its children has finished, or its `busy_until` has passed (a timer; set it in the spawning step or later),
whichever is first (`waiting_for: "any of 2 spawned actor(s)"`). In that step `newly_finished_children(state,
ProbeState, allow_failed=...)` returns the children that finished since the last step (spawn order; empty after a
timer wake), and `running_children(state)` the ids still running. The step may return:
- another `Spawn` (either mode): its children join the running ones in `children` (e.g. a replacement for a failed
  child; leased like any spawn, so a new child for the ship of a finished child gets it, the finished child's lease
  being released when its task ends, while one for the ship of a running sibling fails the step);
- a phase: wait again (for a child or `busy_until`), then run it; a `Call`: the sub-actor runs first, and the step it
  resumes at also gets whatever children finished meanwhile;
- `None` only once no child runs: finishing with running children is a `SpawnError` (the node fails).

Persistence: `children` holds every child not yet consumed (running, or finished but not seen by a committed step)
and `wait_any` the mode. Finished children leave `children` only when the step that saw them commits, so a crash
before that hands them to the resumed parent again, and a resumed parent re-waits on the rest
(`Supervisor.wait_any` starts stored, unfinished children without a task, like `wait_all`). A reconcile clears
`busy_until`, so a parent using a timer sets it again in `reconcile`. A parent that ends FAILED leaves running children
running; `cancel(parent)` still reaches them. Crash-replay tested (`tests/test_spawn.py`, and ScoutMarkets restarts).

### Multi-hop travel: `TravelTo` (`actors/travel.py`, `actors/routing.py`)
`TravelState(ship, dest, dock=True, keep_escape_fuel=True, allow_drift=True, use_cargo_fuel=True)` gets a ship to any waypoint of its
system, refuelling on the way. It claims its ship for the whole trip; each hop is a `Call(NavigateState(...))` that
uses the same lease.
- **Gather** through fetch sub-actors (below), one `Call` each: the ship (fresh); the system's waypoints (all pages:
  several idempotent GETs in one step, accepted because a crash part-way just repeats them). Waypoint traits name the
  marketplaces, so no separate `traits=MARKETPLACE` call is needed. Markets are read only as far as the plan needs
  them, one `Call` each, nearest the destination first (a market sells fuel if FUEL is in its `exports` or
  `exchange`): none if the fastest route ignoring fuel fits the fuel on board and the reserve is kept without them;
  otherwise the next market until that is settled, or all of them for a full plan. Waypoints and markets accept
  cached answers up to `STATIC_MAX_AGE` (1 day) old, so with the SQL cache a second trip in the same system reads
  only the ship.
- **Escape reserve** (`keep_escape_fuel`, default on): the ship must arrive with the CRUISE fuel from the destination
  to its nearest fuel station (`routing.escape_fuel`; 0 where fuel is sold, or with no fuel station at all; probes
  are unaffected), so it can always leave again. This is a constraint on Dijkstra's accepting states, so the plan
  refuels earlier or tops up to keep it, or drifts the last hop (1 fuel) if nothing else does. The fast route is
  accepted without reading markets only when its arrival fuel reaches a known fuel station: a trip to a waypoint
  that sells fuel reads that market (1 request, a cache hit with the SQL cache); a trip to one that does not reads
  markets nearest it first until one in reach sells fuel, or all of them when none can. A destination farther from
  fuel than the tank holds fails with `NoRouteError` (pass `keep_escape_fuel=False` for a deliberate one-way trip).
  Why: the live command ship once planned A1 -> E45 (refuel) -> B28 correctly, but B28 sells no fuel and is 270+
  units from every fuel market, so it arrived with 70/400 and could not leave in CRUISE.
- **Plan** (`plan_route`, pure): Dijkstra over (waypoint, fuel left), each hop in CRUISE or DRIFT. A hop is allowed
  if its fuel fits what the ship departs with: its fuel, or a full tank where fuel is sold. Cost is lexicographic
  (DRIFT seconds, seconds, refuels, hops): a CRUISE-only route wins whenever one exists, and otherwise the route
  drifts as little as possible, so a stranded ship cruises as far as its fuel goes, drifts to fuel, refuels and
  cruises on. DRIFT can be turned off (`allow_drift=False`). Probes (fuel capacity 0) have no fuel constraint and
  only cruise. No route raises `NoRouteError`, which `TravelTo.is_permanent` treats as permanent. The formulas are in
  `actors/routing.py` (CRUISE and DRIFT matched live flights to the second); the FakeServer uses the same functions.
- **Cargo fuel** (`use_cargo_fuel`, default on; ships with a tank of at least 100): FUEL carried in the hold refuels
  the tank where no fuel is sold, so a trip needs fewer (or no) detours to fuel stations. 1 FUEL unit (market and
  cargo) = 100 ship fuel (the refuel endpoint's description). The planner's state adds the FUEL in the hold and
  whether it was bought yet: at the first fuel station the route stops at (the start counts) it fills the free room
  in the hold with FUEL, and wherever fuel is not sold it may move whole units into the tank (`refuel` with
  `units=100*n, fromCargo=true`; whole units only, so no fraction is lost; the API's handling of a fraction is
  unchecked). The purchase is free in the search, so a cargo-fuel route is never slower than a station-hopping one,
  and is then cut to what the route uses: the units moved on the way plus a top-up of the tank on arrival (the tank
  ends less than 100 short of full and the hold without the fuel bought), less FUEL already in the hold, within the
  free room. A route that moves no cargo fuel on the way buys none (a trip that fits the tank is unchanged). When the
  hold is too small, it buys what fits and the plan still refuels at stations for the rest; with no room, it plans as
  before. The cost ranks by time as before, then refuels, then fewer refuels from cargo, so on a tie no FUEL is
  bought; the fuel's price is not weighed against time. Free room is whatever the hold has at the start, whatever
  goods it carries. FUEL already in the hold (e.g. left by an interrupted trip) is used first. Executing: the hop to
  the station docks, refuels from the market if planned, reads the market once for FUEL's `tradeVolume`, and buys in
  steps of at most that until the hold holds `buy_fuel_to` FUEL units; a hop that moves cargo fuel docks and refuels
  from cargo until the hold is down to `cargo_fuel_to`. Both targets are absolute, so after a crash NavigateTo's
  reconcile reads the cargo and the tank and goes on from the truth, never buying or moving twice (crash replay
  covers the trip, with one and several purchases). **Unchecked:** whether `fromCargo` needs the ship docked, or a
  marketplace, is not documented (the spec only says a market refuel needs docking at a market selling fuel). The
  plan docks first (any waypoint can be docked at) and assumes no market is needed; the FakeServer does the same. If
  the live API refuses, the hop fails after its retries, the trip replans into the same plan and fails after
  `MAX_HOP_FAILURES`; then `use_cargo_fuel=False` is the way round until the planner knows the rule. Check it live
  (one docked `refuel(fromCargo)` away from a market) before relying on it.
- **Flight mode:** each hop carries its mode and NavigateTo sets the ship's mode (`PATCH nav`, its own step) before
  navigating when the ship is not known to be in it already. The ship's mode persists, so after a DRIFT hop it stays
  in DRIFT until the next NavigateTo hop sets CRUISE; the mode a ship is in is read with every ship fetch and taken
  from orbit, navigate and PATCH responses. An unknown mode counts as different (one extra request), so a hop never
  flies in a mode an earlier trip left behind. Crash safety: setting the mode is idempotent; reconcile reads
  `nav.flightMode`, so a crash between setting it and navigating skips straight to navigating.
- **Execute:** `hops` (each with a `refuel` flag, FUEL to buy and FUEL to move from the hold) and `cursor` live on
  the state; one `Call` per hop, the cursor advances when it returns. Only stops that refuel or buy FUEL dock; the last hop docks if `dock`. What a hop learnt about the ship
  is passed into the next `NavigateState`, so hops do not re-read the ship. A ship in transit at the start is
  planned from its destination while it flies; the first hop waits for the arrival.
- **Reconcile** (once a route exists and no hop is in progress): one `GET` of the ship, then replan from where it
  really is with the fuel it really has. On-route this reproduces the rest of the plan (it was optimal), so it
  resynchronises the cursor; off-route it recovers. `replans` counts replans other than this on-route one.
- **Failed hops** (`NEXT` uses `allow_failed=True`): a hop that failed for lack of fuel (4203, so the plan's fuel
  was stale) or only after exhausting its retries goes to `REPLAN`: a fresh `FetchShip`, then plan again (reading
  the markets first if fuel stops are now needed). At most `MAX_HOP_FAILURES` (2) per trip, counted in
  `hop_failures`; any other failure (no credits to refuel, an invalid destination, ...) fails the trip.

### Fetch actors and the cache hook (`actors/fetch.py`, `runtime/fetch_cache.py`)
Reading game data is a sub-actor, so an actor that needs a ship, waypoints or a market does not call the API itself:

```python
return Call(FetchShipState(ship=s.ship), then=Phase.SAW_SHIP)          # in one step
ship = finished_sub(s, FetchShipState).result                           # in the next: a models.fleet.ship.Ship
```

| state (`kind`) | request fields | `result` |
|---|---|---|
| `FetchShipState` (`fetch_ship`) | `ship` | `Ship` |
| `FetchShipsState` (`fetch_ships`) | (`max_count`) | `list[Ship]` (all pages) |
| `FetchWaypointsState` (`fetch_waypoints`) | `system`, `traits` (optional filter), (`max_count`) | `list[Waypoint]` (all pages) |
| `FetchMarketState` (`fetch_market`) | `system`, `waypoint` | `Market` |
| `FetchShipyardState` (`fetch_shipyard`) | `system`, `waypoint` | `Shipyard` (`ships`: prices and specs, only with a ship there) |
| `FetchAgentState` (`fetch_agent`) | | `Agent` |

All derive from `FetchState`: `max_age: timedelta | None = None`, `result`, `fetched_at` (clock time of the API
read, also for cached answers), `from_cache`. `max_age=None` asks for the server's current answer; a timedelta
accepts a cached answer at most that old. Use None for what changes under us (position, fuel, cargo, credits) and a
long age for what rarely changes (coordinates, traits). Fetch actors only read: they claim nothing, have no
reconcile, and after a crash simply fetch again. The result sits in the caller's persisted `sub` only until the
`then` step consumes it. List fetches derive from `FetchListState`, which adds `max_count` (stop early), `total`
(the query's `meta.total`) and `complete` (`result` holds every item); the client's `*_with_total` list methods
(`get_paginated_list_with_total`) return the total alongside the items.

**Cache hook.** `StepContext.cache` (a `FetchCache`: `lookup(request) -> (result, fetched_at) | None` and
`store(request)`) defaults to `None`, in which case every fetch makes exactly one API call; the persistent
implementation is `SqlFetchCache` (see Persistent cache below). Each fetch step calls `_from_cache()`
before its API call (only when `max_age` is set; a hit is used if `now - fetched_at <= max_age`) and `_fetched()`
after it (sets `fetched_at`, calls `cache.store(request)`). A cache implements `FetchCache`, keyed by `request.kind`
and the request fields, and is passed as `StepContext(api, clock, cache=...)`; no fetch actor and no caller changes.
Both calls are synchronous, like state saves; if one raises, the step is retried. A new kind of read is a new
`FetchState` subclass with a one-call step written the same way. `reconcile` cannot `Call`, so it still reads
directly.

### Database layout (`runtime/db.py`)
One SQLAlchemy engine, two schemas:
- **`runtime`** (`RuntimeBase`): `actors`, `leases`; future control tables. The source of truth.
- **`cache`** (`CacheBase`): copies of game data, rebuildable from the API at any time.

On SQLite a schema is an attached database file: `StateStore.sqlite("state.db")` keeps the runtime schema in
`state.db` (the name `runtime` is translated to the main database with `schema_translate_map`) and `ATTACH`es
`state.cache.db` as `cache` on every new connection (`db.cache_path()`); `in_memory()` attaches a `:memory:`
database to its single connection. On Postgres both are real schemas (`db.create_all()` creates them) and nothing
is translated. WAL makes each file's commits atomic, not a transaction across both files; nothing needs that, since
runtime writes stay in the main file and the cache can be rebuilt.

To add a cache table, subclass `CacheBase` (the base sets the schema), import the module before the `StateStore` is
created (or call `db.create_all(store.engine)` afterwards; it is idempotent), and open sessions on `store.engine`,
which carries the schema mapping. The cache's own tables are in `runtime/cache_tables.py` (next section).

### Persistent cache (`runtime/cache.py`, `runtime/cache_tables.py`)
`SqlFetchCache(store.engine)` is the `FetchCache` the fetch actors use; `CacheReader(engine)` (also
`cache.reader`) queries what it holds:

```python
store = StateStore.sqlite("state.db")                    # cache in state.cache.db next to it
cache = SqlFetchCache(store.engine)                      # agent_symbol=... pins FetchAgent if several agents share it
ctx = StepContext(api, clock, cache=cache)
cache.reader.cheapest("IRON_ORE", system="X1-AB12", since=clock.now() - timedelta(hours=1))
```

Tables (schema `cache`; each row keeps the API payload as JSON in `data`, which is what `lookup` returns, plus
indexed columns for queries; timestamps are the clock time of the API read, stored as UTC):

| table | key | columns |
|---|---|---|
| `ships` | `symbol` | `system`, `waypoint`, `status` (from `nav`), `data`, `read_at` (last full read), `nav_at` / `fuel_at` / `cargo_at` / `cooldown_at` (per part, see Write-back), `fetched_at` (the oldest part) |
| `list_snapshots` | `key` (the query, e.g. `waypoints:X1-AB12?traits=MARKETPLACE`, `ships`) | `base` (the unfiltered query), `total` (`meta.total`), `members` (JSON list of item symbols, API order), `fetched_at` |
| `waypoints` | `symbol` | `system`, `type`, `x`, `y`, `data`, `fetched_at` |
| `waypoint_traits` | `waypoint`, `trait` | `system` |
| `markets` | `symbol` (waypoint) | `system`, `data` + `fetched_at` (latest read), `trade_goods` + `prices_at` (latest read with prices) |
| `market_goods` | `market`, `good` | `system`, `listing` (EXPORT/IMPORT/EXCHANGE), `listed_at`, `purchase_price`, `sell_price`, `trade_volume`, `supply`, `activity`, `purchase_at` / `sell_at` (per side, see Write-back), `prices_at` (the older side) |
| `agents` | `symbol` | `headquarters`, `credits`, `data`, `fetched_at` |
| `contracts` | `id` | `type`, `accepted`, `fulfilled`, `data`, `fetched_at` |
| `surveys` | `signature` | `waypoint`, `system`, `size`, `expiration`, `deposits` (JSON list of symbols, repeats kept), `data` (the raw survey JSON), `created_at` |
| `survey_deposits` | `signature`, `good` | `waypoint`, `system`, `count` (deposits of the good), `total` (all deposits), `expiration` |
| `shipyards` | `symbol` (waypoint) | `system`, `data` + `fetched_at` (latest read), `ships` + `prices_at` (latest read with `ships`) |
| `shipyard_ships` | `shipyard`, `ship_type` | `system`, `listed_at`, `purchase_price`, `supply`, `activity`, `prices_at` |

`CacheReader`: `ship(symbol)`, `ships(system=, waypoint=)`, `agent(symbol=None)`, `contract(id)`, `contracts()`
(each a `Cached(value, fetched_at)`), `fleet()` (all ships, from the complete ships snapshot); `waypoints(system, traits=None)` (from a
complete snapshot, else None), `waypoints_with_trait(system, trait)` (every cached waypoint, complete or not);
`list_snapshot(key)`;
`market(waypoint)` (a `MarketView`: the latest read with the last known trade goods merged in, `fetched_at`,
`prices_at`), `markets(system)`, `markets_trading(good, system=, listing=)` (static: needs no prices), and the price
queries `prices` / `cheapest` (lowest `purchase_price` first: where to buy) / `best_sale` (highest `sell_price`
first: where to sell), each `(good, system=None, since=None)` returning `GoodPrice` rows with their `prices_at`
(and per side `purchase_at` / `sell_at`), and
`system_prices(system, since=None)` (every good's, for trade planning). Surveys (filled by `SurveyWaypoint`, below,
not by a fetch actor): `surveys(waypoint=None, system=None, good=None, valid_at=None)`, `survey(signature)`,
`best_survey(waypoint, good, now=None)`, `waypoint_yield(system, good, now=None)`, `survey_count(waypoint=None,
system=None, goods=None, valid_at=None)`; writes: `SqlFetchCache.store_surveys(surveys, at)`, `drop_survey(signature)`,
`prune_surveys(now)`. See Surveys.
Shipyards, like markets: `shipyard(waypoint)`
(a `ShipyardView` with the last known `ships` merged in, `fetched_at`, `prices_at`), `shipyards(system)`,
`shipyards_selling(ship_type, system=)` (static), `ship_prices(ship_type, system=, since=)` (`ShipPrice` rows,
cheapest first) and `ship_specs(system=)` (type -> `ShipyardShip`, what a bought ship comes with, from the newest
priced read). A price-less shipyard read never erases known prices or specs.

Behaviour:
- **Upserts, idempotent.** `store` replaces the rows of what it read; storing the same read twice (a step retried
  after a crash) leaves the same rows. A complete unfiltered waypoint list also drops the system's waypoints that are
  no longer in it.
- **List completeness.** A list fetch (`FetchShips`, `FetchWaypoints`) is answered only from a list snapshot: a
  complete read (all pages, not cut short by `max_count`) of that exact query (kind and filters; keys from
  `list_key()`, `waypoints_list_key(system, traits)`, `SHIPS_LIST_KEY`), served if its `fetched_at` is within
  `max_age`. Item rows alone never answer a list, since single-item fetches (`FetchShip`, `FetchMarket`) and
  partial reads write them too and the cache cannot know whether other items exist; a partial read stores its items
  but records no snapshot. A complete snapshot answers any `max_count` (more than exist: all of them, `complete`
  True; fewer: the first ones, `complete` False). An unfiltered waypoint snapshot also answers a `traits` query, by
  filtering the cached waypoints, unless one of them has no `traits` (then it is a miss); a filtered snapshot never
  answers the unfiltered query. If several snapshots answer, the newest wins; a snapshot with a member whose row is
  gone is a miss. A list answer's items are the newest cached copies (at least as new as the snapshot's
  `fetched_at`). `SqlFetchCache.invalidate_list(key)` drops a snapshot and its filtered variants: call it after an
  action that changes membership (e.g. `invalidate_list(SHIPS_LIST_KEY)` after buying a ship).
- **Price-less market reads.** The API includes `tradeGoods` only while one of our ships is at the market. Every read
  updates the listings (`market_goods.listing`, goods no longer listed are dropped) but only a read with trade goods
  updates prices, so a price-less read never erases known prices. A market read older than the stored one (a retry)
  changes nothing. `lookup` returns the latest read exactly as returned, possibly without prices: a cached answer
  never mixes reads of different ages under one `fetched_at`. Callers that want the last known prices use the
  reader, which says when they were seen.
- **Freshness is the caller's choice.** Everything is cached, including ships, whose position, fuel and cargo
  change; `max_age` on the request decides whether a copy is good enough (ships are usually read with `None`, which
  still refreshes the cache). The cache itself never expires anything.
- **Write-back** (`runtime/writeback.py`, `SqlFetchCache.note_*`). Steps that make an action request hand the cache
  what the response shows, right after the request: `note_response(ctx, ship, result)` takes the response's `nav`,
  `fuel`, `cargo`, `cooldown` (for `ship`), `agent`, market `transaction` and `contract`, whichever it has;
  `note_ship(ctx, ship)` a whole ship (reconcile GETs, a bought ship), `note_contract(ctx, contract)` (negotiate),
  `note_market(ctx, system, market)` (NavigateTo's direct FUEL market read). Each helper uses a cache method only if
  `ctx.cache` has it, so actors run unchanged without a cache. Wired into NavigateTo (orbit, flight mode, navigate,
  dock, refuel incl. from cargo, FUEL purchase), TravelTo and SurveyWaypoint (reconcile reads; orbit and the survey's
  cooldown), FulfillContract (dock, negotiate, accept, purchase, deliver, fulfill), TradeRoute (purchase, sale) and
  BuyShips (the bought ship, credits). The rules:
  - *Ships:* `note_ship_parts(symbol, at, nav=, fuel=, cargo=, cooldown=)` replaces each given part if `at` is not
    older than that part's timestamp. A ship never read in full is skipped (returns False): a response is not a whole
    ship, and a partial row could not answer `FetchShip`. The ship's `fetched_at` (what `lookup` returns and
    `max_age` is checked against) is the OLDEST of the four part timestamps, so a nav update alone does not make an
    hour-old cargo look fresh; once every part was written back (a trip does nav and fuel; a purchase the cargo) the
    ship is as fresh as its stalest part. The remaining fields (crew, frame/reactor/engine condition, modules,
    mounts) are as of `read_at`, the last full read: no action response carries them and only wear changes them.
    A full read merges the same way (a stale replayed read does not undo newer parts).
  - *Agent:* every response with an `agent` (purchase, sale, refuel, accept, fulfill, ship purchase) replaces the
    cached agent unless the cached one is newer.
  - *Prices:* `note_transaction` records one of our purchases (refuels included) or sales as that good's purchase or
    sell price at that market, only that side (`purchase_at` / `sell_at`), only if not older than what is known, and
    only for a good the cache has seen listed there; free transactions (refuel from cargo) and shipyard transactions
    are skipped. `prices_at` is the older side's time, so `since=` filters never treat a half-updated pair as fresh,
    but the newer side's price is what the queries return. A full priced read older than a transaction keeps the
    transaction's side. The recorded price is the one the transaction was made at; the market may have moved on by
    the trade's own impact. `market(waypoint)` and the `markets` row stay the last full read.
  - *Contracts:* accept, deliver, fulfill and negotiate return the whole contract, which replaces the cached one
    unless that is newer; contract reads are stored too, and `FetchContractState` with a `max_age` is answered from
    the `contracts` table (the list fetch never is: contracts appear without us).
  - *Crash safety:* every write is an idempotent upsert that ignores older data, so a replayed step writes the same
    knowledge again harmlessly. It runs after the response, in its own transaction, so a crash in between loses it
    and the cache is just older (the next read or action refreshes it). Actors never decide from their own
    write-backs: what they need is in their state; the cache only serves later reads and other actors' planning.
  - Timestamps are the context clock's time when the response arrived (like fetches), not the API's `timestamp`s.
- **Transactions.** Cache writes run inside fetch steps (and, for write-back, action steps) but in their own
  transaction, in another file, outside the actor state's; accepted, since the cache is a rebuildable copy.
- `StateStore.lease_holders_with_ships()` joins `runtime.leases` to `cache.ships` (below).
- No migrations: after a column change delete `state.cache.db`.

### Persisted leases
The `leases` table holds only `(resource, actor_id)`, e.g. `("ship:SHIP-1", "<id>")`: one row per resource that an
unfinished top-level actor's tree claims. Lineage comes from `actors.parent_id`, ship data from the cache.
`save_many()` rewrites an actor's rows in the same transaction as its state, so rows and states always agree after a
crash (the crash-replay harness checks this after every injected crash, and that no rows are left at the end). The
in-memory `LeaseTable` remains the checker. `store.leases()` reads the table (same shape as `LeaseTable.snapshot()`);
`store.lease_holders_with_ships()` is the example join to the cache:

```sql
SELECT l.resource, l.actor_id, a.kind, s.*
FROM leases l JOIN actors a ON a.actor_id = l.actor_id
LEFT JOIN cache.ships s ON l.resource = 'ship:' || s.symbol
WHERE l.resource LIKE 'ship:%'
```

### Control: pause, resume, cancel (`runtime/supervisor.py`, `runtime/actor.py`)
Control changes an actor's **committed state between two of its steps** and saves it, so every effect survives a
restart. `Supervisor.update(actor_id, change)` queues `change` on the runner (`ActorRunner.submit`); the runner applies
it after the step in flight (never during one) and saves. A runner waiting between steps (`busy_until`, spawned
children, a pause, `awaiting_nudge`) is interrupted, so the change applies at once. A stored actor without a task is
changed in the store directly. Built on it, each acting on the actor and, recursively, the actors it spawned:
- **`pause()`**: sets `paused` on the top-level state. The runner runs no further step (`waiting_for: "paused"`); the
  actor stays RUNNING and keeps its leases (its ship stays reserved), and stays paused after a restart (`resume_all`
  starts it paused). Called sub-actors are part of the paused tree. Returns once all have stopped.
- **`resume()`**: clears `paused`; the runner reconciles before its next step (the ship may have moved meanwhile).
- **`cancel()`**: marks every unfinished node of the tree `CANCELLED` (a new `Status`), parent first so it never runs
  on after its children end; the saved state drops its lease rows, the task ends and the in-memory leases go. Rows are
  kept as history (`remove()` still kills and deletes, for tests and cleanup). Nothing is undone in the game: a ship in
  transit keeps flying and arrives at the destination; it is just no longer commanded. A parent that was waiting on a
  cancelled child gets `ChildFailed` from `finished_children` (it treats CANCELLED like FAILED; `allow_failed=True` to
  handle it), and `finished_sub` likewise.

The step in flight always finishes first, so a command takes up to one step (one API call, possibly queued behind the
rate limit). Related runtime additions: `awaiting_nudge` on a state (set by a step: run no further step until
`Supervisor.nudge(actor_id)` or `busy_until`, whichever is first; a nudge that arrives while the step setting the
wait is in flight ends it too; a resumed actor reconciles without waiting, as a lost nudge would; a failed step's
backoff is a plain timer that neither cuts short),
`Supervisor.is_parked()`, `add_finish_listener(fn)` / `remove_finish_listener(fn)` (called with the final state of
every top-level actor that finishes), and `get(actor_id)` (live state, else stored).

### Events (`runtime/events.py`)
`supervisor.events` is an `EventBus` that publishes a `RuntimeEvent` (pydantic, JSON-ready) for what happens to
top-level actors: `actor.started` (added, spawned, or resumed from the store / restarted: `resumed`),
`actor.step` (after every committed step, reconcile or failed attempt), `actor.paused`, `actor.resumed`,
`actor.cancelled`, `actor.updated` (other control changes, e.g. a policy), `actor.finished` (DONE / FAILED /
CANCELLED, with `last_error` and `error_code`). The dispatcher adds `dispatcher.job_started`,
`dispatcher.ship_backoff` and `dispatcher.ship_held` (published from its steps: informational). An actor event
carries `actor_id, kind, parent_id, phase, status, paused, waiting_for, busy_until, failures, last_error, error_code`,
`summary` (the active path, e.g. `trade:BUY > travel:HOP > navigate:ORBIT`), `claims` (the tree's leases; empty once
finished, so lease changes need no event of their own), `detail`, and the whole `state` only if a subscriber asked for
it (`include_state`; the dump is skipped otherwise). Every event gets a monotonic `seq`.

The runner reports to the Supervisor (`Supervisor.committed(state, previous)`) right after it saved a step or a
control change; `_start` and `_forget` publish started and finished. `subscribe(EventFilter(kinds, actor_ids,
types), max_queued, include_state)` returns a `Subscription` (`await get()`, `async for`, `close()`, or `with`).
Publishing never blocks or raises into an actor: each subscription has a bounded queue, and when it is full further
events for it are dropped and counted; once it has read what was queued it gets one `lagged` event
(`detail.dropped`) and should resync from a snapshot. The bus keeps the last 1000 events: `since(seq)` returns the
events after `seq`, or None if they are gone (or `seq` is from another `epoch`, i.e. process). Events are
published after the save, so after a crash the store is the truth; `waiting_for` changes alone are not events.

### Control seam (`runtime/control.py`)
`DispatcherControl` is the dispatcher's public control API. Front ends such as the HTTP headquarters app hold a
reference to the `Dispatcher` instance and call it; the dispatcher never knows about them. Commands are pydantic models
with a `type` discriminator, parsed with `parse_command(json)`: `StartActor(state={...kind...})` (`start`),
`PauseActor(actor_id)` (`pause`), `ResumeActor(actor_id)` (`resume`), `CancelActor(actor_id)` (`cancel`),
`SetPolicy(policy={...})` (`set_policy`). `execute(command)` returns `CommandResult(ok, actor_id, error, actor_ids,
state)`: `actor_ids` lists every actor changed (the spawned tree for pause/resume/cancel), `state` is the actor's JSON
after the command. Expected failures are `ok=False` with `error`, never raised: unknown kind or actor, invalid state,
duplicate `actor_id`, LeaseConflict, already finished, unknown job kind in a policy. `error_kind` classifies them
(`ErrorKind`: `not_found`, `conflict`, `invalid`, `unavailable` = dispatcher not started, `unsupported`); start checks
raise `control.Conflict` for a clash with what exists (vs. ValueError for an invalid request). Reads: `actors()` (live states of
running and paused top-level actors), `actor(id)` (live or stored, finished included), `leases()` (persisted leases
joined with the cache's ship: `resource, ship, actor_id, actor_kind, actor_paused, ship_data, ship_fetched_at`),
`ships()`, `policy()`, `jobs()`; and `rescan()`. `SupervisorControl` implements the actor commands over a bare Supervisor
(`SetPolicy` answers ok=False); `Dispatcher` extends it.

### Dispatcher (`actors/dispatcher.py`, `actors/jobs.py`)
Two parts. **`DispatcherActor`** (`DispatcherState`, kind `dispatcher`) is a persistent top-level actor, so its
policy and assignments survive restarts and its API use follows the actor rules: SCAN (`Call(FetchShipsState())`,
fresh) -> PLAN (settle finished jobs; choose one idle ship and build its job, kept as `pending`) -> START (start it as
an ordinary top-level actor with `supervisor.add`, unless its row already exists) -> PLAN ... When nothing is left it
parks in SCAN with `awaiting_nudge`, and `busy_until` at the next of: `policy.rescan_seconds`, the end of a ship's
failure backoff, a retry after a failed scan (60 s). **`Dispatcher`** is the plain object a front end holds:
`await dispatcher.start()` resumes every stored actor, then finds the stored dispatcher actor or starts one with the
initial policy; it nudges the actor whenever an actor that held a lease finishes, and on `SetPolicy` (applied with
`Supervisor.update`, saved, then a rescan). No busy polling.

- **Idle ship**: no lease held on it (paused actors keep theirs, manual jobs count), not in `policy.reserved`, not
  `held`, not backing off. Busy-ness always comes from the leases, never from the dispatcher's own record, and START is
  idempotent, so a crash can neither double-assign a ship nor start a job twice (crash-replay tested).
- **Policy** (`DispatcherPolicy`): `enabled`, `rules` (`JobRule(job, roles, frames, ships, params)`; tried in order,
  empty filters match all; the first rule whose factory returns a state wins), `reserved`, `rescan_seconds`
  (default 600; None: events only).
- **Outcomes**: DONE clears a ship's failure count; FAILED backs it off (1, 2, 4 ... 60 min); CANCELLED puts the ship on
  `held` (not reassigned) until the next SetPolicy, so cancelling a dispatcher job really stops the ship.
- **Job registry**: `JOBS.register(name, factory, description)` at import time of the module defining the actor;
  `factory(ShipInfo, params) -> BaseState | None` is pure and quick, returns a new top-level state that claims the
  ship (else it is not started), or None to decline. Decline when there is nothing to do rather than return a job that
  ends at once (a finished job frees the ship and wakes the dispatcher). A factory that needs cached data registers
  with `wants_context=True` and is called as `factory(ShipInfo, params, JobContext)`: `JobContext(now, cache)` carries
  the dispatcher's clock time and the context's `FetchCache`, with its `CacheReader` as `.reader` (None without a
  cache), `leases` (the Supervisor's `LeaseTable.snapshot()`, e.g. to decline while another actor holds a
  resource). Two-argument factories are unchanged; `Job.build(ship, params, context)` calls either kind. The context
  also carries `idle_ships` (every ship the dispatcher considers idle now, this one included) and `running()` (live
  states of the running top-level actors), for jobs that split work among ships without a shared parent. Built in:
  `station` (TravelTo `params.waypoint` unless there); `contract`, `trade`, `scout`, `survey`, `buy_ships` and
  `mine_contract` (a multi-ship job: see Mining) live with their actors.
- The dispatcher refuses to be cancelled (pause it or set `enabled: false`) and to start a second dispatcher. It does
  not change fleet membership; whatever buys ships should `invalidate_list` the cache's ship list and may call
  `dispatcher.rescan()`.

### Contracts: `FulfillContract` (`actors/contract.py`)
`ContractState(ship, contract_id=None, negotiate=True, max_unit_price=None, price_max_age=1h)` completes a
PROCUREMENT contract with one ship by buying the goods and delivering them. It claims the ship and, once known, the
contract (`contract_lease`), so two actors never work one contract.
- **Reads go through fetch actors** (`Call(Fetch...State)`, consumed by a `SAW_*` phase): the ship, the contract
  (`FetchContractState`) or the list (`FetchContractsState`; both fresh, `max_age=None`) and the agent's credits fresh
  (`max_age=None`); the waypoints and the market listings read to find sellers with `STATIC_MAX_AGE`, like TravelTo;
  the market at the seller fresh, for its prices. Only the mutating calls (dock, negotiate, accept, purchase, deliver,
  fulfill) are made directly. Without a cache the requests are the same as before. With `SqlFetchCache` the system's
  waypoints are read once for the contract and all its trips (FakeServer one-round contract: 21 requests instead of
  23), and a later contract or trip in the same system skips the market discovery too (16; in X1-DG43 that is 28
  requests per contract, plus up to 28 per trip that needs a fuel stop).
- **Contract:** read the ship (position, cargo), then the given contract, or the agent's contracts: the first usable
  one (unfulfilled PROCUREMENT before its deadlines, accepted ones first). With none, dock and negotiate one at the
  ship's waypoint (which needs a faction there; the actor does not fly to one). Other contract types fail.
- **Feasibility before accepting:** read the waypoints and every marketplace (one per step, like `TravelTo`). A
  market sells a good it lists under `exports` or `exchange`. Every open term's good needs a seller, or the actor
  fails *without accepting*. Then accept.
- **Choosing the seller:** prices (`tradeGoods`) are only shown at markets where the agent has a ship, so "cheapest"
  is known only where a ship has been recently. Known prices (`prices_seen`) come from the discovery reads and, with
  a `SqlFetchCache`, from `CacheReader.cheapest(good, system, since=now - price_max_age)` (filled by scouting ships;
  only markets that export or exchange the good count). If any candidate has a known price, the cheapest of those
  wins (then the shorter trip); otherwise the shortest trip ship -> market -> destination, exports before exchanges.
  Without a cache (or with one that has no reader) only the distance rule and the discovery reads apply. The choice is
  stored per good (`sellers`) so that a resumed run buys where the first one did.
- **Rounds:** `Call(TravelState(dest=seller, dock=True))`, read the market there (price, `tradeVolume`), read the
  agent's credits, then buy `min(tradeVolume, units still to buy, free hold)` per step until the term's remaining
  units are held or the hold is full; `Call(TravelState(dest=destination))`, deliver, repeat. Then the next term;
  finally fulfill. Cargo of other goods is left alone (it only reduces the free space).
- **Permanent failures** (`ContractError`): good not sold in the system, not for sale at the chosen market, price above
  `max_unit_price`, credits below `units still to buy x current price` (checked once per market visit, before
  buying), a hold full of other goods, no usable contract with `negotiate=False`. Prices rise as we buy, so the server can still refuse a later purchase (4600,
  permanent). A failed trip fails the contract.
- **Crash safety.** Every decision comes from `_next(state)`, which looks only at the ship's cargo and the contract's
  progress (`unitsFulfilled`) as last read, never at a count of what we think we did. Reconcile does nothing in the
  read-only phases or while a finished trip waits to be consumed; after a mutating phase (negotiate, accept, purchase,
  deliver, fulfill, dock) it sends the actor back to `SHIP`, which re-reads the ship and the contract (2 GETs), and
  `_next` continues from the truth. A purchase the server applied unseen shows up as cargo, so the missing units are
  bought, not the whole batch again; a delivery shows up as `unitsFulfilled` and less cargo; an accept or fulfill as
  the contract's flags; a negotiation as a contract in the list (re-listed since its id was never seen). The market
  price and the credits are re-read after a resync, too. The crash-replay tests compare credits, cargo, contract
  progress and market prices (which rise with every purchase in the FakeServer), so a double purchase or delivery
  would show, with and without the SQL cache. `bought`/`spent`/`delivered`/`earned` are bookkeeping only and miss a
  request whose response was lost.
- **The `contract` job** (`JOBS`, params `contract_id`, `negotiate`, `max_unit_price`): declines ships without a hold.
  A contract that fails as infeasible (any `ContractError`) is remembered in process memory for
  `INFEASIBLE_COOLDOWN` (1 h, `recently_infeasible()`), and meanwhile the job declines for every ship (or, with a
  `contract_id`, for that contract): the agent holds one contract at a time, so another ship would fail on the same
  one, and the dispatcher's per-ship backoff alone would retry it on each ship in turn. Other failures (a failed
  trip, the API) are left to the dispatcher's backoff. The memory is not persisted; after a restart only the backoff
  applies. A fulfilled contract is followed by a negotiated one, so a job never finishes at once without work. Two
  ships given the job without `contract_id` pick the same contract; the second fails on the contract lease.

- **Checked live** (X1-DG43, 43 IRON_ORE to H54, command ship with a 40-unit hold): the contract was picked from the
  list, 27 markets read, accepted (+1,447), IRON_ORE bought at the exchange B7 (52/unit, `tradeVolume` 180, so
  40 units in one purchase), delivered 40, a second round trip bought and delivered the last 3, fulfilled (+7,082).
  Spent 2,236 on goods and about 800 on fuel; net +5,501 credits, 84 requests for the resumed part plus ~50 before.
  The process was killed mid-flight to H54 with 40 units aboard; `resume_all()` resumed the stored tree, the hop
  reconciled (one GET of the ship), docked, delivered the 40 once and carried on: no repeated purchase or delivery.
  All response bodies validated against the models. The burst of market reads drew two 429s, which the scheduler
  absorbed (paused and retried; a 429 is never applied, so retrying the navigate was safe).
- **Known costs:** a remainder smaller than the hold costs a full extra round trip (here 3 units: about 9 minutes and
  ~300 credits of fuel); the destination H54 *imports* IRON_ORE, and if imports can be bought (unverified) buying the
  remainder there would be cheaper. Without a cache, discovery reads every market once per actor and the first
  TravelTo needing a fuel stop reads them all again; with `SqlFetchCache` both share one read per `STATIC_MAX_AGE`.

### Trade routes: `TradeRoute` (`actors/trade.py`)
`TradeState(ship, min_profit=500, credit_reserve=0, price_max_age=1h, rounds=1)` buys a good where it is cheap and
sells it where it pays more, inside the ship's system, from known prices. It claims the ship.
- **Planner** (`plan_trades`, pure, unit tested): every (good, buy market, sell market) from the known quotes seen
  within `price_max_age`: the cache's (`CacheReader.system_prices`, filled by scouts and by every fresh market read)
  merged with the actor's own reads (`quotes`, newest per market and good; a caller without a cache may seed it).
  Bought only where the good is an EXPORT or EXCHANGE (imports are not sold to us, as for contracts); sold anywhere it
  is listed. Units: at most the free hold, at most `max_batches` (3) transactions of `tradeVolume` per side, and what
  the credits above `credit_reserve` buy after fuel. **Price drift** is modelled conservatively: each transaction of
  `tradeVolume` units moves the price by `price_step` (5%) against us (purchase up, sale down), and units are added
  only while the next one still earns something (`trade_units`). Fuel: CRUISE fuel of the direct flights
  ship -> buy -> sell (routing.py formulas) at the cheapest known FUEL price (default 100 per market unit); the trip
  back is not counted (the next round starts there). Time: those two flights plus 60 s per round. Ranked by profit per
  hour, then profit; only routes with `profit >= min_profit` count.
- **No route:** the actor finishes **DONE** with `reason` set (not a failure: nothing is wrong, there is just nothing
  worth doing). The `trade` job's factory declines in the same case from the cache, so the dispatcher does not start a
  job that ends at once; a run that ends without trading is also remembered for `NO_TRADE_COOLDOWN` (30 min,
  `recently_idle(ship)`, process memory) and the factory declines that ship meanwhile, which covers the case where the
  cache looked better than the fresh reads (a stale cached price).
- **Phases:** SHIP (fresh) -> waypoints (STATIC_MAX_AGE) -> CREDITS (fresh) -> PLAN (no API call) ->
  `Call(TravelState(buy market, dock=True))` -> MARKET (fresh) -> re-check: with the fresh purchase price (the first
  trip is sunk) the round must still clear `min_profit`, else, if nothing is bought yet, the plan is dropped and PLAN
  runs again from here with the fresh price known (at most `MAX_REPLANS` = 3 per round, then DONE) -> CREDITS (fresh)
  -> BUY `min(tradeVolume, target - held, free hold, (credits - reserve) // price)` per step until the target is held,
  the hold is full, the credits run out, or the next price (estimated as the last `pricePerUnit` plus `price_step`)
  reaches the expected sale price -> `Call(TravelState(sell market))` -> MARKET (fresh) -> SELL `min(tradeVolume,
  held)` per step until none is left (whatever the price did: holding cargo helps no one; a sell market that no
  longer trades the good fails with `TradeError`, permanent). Then the next round (`rounds`; None: until no route
  clears `min_profit`), planned from fresh data.
- **Crash safety:** as in FulfillContract, `_next` decides only from the ship's cargo as last read, `target_units`
  (held at planning + planned units) and `selling` (set in the step that decides to leave the buy market, so selling
  part of the load never makes the actor buy again). After BUY or SELL reconcile goes back to SHIP: the ship is
  re-read, and the market price and the credits are read again before the next transaction, so a purchase the server
  applied unseen shows as cargo (only the rest is bought) and a sale as less cargo. Crash-replay tests (with the SQL
  cache, one and two rounds, and without a cache from seeded quotes) compare credits, cargo and both prices of the
  FakeServer, which move with every purchase and sale (`price_step`, `sell_step`), so a double transaction would show.
  `bought`/`spent`/`sold`/`earned`/`profit` are bookkeeping only (they miss a transaction whose response was lost and
  exclude fuel).
- **The `trade` job** (params `min_profit`, `credit_reserve`, `price_max_age` in seconds, `rounds`; `wants_context`):
  declines ships without a hold or with a full one, without a cache, when the cache knows no route that clears
  `min_profit` (cached prices within `price_max_age`, cached waypoint coordinates, the cached agent's credits; the
  cached ship's speed or 30), and during the ship's no-trade cooldown.
- **Checked live** (X1-DG43, read-only): with the command ship docked at H54 and the satellite at H55, a fresh read of
  all 27 markets (34 requests) showed prices only at those two waypoints, and no good bought at one sells for more at
  the other: the planner found no route, so nothing was traded. Trading there needs scouted prices: the agent has one
  probe, and `ScoutMarkets` (below) with more probes would keep the candidate markets' prices within `price_max_age`.

### Buying ships: `BuyShips` (`actors/buy_ships.py`)
`BuyShipsState(order={"SHIP_MINING_DRONE": 2, "SHIP_LIGHT_HAULER": 2}, ship=None, system=None, max_total_price=None,
credit_reserve=0, fleet_target=False, dock=True, price_max_age=1h)` buys ships. The API sells a ship only while one of
ours is at the shipyard (`POST /my/ships {shipType, waypointSymbol}`; the new ship appears docked there), and shows
prices and specs (`ships`) only then too, so one ship is the **presence ship**: `ship`, or, if None, the unleased ship
of the system that reaches the first shipyard soonest (satellites first on a tie), picked from the fleet listing and
the Supervisor's leases. The actor claims it once chosen, and always claims `BUY_SHIPS_LEASE` (`"buy_ships"`), so only
one order runs at a time (two would count each other's ships).
- **Phases:** SHIPS (`FetchShips`, fresh; the first listing is `before`, the ships that existed) -> the system (given,
  else the presence ship's, else the headquarters') -> `FetchWaypoints(traits=SHIPYARD)` and each `FetchShipyard`
  (STATIC_MAX_AGE; `shipTypes` is static) -> per type, in the order's order: choose a shipyard (cheapest known price
  from those reads and `CacheReader.ship_prices` within `price_max_age`, else the nearest; fixed per type), PICK the
  presence ship if needed, `Call(TravelState(dock=True))`, read the shipyard fresh (price, and every type's spec),
  read the credits fresh once per visit, BUY one ship per step, read the shipyard again (the price rises), repeat.
- **Budget:** a type is skipped (`skipped[type]` = why) when its next ship would leave fewer credits than
  `credit_reserve`, push `spent` above `max_total_price`, or is not sold in the system / at the shipyard; the actor ends
  DONE when each type is bought or skipped. So the order's order is its priority when money runs out.
- **Crash safety:** what is still needed is counted from the fleet, never from a counter: ships of each ordered type
  that are not in `before` (with `fleet_target`, all ships: `order` is then the fleet size wanted). A ship's type is the
  purchase response's when it was seen, else its spec signature (frame, reactor, engine, sorted mounts and modules)
  matched against the specs the shipyard showed (`signatures`; a type is only bought after its shipyard was read with
  specs, so the signature is always known in time). After BUY fails or is interrupted, reconcile goes back to SHIPS:
  the fresh listing shows a ship sold to us unseen, which is counted (added to `bought` with `estimated: true` at the
  last quote) and not bought again. Crash-replay tests (with and without the SQL cache, and with the ship picked by
  the actor) compare credits, the fleet and the shipyard prices (each purchase raises them in the FakeServer). Ships
  bought meanwhile by anyone else count too if they match an ordered type. A modified ship (mounts changed) no longer
  matches its type's signature.
- **After each purchase** the cache's ship list is invalidated (`SqlFetchCache.invalidate_list(SHIPS_LIST_KEY)`) and
  every running dispatcher actor is nudged (found in `supervisor.snapshot()` by kind), so it rescans and can give the
  new ships jobs at once rather than when the order finishes.
- **The `buy_ships` job** (params `order` = fleet size wanted per type, `system`, `max_total_price` (per run),
  `credit_reserve`; `wants_context`) uses the idle ship it is offered as the presence ship and builds
  `BuyShipsState(fleet_target=True)`. Restrict the rule to suitable ships (e.g. `frames: ["FRAME_PROBE"]`). It declines
  while any actor holds `BUY_SHIPS_LEASE` (`JobContext.leases`), without a cache or a complete cached ship list (the
  dispatcher's scan writes it), for a ship in another system, when the cached fleet already has the order (counted
  with the specs of cached priced shipyard reads; a type never seen priced counts as 0, and the actor then recounts at
  the shipyard and ends without buying if satisfied), when no cached shipyard sells a missing type (if the cache knows
  the system's shipyards), and when the cached credits minus the reserve pay for no missing type at its known price.
  So a satisfied or unaffordable order is not restarted in a loop. One-off orders go through `POST /actors` with
  `{"kind": "buy_ships", "order": {...}, ...}`.
- **Checked live** (X1-DG43, agent with 180,137 credits, reserve 20,000): shipyards A2 (LIGHT_SHUTTLE 109,252,
  LIGHT_HAULER 421,672, PROBE 35,183), H55 (MINING_DRONE 42,931, SURVEYOR 26,811), C41 (PROBE, SIPHON_DRONE). Two
  miners and a hauler did not fit, so the satellite bought one LIGHT_SHUTTLE (40 cargo, the best cargo per credit) at
  A2 and one MINING_DRONE (MOUNT_MINING_LASER_I, 15 cargo) at H55; 27,954 credits left. The signatures of the live
  ships matched the shipyards' specs, so the lost-response recovery works on real data.

### Headquarters HTTP API (`hq/`)
A FastAPI app, `create_app(services=None, settings=None)` (`hq/app.py`), run with `python -m hq` (uvicorn). It holds
the `Dispatcher` and calls it; the dispatcher does not import HQ. The app gets everything from an `HQServices`
(`dispatcher`, `cache: CacheReader`, `scheduler`, `agent_symbol`, `clock`) yielded by a services factory, an async
context manager entered in the app's lifespan. `live_services(settings)` (`hq/services.py`) is the real one:
ApiScheduler -> client (token from `SPACETRADERS_AGENT_TOKEN`, else `.env`; checked with one `GET /my/agent`, whose
answer seeds the cache; a rejected token stops startup, it never registers an agent) -> `StateStore.sqlite(HQ_DB)` ->
`SqlFetchCache` -> `Supervisor(StepContext(api, RealClock(), cache=cache))` -> `Dispatcher(supervisor,
HQ_INITIAL_POLICY)` and `await dispatcher.start()` (which resumes every unfinished actor stored in that database, so
give each process its own). Every module in `actors/` is imported first, so all state and job kinds are known.
Shutdown unwinds in reverse (actors cancelled between steps, nothing extra saved). Tests pass their own factory
(FakeServer, `StateStore.in_memory()`, FakeClock) and call the app over `httpx.ASGITransport` (`tests/test_hq.py`).

| Method and path | What |
|---|---|
| `GET /health` | status, dispatcher actor id, running/paused actor counts by kind, `ApiScheduler.stats()` |
| `GET /actors?kind=&paused=` | running top-level actors (paused included), live; `ActorView` = common fields + `state` |
| `POST /actors` | body: a state as JSON (`{"kind": "travel", "ship": ..., "dest": ...}`); StartActor; 201 |
| `GET /actors/{id}` | live state, else stored (finished history too); 404 if unknown |
| `POST /actors/{id}/pause`, `/resume`, `/cancel` | the control commands (with the actors it spawned) |
| `POST /commands` | any `Command` as JSON, discriminated by `type` |
| `GET /policy`, `PUT /policy` | the dispatcher policy (`DispatcherPolicy`); PUT replaces it (SetPolicy) |
| `GET /jobs` | job kinds a rule may name |
| `POST /dispatcher/rescan` | scan the ships now; 202 |
| `GET /ships` | union of the dispatcher's last scan (`dispatcher`: ShipInfo + held_by, assignment, reserved, held, failures) and the cache (`cached`: Ship, `cached_at`) |
| `GET /leases` | persisted leases joined with the cached ship |
| `GET /agent` | the cached agent (seeded at startup) |
| `GET /systems/{system}/markets`, `GET /markets/{waypoint}` | cached markets, with the last known trade goods and `prices_at` |
| `GET /goods/{good}/prices?system=&max_age_seconds=` | `buy` (`CacheReader.cheapest`) and `sell` (`best_sale`) |
| `GET /events?kind=&actor_id=&type=&include_state=&snapshot=` | Server-Sent Events of actor changes (below) |

**Event stream.** `GET /events` (`text/event-stream`, a plain `StreamingResponse`) relays the Supervisor's event bus
(`HQServices.events`, by default the dispatcher's). Each message has `event:` (the `RuntimeEvent` type, e.g.
`actor.step`), `id:` (`<epoch>-<seq>`, monotonic within a process) and one `data:` line of JSON (`RuntimeEvent`,
without `state` unless `include_state=true`). On connect it first sends `snapshot` (`EventsSnapshot`: `seq` and the
running actors as `ActorView`s, taken at the same moment as the subscription, so applying the events that follow
keeps a client consistent); `snapshot=false` skips it. Filters (repeatable): `kind` (top-level actor kind),
`actor_id` (also matches the actors it spawned), `type`; they apply to the snapshot too. A browser `EventSource`
reconnects with `Last-Event-ID`: if that id is from this process and still in the bus's history, the missed events
are replayed instead of the snapshot; otherwise a fresh snapshot (or, with `snapshot=false`, a `lagged` message)
tells it to resync. A client too slow for its queue (`HQ_EVENTS_QUEUE`, 1000) gets `lagged` followed by a new
`snapshot`. An idle stream gets a `: keep-alive` comment every `HQ_EVENTS_HEARTBEAT` seconds (15), which is also how
a vanished client is noticed (the send fails). On shutdown `close_event_streams(app)` ends every stream: `python -m
hq` calls it on the shutdown signal (`HQServer.handle_exit`; uvicorn waits for open responses before the lifespan
ends), and the lifespan calls it on exit.

Command endpoints answer `CommandResult`; when `ok` is false the status comes from `error_kind`: not_found 404,
conflict 409 (lease held, actor finished or exists, the dispatcher cannot be cancelled), invalid 422 (unknown kind or
job, state or policy does not validate; a malformed body is FastAPI's own 422), unavailable 503, unsupported 501.
Cache views read the database directly and never call the API; to refresh one, start a fetch actor
(`POST /actors {"kind": "fetch_agent"}`). CORS is off unless `HQ_CORS_ORIGINS` lists origins. OpenAPI: `/docs`,
`/openapi.json`. Settings: `HQ_HOST` (127.0.0.1), `HQ_PORT` (8000), `HQ_DB` (state.db), `HQ_CORS_ORIGINS`,
`HQ_INITIAL_POLICY` (JSON, only when no dispatcher is stored), `HQ_ENV_FILE` (.env).

**There is no authentication.** Anyone who reaches the port commands the fleet, so it binds to 127.0.0.1 and warns
when bound elsewhere. Add auth (see Roadmap) before exposing it beyond localhost.

### Price scouting: `ScoutMarkets` / `ScoutProbe` (`actors/scout.py`)
Prices (`tradeGoods`) are only visible while one of our ships is at the market, so probes (no fuel tank, cheap) are
parked at markets and re-read them; the fetch actor hands each read to the cache, where `cache.reader.cheapest()` /
`best_sale()` find it. The scout never touches the cache itself: with `cache=None` it still reads, but the prices
go nowhere.
- **`ScoutProbeState(ship, system, markets, refresh=15 min, max_rounds=None)`**, one ship (claims its lease): for each
  market of its rotation in turn, `Call(TravelState(dock=False))` (probes orbit; seeing prices does not need docking),
  then `Call(FetchMarketState(max_age=None))`. A pass over the rotation is a round; a round starts at most once per
  `refresh` (`round_started`, waited out with `busy_until`), so a parked probe makes **one request per refresh** and
  stops travelling after its first arrival, and a rotating probe never re-reads a market sooner than `refresh`.
  Runs until cancelled, or for `max_rounds` rounds (tests, one-off reads). The state keeps only the latest read
  (`last_market`, `last_read_at`, `last_goods_priced`, `last_problem`) and counters, never a history.
- **`ScoutMarketsState(system, ships, markets=None, refresh, max_rounds)`**: `FetchShips` (positions; in transit:
  the destination), `FetchWaypoints` (`STATIC_MAX_AGE`; traits name the marketplaces; `markets=None` watches all of
  them), `assign_markets`, then one `Spawn(..., wait="any")` of a `ScoutProbe` per probe that got markets, and `COLLECT`
  (woken by any probe finishing or a restart falling due).
- **Assignment** (`assign_markets`, pure, deterministic): enough probes: one market each, closest (probe, market)
  pairs first; spare probes stay idle (`idle`) and unleased. Fewer probes: each takes the closest free market as its
  seed, every other market joins the nearest seed, and each cluster is a nearest-neighbour tour from its seed.
  Trade-off: short flights (probes are slow; the live one has speed 9) against balance: clusters can be uneven, and a
  market in a cluster of n is read about once per round (n reads plus the tour's flights, at least `refresh`).
  Ranking markets by goods traded would need every market read first; pass `markets` to watch only those that matter.
- **Failures and restarts:** a failed trip or read (the sub-actor already retried) skips that market for the round;
  `MAX_FAILURES_IN_ROW` (5) without a successful read fails the probe (`ScoutError`, permanent). ScoutMarkets spawns
  its probes with `wait="any"`, so it wakes whenever one finishes and restarts a failed one, a fresh
  `ScoutProbeState` for the same ship and rotation, after `restart_backoff` (1, 2, 4 ... 60 min; `restart_at`, waited
  with `busy_until`, which `reconcile` restores after a restart). Until then the parent claims that ship (`claims()` in
  `COLLECT` = the ships waiting for a restart), so no other actor takes it, and the new probe inherits the lease. A
  ship is given up (`failed`, reason in `problems`) after `max_restarts` (3) restarts in a row without a successful
  read in between, or if another actor already holds it when its probe fails; a probe cancelled on its own is not
  restarted (`cancelled`). The parent runs until cancelled (`supervisor.cancel(parent)` stops the probes too), or
  with `max_rounds` until no probe is left running or waiting: DONE, or FAILED if every probe was given up.
- **`scout` job** (`scout_job`, dispatcher, `wants_context`): takes probes only (`is_probe`: `fuel_capacity == 0` or
  role `SATELLITE`) and returns one `ScoutProbeState` per ship, running until cancelled (no parent; a failed probe
  is retried through the dispatcher's job backoff, and its markets go to whichever idle probe is planned next).
  Params: `system` (default and only allowed value: the ship's own), `markets` (allow-list), `refresh` (seconds,
  default 900). Markets come from the cached complete waypoint list of the system. **Coverage without a shared
  parent:** markets in the rotation of a running `scout_probe` of the system (or of a probe a ScoutMarkets is about
  to restart) are covered; the uncovered ones are split with `assign_markets` between this ship and the other idle
  probes of the system (`JobContext.idle_ships`), and this ship takes its share. The dispatcher plans one ship per
  step and sees the job just started, so the next idle probe finds those markets covered and takes from the rest: no
  market is scouted twice, and all are covered while there are idle probes. It declines when every market is
  covered, when its share is empty (more probes than uncovered markets), without a cache, or for another system.
  With no complete waypoint list cached, the first probe gets a **discovery** job (`markets=[]`: one `FetchWaypoints`
  into the cache, then DONE; the dispatcher is nudged and plans again) and the others decline while it runs;
  discovery FAILS if the list still is not in the cache, so the dispatcher's backoff stops a loop. Caveat: an idle
  probe that an earlier policy rule gives another job still counts in the split, so its share waits for the next
  idle probe to be planned.
- **Rate budget:** both actors run at `Priority.BACKGROUND` (inherited by their trips and fetches), so a refresh
  waits behind income and movement requests. N parked probes at a 15 min refresh cost N/900 requests per second.
- **Crash safety:** the steps only `Call` (TravelTo reconciles itself) or `Spawn`; ScoutMarkets' reconcile only
  restores its restart timer. Crash-replay tests cover the parent (with and without the SQL cache), restarts (a probe
  that fails, is restarted and given up), and a rotating probe, bounded by `max_rounds`. The dispatcher end-to-end
  test runs the `scout` job with two probes (discovery, split, prices in the cache, no overlap).
  The FakeServer can drift prices (`add_good(..., drift=)`, per `drift_period`) so the tests see new prices land.
- **Live** (one round, parked probe at X1-DG43-H55, SQL cache): 8 requests (ships; 5 waypoint pages; the probe's
  trip read the waypoints from the cache and found it already there, 1 ship GET; 1 market read with 3 priced goods).

### Surveys: `SurveyWaypoint` (`actors/survey.py`)
A survey (`POST /my/ships/{ship}/survey`, needs a surveyor mount, the ship in orbit at an asteroid-type waypoint) lists
the deposits a later extraction with it draws from (a good repeated = more likely), with a `size` (SMALL / MODERATE /
LARGE: how many extractions before it is exhausted) and an `expiration`. Mining picks the waypoint and the survey from
the cache; the survey must then be sent back verbatim (`POST .../extract/survey`; the server checks its signature).
- **Models and client** (`models/fleet/survey.py`): `Survey(signature, symbol, deposits, expiration, size)` keeps the
  exact JSON object it was parsed from (`to_api()`: timestamp text and unknown fields untouched; also after a round
  trip through the cache), plus `goods()` and `share(good)`. `fleet.create_survey(ship)` ->
  `CreateSurveyResponse(cooldown, surveys)`; `fleet.get_cooldown(ship)` -> `Cooldown` or None (the API answers 204
  without one; `InternalClient.get_or_none`). `client/errors.py`: `COOLDOWN_CONFLICT` (4000, 409, not permanent),
  `SURVEY_UNUSABLE_CODES` (4220 verification, 4221 expired, 4224 exhausted: drop the survey); 4222 (waypoint cannot be
  surveyed) is permanent, as is 4240 (no surveyor).
- **Cache** (tables above): `store_surveys` upserts by signature, so a retried step writes the same rows. Queries
  ignore surveys expiring at or before `valid_at` (None: the real time; pass the clock's time, plus a margin if the
  survey must last). `best_survey(waypoint, good, now)`: highest share of the good, then the larger size, then the
  later expiration (`survey_rank`). `waypoint_yield(system, good, now)`: one `WaypointYield(waypoint, surveys,
  deposits, best_share, best_signature, score)` per waypoint with a valid survey holding the good, `score` = sum of
  share x size rank (1/2/3), best first: which waypoints hold a lot of it. `drop_survey(signature)` after an extraction
  fails with one of `SURVEY_UNUSABLE_CODES`; `prune_surveys(now)` deletes expired rows (optional, queries skip them).
- **`SurveyState(ship, waypoint=None, goods=[], max_surveys=None, target_valid=None, min_validity=10 min)`**, claims
  the ship. Phases: SHIP (`FetchShip`, fresh) -> SAW_SHIP (no surveyor or another system: `SurveyError`, permanent)
  -> [`FetchWaypoints` (STATIC_MAX_AGE) -> PICK: `pick_waypoint`, pure: asteroid types (`SURVEYABLE_TYPES`), most
  wanted goods suggested by the deposit traits first (`TRAIT_GOODS`, approximate: live, a COMMON_METAL asteroid's
  surveys also held SILICON_CRYSTALS and ICE_WATER), not STRIPPED, nearest] -> TRAVEL (`TravelState(dock=False)`,
  skipped when there) -> ARRIVED -> ORBIT (only if the trip did not end in orbit) -> SURVEY, repeated. SURVEY checks
  the stop conditions (`max_surveys` requests made; or `target_valid` surveys of the waypoint with a wanted good valid
  for `min_validity` more, counted in the cache plus `own`; neither: until cancelled), waits out the cooldown with
  `busy_until` (no request), else surveys once, stores the surveys if the context's cache has `store_surveys`, and
  sets `busy_until` to the new cooldown's end (not after the last survey). Bookkeeping: `surveys_made`,
  `surveys_found`, `last_signatures`, `last_best_share`, `stop_reason`. Priority MOVEMENT (one request per cooldown;
  surveys expire, so they should not starve behind scouting).
- **Crash safety:** a survey is not idempotent on the server, but repeating one only costs the cooldown. Reconcile (in
  ORBIT and SURVEY) reads the ship once: position and status send it back to TRAVEL or ORBIT, and its `cooldown` is
  waited out, so a survey whose answer was lost is never followed by a request during the cooldown (the crash-replay
  test counts 409s: none). Lost surveys are simply lost.
- **The `survey` job** (`wants_context`; params `waypoint`, `goods`, `target` (default 10; null: until cancelled),
  `min_validity` (s, default 600), `max_surveys`): only ships with `ShipInfo.can_survey`; declines a waypoint in
  another system, and, with a cache, when `target` valid surveys of the waypoint are cached (with no `waypoint`: of
  the one `pick_waypoint` would choose from the cached waypoint list, else of the whole system). So a policy rule keeps
  `target` surveys in stock: the job ends at the target and is started again once enough have expired.
- `ShipInfo` gained `mounts` (symbols; empty for scans stored before) and the computed `can_survey`.
- **FakeServer:** `add_asteroid(symbol, x, y, deposits, type=, traits=)`; ships take `mounts=`; a surveyor in orbit
  gets one survey per point of strength (I/II/III: 1/2/3), deterministic from the waypoint and its survey count, and a
  `survey_cooldown` (70 s; live it was 90 s with a SURVEYOR_II); a survey during it answers 409 / 4000;
  `GET .../cooldown` answers 204 without one; preconditions 4240 / 4223 / 4214 / 4222 as the API. `server.surveys` holds every survey handed out.
- **Live** (X1-DG43, command ship with MOUNT_SURVEYOR_II, SQL cache): H54 -> BE5F (engineered asteroid, 33 units, about
  40 s), orbit, one survey: 2 SMALL surveys of 4 and 7 deposits valid about 51 min, cooldown 90 s, 10 requests (the
  ship twice: SurveyWaypoint and TravelTo each read it; 5 waypoint pages). Raw survey JSON (millisecond timestamps)
  round-tripped through the cache unchanged; `waypoint_yield` ranked it. The ship was left in orbit at BE5F (it sells
  fuel) with 10 fuel.

### Mining a contract: `MineContract` (`actors/mining.py`)
`MineContractState(miners=[...], haulers=[...], contract_id=None, waypoint=None, survey=True, keep=["FUEL"],
poll=2 min, max_wait=15 min, max_restarts=3)` works one PROCUREMENT contract with X miner ships that stay at one
asteroid and Y haulers that carry the good to the delivery waypoint ("the miners don't have to actually move").
Without a contract (`sell=good, sell_at=market, quota=units`) the haulers sell at a market instead, until `quota`
units are sold (the live demonstration below).
- **Coordinator** (kind `mine_contract`; claims every ship until it spawns, then only the ships of children waiting
  for a restart, plus the contract lease): SHIPS (`FetchShips`, fresh: each ship exists, one system, holds; miners
  need a `MOUNT_MINING_LASER*`) -> the contract (`FetchContract`, or the first usable PROCUREMENT from
  `FetchContracts`) -> its first open term (good, destination, units) -> the mine: `waypoint`, else the best one the
  cached surveys show for the good (`CacheReader.waypoint_yield`, `picked_by: "surveys"`), else `pick_waypoint` over
  the waypoints (deposit traits; `"traits"`) -> ACCEPT if needed (after the mine is known, so an order without an
  asteroid fails unaccepted) -> SPAWN one `ContractMiner` per miner and one `ContractHauler` per hauler with
  `Spawn(wait="any")` -> COLLECT. A failed child is restarted after `restart_backoff` (1, 2, 4 ... 60 min, as
  ScoutMarkets; the parent holds its ship meanwhile), and given up after `max_restarts` restarts in a row without
  progress or if another actor took the ship; once every miner or every hauler is given up, the others are stopped
  and the coordinator fails. A hauler that ends DONE has seen the term complete: the coordinator asks every running
  child to stop (`Supervisor.update(child, request_stop)`: `stop_requested`, applied between the child's steps; a
  trip or read in progress completes first; the children end DONE), waits for them, and re-reads the contract
  (CHECK): the next open term starts another round (same ships; the mine is picked again for a new good unless
  `waypoint` was given), else FULFILL. Bookkeeping (`extracted`, `transferred`, `delivered`, `sold`, `jettisoned`,
  `earned`) is summed from the finished children.
- **Miner** (`MinerState`, kind `contract_miner`): SHIP (`FetchShip`) -> travel once (`TravelState(dock=False,
  use_cargo_fuel=False)`), orbit -> then `_miner_next` decides from the ship as last seen: jettison goods other than
  the contract's and `keep` (one good per step, all units; selling them would need a trip to a market that buys
  them, which this version does not plan); if it holds the good and has not looked since the hold last gained it,
  read every ship (`FetchShips`, fresh: the haulers' positions, nav status and free room, and its own hold, in one
  snapshot) and transfer `min(held, room)` to the hauler in orbit at the waypoint with the most room; with room left,
  survey (a surveyor mount, a cache with `store_surveys`, `survey=True`, and no cached survey of the waypoint with the
  good valid for 30 s more; after a survey without the good it extracts 3 times before surveying again), else
  extract: the cooldown is waited out with `busy_until`, then the best cached survey for the good (`best_survey`,
  valid for 30 s more) is used if there is one (`extract_with_survey(survey.to_api())`; only its signature is kept on
  the state, the survey is loaded from the cache), else a plain extract. A survey refused with
  `SURVEY_UNUSABLE_CODES` or 4270 (another waypoint) is dropped from the cache (`drop_survey`) and the next best one
  is used. With a full hold and nothing to hand over it waits for a hauler's nudge or `poll`. Runs until stopped.
- **Hauler** (`HaulerState`, kind `contract_hauler`): SHIP, CONTRACT (fresh; `need` = the term's units still to
  deliver) -> to the mine (`dock=False`), orbit, then wait (`awaiting_nudge`, `busy_until` = `poll`, or the end of
  `max_wait` once it holds something), re-reading every ship on each wake (its own hold, and the good the other
  haulers carry). It leaves for the destination (`dock=True`) when it holds `need` less what the other haulers carry,
  or its hold is full, or it has waited `max_wait` since it started loading (`loading_since`, on the state, so the
  timeout survives a restart) with something aboard. Docked at the destination with the good, it always unloads:
  deliver `min(held, need)` (the response's contract updates `need`), or, selling, read the market (fresh:
  `tradeVolume`) and sell `min(held, tradeVolume)` per step until the hold is empty. DONE when `need` reaches 0, else
  back to the mine, where it re-reads the contract (other haulers may have delivered).
- **Hand-over and nudges.** Miners push (a transfer is the sending ship's action, and each actor commands only its
  own ship). The API requires the same waypoint, both docked or both in orbit (4271), the units in the sender's hold
  and room in the receiver's (4217); the response shows both holds (`cargo`, `targetCargo`; the hauler's goes to the
  cache with `note_cargo`). A transfer refused for the receiver's position or hold (`TRANSFER_TARGET_CODES`: 4217,
  4234, 4271) is not a failure: the miner looks again after its next extraction. Miners nudge the receiving hauler
  after a transfer, and a hauler nudges the miners when it starts loading (`Supervisor.nudge`, found by kind, ship and
  `parent_id` in `supervisor.running()`): in memory only, to save waiting. A nudge lost to a restart costs nothing:
  a reloaded actor that was waiting for one reconciles and looks at once.
- **Crash safety.** Decisions come from holds and positions as last read, never from counts of what was done. After a
  failed or interrupted direct request (orbit, jettison, transfer, survey, extract, deliver, or a wait), reconcile
  sends the actor back to SHIP, which re-reads the ship (the hauler also the contract). A transfer whose response
  was lost shows as less of the good on the miner (and, at the next listing, more on the hauler), so only the rest
  is transferred; a delivery shows as `unitsFulfilled`. After a sale, the hauler's reconcile reads the ship itself
  (one GET) and counts the drop of the good in its hold as sold, so the quota that ends a selling run counts a sale
  whose response was lost (the hauler alone commands its ship). Cooldowns come from the ship's `cooldown` after a
  restart, so no request hits one (the tests count no 409). The coordinator's reconcile sends ACCEPT and FULFILL
  back to CHECK (re-read the contract) and restores its restart timer in COLLECT; stopping is idempotent
  (`request_stop` is a no-op on a finished child). `extracted`/`transferred`/`delivered`/`earned` are bookkeeping and
  miss a request whose response was lost.
- **Leftovers.** Miners mine until stopped, so up to a hold per miner (and anything a hauler could not deliver) is
  left aboard when the term completes. That is also why the crash-replay world (`MiningWorld`) leaves the miners'
  cargo out of the comparison: how much they hold when stopped depends on how a crash shifted the actors'
  interleaving (`FakeClock` jumps time for every sleeper). Everything else must match: contract, credits, the
  hauler's hold, every ship's position, nav status and fuel; the end-to-end test also checks that what was extracted
  equals what was delivered plus what is still held (nothing lost or doubled).
- **The `mine_contract` job** (`wants_context`; params `miners`, `haulers` (counts, default 1 each), `contract_id`,
  `waypoint`, `survey`, `keep`, `poll`, `max_wait` (seconds)). The dispatcher hands out one ship at a time, so the job
  is a policy rule that starts the multi-ship actor only once enough ships are idle: offered a miner or a hauler, it
  takes the first `miners` idle ships of the system with a laser and a hold and the first `haulers` with a hold and a
  tank but no laser (`JobContext.idle_ships`, by symbol), and returns one state claiming all of them if the offered
  ship is among them. The dispatcher records the job under the offered ship; the other ships are busy through their
  leases. It declines while a `mine_contract` or `contract` actor runs (one contract at a time) or the given contract
  is leased. A failed run backs off only the offered ship, so another group may be tried; for a specific fleet,
  start it with `POST /actors` (`{"kind": "mine_contract", "miners": [...], "haulers": [...], ...}`) instead.
- **Client and models:** `fleet.extract(ship)`, `fleet.extract_with_survey(ship, survey)` (body `survey.to_api()`;
  `InternalClient.post` sends a dict verbatim) -> `ExtractResponse(extraction.yield_ (alias "yield"), cooldown,
  cargo, modifiers, events)`; `fleet.transfer(ship, good, units, to_ship)` -> `TransferCargoResponse(cargo,
  targetCargo)`; `fleet.jettison(ship, good, units)` -> `JettisonResponse(cargo)`; `fleet.sell` existed. Error codes
  (`client/errors.py`): 4217, 4218, 4219, 4228, 4234, 4253 (destabilized), 4270 and 4271 are not permanent (stale
  views, or handled by the actor); 4231/4232/4233 (transfer target not found / another agent's / the same ship) and
  4261 (no yield) are.
- **FakeServer:** a ship with `MOUNT_MINING_LASER_I/II/III` in orbit at an asteroid extracts `LASER_YIELD` (4/7/10)
  units per laser, capped at its free room (a full hold: 4228), with a cooldown of the longest `LASER_COOLDOWN`
  (60/70/80 s); the good is the waypoint's deposits in turn, or the survey's (`extract/survey`: 4220 for a survey it
  did not hand out or one changed, 4221 expired, 4224 after `SURVEY_USES` (SMALL 3, MODERATE 6, LARGE 9) uses, 4270
  another waypoint). Transfers and jettison follow the API's rules above; `server.extractions` logs each yield.
- **Live** (X1-DG43, sell mode: the only contract offered was HYDROCARBON, which BE5F does not yield): miners -1
  (MOUNT_MINING_LASER_II, surveyor) and -4 (MOUNT_MINING_LASER_I), hauler -3, BE5F, IRON_ORE sold at H54, quota 40.
  Done in about 32 minutes: about 50 extractions, 41 IRON_ORE mined and transferred (-1: 29, -4: 12), 153 other units
  jettisoned (the one survey used was copper-heavy), 2 trips, 41 sold for 2,296 credits (56 per unit), no errors and
  no rate limiting (161 requests). The hauler's first trip went on the `max_wait` timeout with 24 units.

### Resource leases (`runtime/leases.py`)
At most one actor commands a ship at a time. A state declares what it needs with `claims()`; `NavigateState` claims
`ship_lease(self.ship)`. A top-level actor leases the union of its whole tree's claims (itself plus the sub-actors it
has `Call`ed), so a called sub-actor uses its caller's lease. The Supervisor checks leases:
- in `add()`, which raises `LeaseConflict`;
- when a step `Call`s a sub-actor or `Spawn`s children: on conflict the step is discarded and the node fails at once,
  before any request touches the ship (siblings may not share a ship either);
- leases are released when an actor finishes or is removed, and shrink when a called sub-actor finishes.

Two actors may hold the same resource only if one is an ancestor of the other: a parent that spawns a child for its
own ship is waiting meanwhile, so the lease is lent to the child. The table is in memory; the store mirrors it in the `leases`
table (see Persisted leases), and `resume_all()` rebuilds it from the unfinished actors. Rule: put a ship into the state in one step and use it from the next, so it is leased
before the first request.

### Persistence (`runtime/store.py`)
SQLAlchemy, one row per top-level actor (`actor_id`, `kind`, `status`, `parent_id`, JSON state, `updated_at`), plus
its lease rows. SQLite in WAL mode by default (`StateStore.sqlite("state.db")`, see Database layout), in-memory for
tests. Writes are synchronous: one small upsert
per step; `save_many()` writes a spawning parent and its children in one transaction. There are no schema migrations:
`create_all` does not add columns to an existing table, so delete an old `state.db` (or `state.cache.db`)
after a schema change.

### Supervisor (`runtime/supervisor.py`)
`add()` and `resume_all()` start runners in tasks named `actor:<kind>:<id>`; `spawn()` does the same for children.
`wait()` / `wait_all()` return final states (`wait_any()` / `finished()` back `Spawn(wait="any")`; `running()`
lists live states), `pause()` / `resume()` / `cancel()` control actors (see Control),
`remove()` kills and deletes an actor and its children, and
`snapshot()` returns live JSON for every actor, including `waiting_for`. If an actor dies of a `BaseException` (the
process is being killed), every `wait()` raises it too instead of hanging. If a runner itself crashes (a bug, not a step error), it is restarted from its last save, up to 3
times. Shutdown saves nothing extra: the store already holds each actor's last completed step.

### Clock (`runtime/clock.py`)
`RealClock` / `FakeClock`. The scheduler and runner only use the injected clock, so tests run in virtual time.

## Verification

1. **By construction:** the runner owns the loop, step copies are transactional, and phase coverage is checked when
   the class is defined.
2. **Step lint** (`runtime/step_lint.py`, run by `tests/test_step_lint.py` over `actors/` and `tests/`):
   - every API call is written directly in a step or `reconcile` as `await <...>.api.<...>(...)`; any other use of
     the API (in a helper, in a nested function, through an alias, or passed as an argument) fails;
   - a step makes at most one API call;
   - a step does not `await` inside a loop.

   Exempt a function with `# step-lint: allow` on its `def` line. The lint recognises the API by the name `api`.
3. **Crash replay** (`tests/harness/crash.py`): `assert_crash_safe(make_world, make_state)` runs the actor once
   without crashes, then crashes it before and after every request, resumes from the store (all unfinished actors,
   as a restarted process would), and requires the same game outcome and the same number of stored actors. `tests/harness/fake_server.py` is an in-memory SpaceTraders that implements only the endpoints used
   so far; extend it with each new actor.

## Writing an actor

```python
class MinePhase(StrEnum):
    GO = "GO"; EXTRACT = "EXTRACT"; ...

class MineState(BaseState):
    kind: Literal["mine"] = "mine"
    phase: MinePhase = MinePhase.GO
    ship: str
    asteroid: str

async def go(s: MineState, ctx: StepContext) -> Outcome:
    return Call(NavigateState(ship=s.ship, dest=s.asteroid, dock=False), then=MinePhase.EXTRACT)

class Mine(Actor[MineState]):
    State = MineState
    steps = {MinePhase.GO: go, ...}
    priority = Priority.INCOME
    @staticmethod
    async def reconcile(s, ctx): ...  # re-read the ship and fix s.phase
```

Then add a crash-replay test with `assert_crash_safe`.

## Roadmap (planned, not built yet)

- **Waiting for a lease:** a conflicting `Call`, `Spawn` or `add()` fails today. Queueing it until the ship is free
  would let work for one ship be submitted ahead of time (watch out for deadlocks between actors waiting on each
  other).
- **Pruning finished actors:** finished rows (including spawned children) are kept as history; prune old ones.
- **Schema migrations** for the `actors` table (e.g. Alembic) once there is a `state.db` worth keeping.
- **HQ authentication (required before exposing HQ beyond localhost):** e.g. a bearer token from the environment
  checked by a FastAPI dependency on every route (read-only and command scopes later), and HTTPS via a reverse proxy.
- **More events:** ship and market changes (from the cache, e.g. after a fetch actor stored them) and scheduler
  stats are not streamed; `GET /events` covers actors only. Events are not persisted, so the replay window is the
  last 1000 events of the running process.
- **Tighter burst model:** the pool's real refill rate is still unmeasured (the earlier "faster refill" was the
  per-connection limiter, see above), and its state only shows as a 429. Measuring it on one pinned connection,
  or deliberately spreading requests over several connections, could squeeze out more requests; so could a
  shared record of recent pool use, to start new processes with more than an empty pool.
- **Cache updates from actors:** actors that learn a ship's state as a side effect (NavigateTo's nav and fuel,
  refuel and trade responses) could write it to `cache.ships` (and market transactions to `market_goods`), so
  observers see current positions without extra GETs. Today only fetch actors fill the cache.
- **Invalidate on membership changes:** `BuyShips` calls `invalidate_list(SHIPS_LIST_KEY)` after each purchase; a
  scrapping actor should too. Snapshots of other lists (contracts) will need the same.
- **More cached reads:** jump gates, systems (coordinates), contracts; cache pruning (markets of systems
  we left) and a price history table if trade planning needs trends rather than the last price.
- **Route planning:** `TravelTo` plans CRUISE and DRIFT. BURN (twice the fuel, about twice as fast) is not planned:
  `routing.py` has its formula, unchecked against live flights; it would be another mode per edge, with a cost that
  trades fuel (and so refuel stops) for time. Trips between systems (jump gates, warp) are not planned. The escape
  reserve is the direct CRUISE fuel to the nearest fuel station; a multi-hop escape could need slightly less.
- **Contracts:** sellers are chosen by distance unless the cache has recent prices (scouting fills them); a scouting
  job that keeps the candidate markets' prices fresh would make cheapest-first buying the rule, and allow an estimate of the total cost (price rises per purchase) before accepting. Not built: mining or
  siphoning for goods that are not sold (mining is built: `MineContract`), selling unrelated cargo to make room,
  negotiating at the HQ when the ship is elsewhere, TRANSPORT/SHUTTLE contracts, several ships per contract (one `Spawn`ed buyer per ship), a profitability
  check (payment vs. purchase and fuel cost) before accepting.
- **Mining:** not built: selling the goods miners jettison (a hauler trip to a market that buys them, worth it for
  valuable ores) and the leftovers when a term completes (miners mine until stopped; a miner could stop once what is
  held and delivered covers the term, from the listing it already reads); several waypoints, or moving miners when a
  waypoint is exhausted or destabilized (4253 is retried with the runner's backoff today); siphoning gas (HYDROCARBON
  contracts) with `MOUNT_GAS_SIPHON`; refining; picking the miner/hauler split from yields and trip times; a separate
  surveyor actor feeding the miners (today a miner with a surveyor surveys only when no valid survey has the good);
  the `mine_contract` job backs off only the offered ship after a failure.
- **FakeClock:** `sleep` jumps the shared time for every sleeper, so parallel actors interleave step by step rather
  than in time order. A discrete-event clock (advance to the earliest pending deadline once every task is waiting)
  would make timing between actors realistic and would let crash replay compare the miners' cargo too.
- **Trade routes:** not built: trades across systems, several goods per round (filling the
  hold with a second good on the same leg), buying at one market and selling at several, a learned price-impact model
  per market (supply/activity, from a price history) instead of the fixed `price_step`, steering the scouts toward the
  markets that trade routes use, and fuel stops in the trip time estimate.
- **Surveys and mining:** extraction (`POST .../extract`, `.../extract/survey` with `Survey.to_api()`) and a mining
  actor that takes `best_survey`, drops a survey on `SURVEY_UNUSABLE_CODES` and counts extractions against its size;
  `pick_waypoint` could weigh `waypoint_yield` of already cached surveys and fuel/trip time, not only traits and
  distance; several surveyors per waypoint (`Spawn`); `prune_surveys` on a timer.
- **Scouting:** re-assign when probes are bought, given up or markets appear (ScoutMarkets keeps its first
  assignment; the `scout` job only hands uncovered markets to new probes and never rebalances running ones, so a probe
  added later may get nothing while another rotates through many markets); weight markets by trade volume or by what
  trading actors ask for; vary `refresh` per market (busy markets more often); scouting other systems (jumps). The
  `scout` job has no crash-replay test of its own (the dispatcher never finishes; its probes are covered).
- **Wait-any parents that fail** leave their running children running (reachable with `cancel(parent)`); cancelling
  them automatically would need the runner to call the supervisor from `_fail`.
- **Measured clock offset:** the fixed 1 s `wait_margin` covers the skew seen so far. The `Date` header is a poor
  source (it lagged the rate limiter's clock by up to ~0.9 s); the scheduler's offset estimate from
  `X-RateLimit-Reset` (`stats().clock_offset_seconds`, ~0 here) could be checked against ship arrival times.
- **State migrations:** `schema_version` is stored on every state; add a per-kind migration hook before changing a
  state class incompatibly.
- **Several processes on one IP** share the limit. Header sync corrects the per-second estimate and new processes
  start with an empty pool, but the burst pool is still guessed; running all agents in one process stays best.
