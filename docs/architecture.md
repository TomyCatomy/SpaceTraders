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

### ApiScheduler (`client/scheduler/`)
- Callers `submit()` a request and await the response. One dispatcher task waits for a token and then pops the
  **highest-priority request waiting at that moment**. Choosing late means urgent work overtakes queued background
  work and cancelled callers cost nothing.
- **Background share** (`background_share`; HQ: `HQ_BACKGROUND_SHARE`, default 0.5). Strict priority starved
  exploring when trading filled the whole limit (live: 68% of requests were trading, background waited 183 s on
  average). With a share, a free slot goes: to a 429 retry or CRITICAL; every 4th slot, while some request has
  waited over 60 s, to the oldest of those; then AHEAD (trade actors with a hold of 80 or more, `Actor.priority_for`;
  the explore controller), then MOVEMENT; then INCOME and BACKGROUND, the share going to BACKGROUND while both wait.
  So no class starves (live, without the age bound and MOVEMENT's place: a permanently full INCOME queue left ships
  unmoved for 12 minutes and more). No cap on any actor. 0 is strict priority, which can starve.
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
- **Observers** (`scheduler.add_observer(fn)`, `client/scheduler/records.py`): every sent attempt (a retried 429 is
  two) is reported synchronously as a `RequestRecord`: send time, method, endpoint template (`endpoint_template`:
  `/v2` dropped, the segment after `ships` / `contracts` / `systems` / `waypoints` / `agents` / `factions` becomes
  `{ship}` ...), the caller's priority (the original one on a retry), `source` (`request_source` ContextVar, set by
  the runner to the top-level actor's kind), status (None if sending raised), latency and time queued (since the
  submit, or the requeue after a 429). An observer that raises is logged and ignored. The scheduler knows nothing of
  where records go: `runtime/api_usage/` (below) is the persistent one.

### State (`runtime/state/`)
- Every actor's state is a pydantic `BaseState` subclass with a unique `kind` and a `phase` StrEnum.
- **Nothing that must survive a restart lives in a local variable.** Loop positions, targets, and results are
  fields on the state.
- States form a tree: a node that called a sub-actor holds it in `sub` (polymorphic, loaded by `kind`), and the
  tree is saved as one document.

### Actors and the runner (`runtime/actor/`)
- An actor is `State` + `steps: {phase: step_fn}`. Defining the class fails unless `steps` covers every phase.
- A step does one thing (normally one API call) and returns the next phase, `Call(child, then=phase)`, or `None`
  for done. The runner owns the loop, so step locals die by construction.
- **Each step runs on a deep copy** of the state (`copy_state`, runtime/state/copying.py; no memo, so shared references become separate copies) and is committed only if it returns, then saved. A step that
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
- **Outages never fail an actor.** Transient transport errors (`is_transient_error`: timeouts including the pool's,
  connection and proxy errors, 429, 502-504) are counted apart (`outages`) and retried for as long as they last.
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
running; `cancel(parent)` still reaches them. Crash-replay tested (`tests/test_spawn_all.py`, `tests/test_spawn_any.py`, and ScoutMarkets restarts).

### Multi-hop travel: `TravelTo` (`actors/travel/`, `actors/routing/`)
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
  fuel than the tank holds (a far asteroid) keeps the reserve as FUEL in the hold instead (`use_cargo_fuel` and
  room): a topped-up tank plus `routing.escape_cargo` units, the fewest a least-fuel CRUISE route out to one of the
  3 nearest fuel stations pours on the way (multi-hop: no CRUISE hop may exceed the tank). Else, with
  `drift_escape`, it arrives with 1 fuel (`DRIFT_RESERVE`) to drift out (CRUISE then DRIFT; slow: at speed 9, 164
  units of DRIFT are about 76 min); else `NoRouteError` (`keep_escape_fuel=False`: a one-way trip keeping nothing).
  The plan's `escape` (CRUISE / CARGO_FUEL / DRIFT / NONE), `escape_cargo` and `planned_seconds` show the choice
  (`actors/travel/escape.py`).
  Why: the live command ship once planned A1 -> E45 (refuel) -> B28 correctly, but B28 sells no fuel and is 270+
  units from every fuel market, so it arrived with 70/400 and could not leave in CRUISE.
- **Plan** (`plan_route`, pure): Dijkstra over (waypoint, fuel left), each hop in CRUISE, DRIFT or (with
  `allow_burn`) BURN. A hop is allowed if its fuel fits what the ship departs with: its fuel, or a full tank where
  fuel is sold. Cost is lexicographic (DRIFT seconds, value, refuels, hops): a route without DRIFT wins whenever
  one exists, and otherwise the route drifts as little as possible, so a stranded ship cruises as far as its fuel
  goes, drifts to fuel, refuels and cruises on. DRIFT can be turned off (`allow_drift=False`). The value is the flight
  time by default: with BURN allowed the fastest feasible mix wins (fuel is not in the cost), with refuel stops where
  a BURN hop does not fit the tank. With a **value of time** (`TravelState.time_value`, credits per second; the
  `CostModel` of `plan_route(time_value=, fuel_price=)`) it is credits, `seconds * time_value + fuel burned *
  fuel_price / 100`, so BURN is flown only where the time it saves is worth its fuel (break-even about
  `fuel_price / 100 * speed / 12.5` credits/s: 0.9/s at speed 15, 2.1/s at speed 36 with FUEL at 73). Only fuel
  burned counts (what is bought and not burned stays aboard). `fuel_price` defaults to the cheapest FUEL price the
  cache knows in the system, else 100, fixed on the state at the first plan. DRIFT stays a last resort with a time
  value too (by value it would win only below about 0.1 credits/s). The dominance pruning stays exact: every cost
  component is a non-negative per-hop sum that does not depend on the fuel aboard; brute-force tests check both costs.
  Probes (fuel capacity 0) have no fuel constraint and only cruise. No route raises `NoRouteError`, which `TravelTo.is_permanent` treats as permanent. The formulas are in
  `actors/routing/` (CRUISE, DRIFT and BURN matched live flights to the second; BURN: X1-AN9, F53 -> D44, d 80.06,
  speed 36: 43 s and 160 fuel, as predicted); the FakeServer
  uses the same functions.
- **Cargo fuel** (`use_cargo_fuel`, default on): FUEL carried in the hold refuels
  the tank where no fuel is sold, so a trip needs fewer (or no) detours to fuel stations. 1 FUEL unit (market and
  cargo) = 100 ship fuel (the refuel endpoint's description). The planner's state adds the FUEL in the hold and
  whether it was bought yet: at the first fuel station the route stops at (the start counts) it fills the free room
  in the hold with FUEL, and wherever fuel is not sold it may move whole units into the tank (`refuel` with
  `units=100*n, fromCargo=true`; whole units only, so no fraction is lost, except that a tank smaller than 100 (an
  80-fuel drone) takes one unit whenever it is not full and is filled, the rest lost: `routing.pour_units`; how the
  API counts that unit is unchecked, the FakeServer takes one per started 100). The purchase is free in the search, so a cargo-fuel route is never slower than a station-hopping one,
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
  marketplace, is not documented (the spec's refuel description, written for buying, says docked at a marketplace
  selling fuel; `fromCargo` has only "whether to use the FUEL in your cargo"). Far extraction sites rely on it. The
  plan docks first (any waypoint can be docked at) and assumes no market is needed; the FakeServer does the same. If
  the live API refuses, the hop fails after its retries, the trip replans into the same plan and fails after
  `MAX_HOP_FAILURES`; then `use_cargo_fuel=False` is the way round until the planner knows the rule. Check it live
  (one docked `refuel(fromCargo)` away from a market) before relying on it.
- **Flight mode:** each hop carries its mode and NavigateTo sets the ship's mode (`PATCH nav`, its own step) before
  navigating when the ship is not known to be in it already. The ship's mode persists, so after a DRIFT (or BURN) hop
  it stays in that mode until the next NavigateTo hop sets another; the mode a ship is in is read with every ship fetch and taken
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

### Fetch actors and the cache hook (`actors/fetch/`, `runtime/fetch_cache.py`)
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

**Request usage (`runtime/api_usage/`).** `ApiUsageRecorder(engine)` is a scheduler observer that adds each
record to an in-memory counter per (minute, endpoint, method, priority, source, status class 2xx/3xx/4xx/429/5xx/
error); `flush()` adds them to the `runtime.api_usage` rows (count, latency and queue-wait sums and maxima,
queue-wait buckets <= 1/10/60 s) in one transaction, and `running()` flushes every 60 s and on exit (a crash loses at
most the last minute). Runtime schema, so it survives a deleted cache; the recorder calls `create_all`, so an
existing `state.db` gets the table at the next start. `ApiUsageReader(engine, recorder)` merges stored and unflushed
rows; `minute_series`, `by_endpoint` and `usage_summary` (rate against the 2/s sustained limit, by priority and
source, p95 wait as a bucket bound) are pure.

To add a cache table, subclass `CacheBase` (the base sets the schema), import the module before the `StateStore` is
created (or call `db.create_all(store.engine)` afterwards; it is idempotent), and open sessions on `store.engine`,
which carries the schema mapping. The cache's own tables are in `runtime/cache_tables/` (next section).

### Persistent cache (`runtime/cache/`, `runtime/cache_tables/`)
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
| `ledger` | `id` (`key` unique) | `at`, `kind` (PURCHASE / SELL / SHIP_PURCHASE / CONTRACT), `amount` (+ earned, - spent), `ship`, `good`, `units`, `waypoint`, `actor_id` / `actor_kind` (the top-level actor holding the ship) |
| `price_history` | (`market`, `good`, `at`) | `system`, `purchase_price`, `sell_price`, `trade_volume`, `supply`, `activity`: one point per good of every priced market read (history, like the ledger: not rebuildable); `CacheReader.price_history`, HQ `/price-history` |
| `trade_records` | (`waypoint`, `at`, `agent`, `ship`, `good`, `type`) | `system`, `units`, `price_per_unit`, `total_price`: every agent's transactions that market and shipyard reads listed (history, not rebuildable); `CacheReader.trade_records`, HQ `/trade-records` |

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

**The ledger** (`runtime/ledger.py`, `ledger` table): write-back turns every action response that moves credits into
entries (`ledger_entries(ship, response, holder)`, pure): a market transaction (purchase, refuel or sale:
`totalPrice`), a ship purchase (`price`), and a contract payment (accept and fulfill responses, which carry the agent:
`onAccepted`, or `onFulfilled` once fulfilled). Each records the ship and the top-level actor it counts for: the root
of the ship's lease holders (so a pool's copy counts for the pool and a supplier's ship for its contract plan), or,
for a movement without a ship (contract payments, ship purchases), the root of the actor whose step made it
(`runtime.actor.current_actor`, a ContextVar each runner sets).
`SqlFetchCache.note_ledger` skips an entry whose `key` is known (the transaction's time, ship, type, good, units and
the agent's credits after it), so a replayed write-back records nothing twice; a crash after a request and before its
write-back can lose an entry, never duplicate one. `CacheReader.ledger(since, limit)` lists entries newest first;
`earnings(since)` sums them (`Earnings`: `total` and `by_ship` / `by_actor` / `by_kind` `Bucket`s of earned, spent,
net). Unlike the rest of the cache it is history, not rebuildable from the API: deleting `state.cache.db` loses it.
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
  action that changes membership in a way that cannot be applied to the snapshot. A purchase adds the ship to it
  instead (`note_bought`), as does a fleet read that was in flight when the ship was bought; a scrap takes the ship
  out (`forget_ship`), and a fleet read in flight during it drops its snapshot.
- **Time.** Every ship the reader serves is as of now (`runtime/cache/present.py`): a flight whose arrival passed
  (plus `StepContext.wait_margin`) reads IN_ORBIT and an expired cooldown 0 seconds; the stored row is unchanged.
  `StepContext` binds the clock; a reader without one serves rows as stored.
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

### Control: pause, resume, cancel (`runtime/supervisor/`, `runtime/actor/`)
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

### Events (`runtime/events/`)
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

### Control seam (`runtime/control/`)
`DispatcherControl` is the dispatcher's public control API. Front ends such as the HTTP headquarters app hold a
reference to the `Dispatcher` instance and call it; the dispatcher never knows about them. Commands are pydantic models
with a `type` discriminator, parsed with `parse_command(json)`: `StartActor(state={...kind...})` (`start`),
`PauseActor(actor_id)` (`pause`), `ResumeActor(actor_id)` (`resume`), `CancelActor(actor_id)` (`cancel`), and the
operation, rule and ship commands below. `execute(command)` returns `CommandResult(ok, actor_id, error, actor_ids,
state)`: `actor_ids` lists every actor changed (the spawned tree for pause/resume/cancel), `state` is the actor's JSON
after the command. Expected failures are `ok=False` with `error`, never raised: unknown kind or actor, invalid state,
duplicate `actor_id`, LeaseConflict, already finished, unknown job kind in a rule. `error_kind` classifies them
(`ErrorKind`: `not_found`, `conflict`, `invalid`, `unavailable` = dispatcher not started, `unsupported`); start checks
raise `control.Conflict` for a clash with what exists (vs. ValueError for an invalid request). Reads: `actors()` (live states of
running and paused top-level actors), `actor(id)` (live or stored, finished included), `leases()` (persisted leases
joined with the cache's ship: `resource, ship, actor_id, actor_kind, actor_paused, ship_data, ship_fetched_at`),
the operation, fleet and rule views (`operations()`, `fleet_ships()`, `rules()`, `automation()`, ...); and `rescan()`.
`SupervisorControl` implements the actor commands over a bare Supervisor (the others answer ok=False,
`unsupported`);
`Dispatcher` extends it.

**Operation, rule and ship commands** (`runtime/control/{operations,automation,allocation,extraction,buying}.py`,
implemented by the `Dispatcher` in `actors/dispatcher/` over `MembersControl`, with the dispatcher's last scan as the
fleet; design: `docs/design/operations.md`): `StartOperation` (a kind by its roles, `{buy}` entries, `replace`),
`AddMembers` (ships and/or `buy` entries), `RemoveMembers`, `MoveMembers` (to another operation or another site; any
kind, through its members protocol), `StopOperation`, `UpdateOperation` (title, labels, live params, target);
`AddRule`, `UpdateRule`, `DeleteRule`, `OrderRules`, `SetAutomation`; `HoldShips` / `ReleaseShips`;
`SetExtractionSale`, `RemoveExtractionSite`; `BuyShipsOrder`. `CommandResult.ships` lists the ships acted on,
`finishing` the removed ships whose copy is still finishing its task. Errors map to kinds: an unknown ship or
operation is `not_found`; a ship leased elsewhere, already a member or not one, too many to remove, or an operation
not running is `conflict`; unmet prerequisites, a bad rule, param or job kind, or a job that declines the ship is
`invalid`.

- **Replace** (`StartOperation(replace=true)`, `actors/dispatcher/{start,replaceable}.py`): takes a busy ship into
  a new operation in one command. Only a top-level actor commanding just this ship (a station, stay, scout probe of
  the scout job, contract plan or trade run of its own) is stopped, the ships held meanwhile; a ship in a pool, an
  extraction, ScoutMarkets, an order, on loan, being handed over, or held by an actor of several ships is refused
  (`conflict`, `NotReplaceable`, naming the request to use instead).
- **Holds keep automation out of manual moves.** Ships a command takes out of an operation are put on the
  dispatcher's `held` list (unless `release`), so it never assigns them while they move or wait for a decision;
  joining an operation lifts the hold, `release_ships` gives them back. Editing a rule clears no hold. A move checks
  the target first, so a refused move changes nothing.
- **Waiting.** A removal returns once cancelled copies have stopped (one step); with `finish_task`, copies in their
  task keep the ship until it ends (`finishing`), held. A move whose ships are still finishing completes in the
  background: the ships are out of the source at once, and join the target when their copies end; the
  `dispatcher.ships_moved` or `dispatcher.allocation_failed` event reports how it went. Such a pending move is not
  persisted: after a restart the ships are simply held, out of both operations.
- **Views for deciding** (`GET /fleet/ships`, `/operations/{id}/ships`): each ship's state (idle, working, incoming,
  held) with the operation and role holding it, its location and the requests that fit it. Earnings per ship and per
  job or pool come from the ledger (Persistent cache, "The ledger").

### Dispatcher (`actors/dispatcher/`, `actors/jobs/`)
Two parts. **`DispatcherActor`** (`DispatcherState`, kind `dispatcher`) is a persistent top-level actor, so its
policy and assignments survive restarts and its API use follows the actor rules: SCAN (`Call(FetchShipsState(max_age=...))`,
a cached list up to `policy.fleet_max_age_seconds` old (default an hour): action responses are written back into it,
ended flights are served as arrived, a purchase adds its ship to it and a scrap takes its ship out) -> PLAN (settle finished jobs; choose one idle ship and build its job, kept as `pending`) -> START (start it as
an ordinary top-level actor with `supervisor.add`, unless its row already exists) -> PLAN ... When nothing is left it
parks in SCAN with `awaiting_nudge`, and `busy_until` at the next of: `policy.rescan_seconds`, the end of a ship's
failure backoff, a retry after a failed scan (60 s). **`Dispatcher`** is the plain object a front end holds:
`await dispatcher.start()` resumes every stored actor, then finds the stored dispatcher actor or starts one with the
initial policy; it nudges the actor whenever an actor that held a lease finishes, and on every rule or automation edit (applied with
`Supervisor.update`, saved, then a rescan). No busy polling.

- **Idle ship**: no lease held on it (paused actors keep theirs, manual jobs count), not matched by a `hold` rule, not
  `held`, not backing off. Busy-ness always comes from the leases, never from the dispatcher's own record, and START is
  idempotent, so a crash can neither double-assign a ship nor start a job twice (crash-replay tested).
- **Policy** (`DispatcherPolicy`): `enabled`, `rules` (`Rule`: `match`, `do` = `join` / `start` / `hold`, `limits`; tried in order, empty filters
  match all; the first rule that does not decline wins), `rescan_seconds`
  (default 600; None: events only), `fleet_max_age_seconds` (default 3600; 0: every scan reads the API). A stored
  policy keeps its own value: change it with `PATCH /automation {"fleet_max_age_seconds": 3600}`. A change made
  outside HQ (manual API calls) is seen up to that much later, or at once after `POST /automation/rescan`.
- **Outcomes**: DONE clears a ship's failure count; FAILED backs it off (1, 2, 4 ... 60 min); CANCELLED puts the ship on
  `held` (not reassigned) until a `release_ships`, so cancelling a dispatcher job really stops
  the ship. `held` also takes ships out of operations by command and `hold_ships` (Control seam).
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
  `station` (TravelTo `params.waypoint` unless there; with `params.then`, a `Station` actor, kind `station`,
  `actors/station.py`: the trip as a sub-actor, then the ship handed over as a bought ship's `then` says, by the same
  handover machinery: a job or a hold, never idle; `then` is checked before it starts); `contract`, `trade`, `scout`, `survey`, `buy_ships`, `explore` and
  live with their actors.
- The dispatcher refuses to be cancelled (pause it or set `enabled: false`) and to start a second dispatcher. It does
  not change fleet membership; whatever buys ships should `note_bought` each into the cache's ship list and may call
  `dispatcher.rescan(fresh=False)`.
- **Lending** (`lending.py`): a running top-level actor may ask for ships after a step with `ship_request()` (a
  `ShipRequest`: count, system, minimum cargo; default None). The Dispatcher watches STEP events and lends what fits:
  idle pool ships (their copy ended, or waits for its rerun) first, then ships whose copy is `lendable()` (default
  False; a `TradeState` with nothing aboard), never a pool's last running copy. Each loan is recorded in
  `DispatcherState.loans` (ship -> pool, borrower) before the ship is lent out of its pool
  (`remove_ships(lend=True)`: held, its copy cancelled, kept in the pool's `lent`) and offered with
  `offer_ships(ships)` (a `Supervisor.update` change returning the ships taken); the borrower leases them in its next
  step, and ships it did not take go straight back. A pool does not end while any of its ships is on loan, even if its
  last copy ends meanwhile (seen live: three of four trade shuttles lent, the fourth found no route, the pool ended
  and the loans came back to nothing). When the borrower ends, each lent ship rejoins its pool (`add_ships`), which
  starts a copy on it as on any added ship; if it cannot rejoin (e.g. it no longer meets the prerequisites) the pool
  gives it up (`unlend`) and it is released to the dispatcher; a pool that has ended otherwise (cancelled) just gets
  nothing back. At start, loans whose borrower no longer holds the ship are given back, pools stop waiting for `lent`
  ships no loan holds, and waiting requests are served. Used by `PlanContract`'s `borrow`, `BuildGate` and
  `Extraction`.

### Multi-ship actors (`actors/multi_ship/`)
A **pool** (`MultiShipState`, kind `multi_ship`, `MultiShipActor`) runs one actor `template` (any state with a `ship`
field) once on each ship of a set that can change while it runs. It is created with the template, ship
`prerequisites` (`ShipPrerequisites`: `roles`, `frames`, `mounts` (prefixes), `system`, `min_cargo_capacity`,
`min_fuel_capacity`, `can_survey`; `problems(ShipInfo)` says what is missing) and at least one ship. For each ship it
spawns a **copy** of the template (`build_copy`: a fresh state with the ship filled in and a new actor id; its own
child actor, `Spawn(wait="any")`). A copy runs once and is not repeated or restarted; its ship then stays in the pool,
idle (`outcomes`), until the pool ends. The one exception is a copy that ends DONE **out of work**
(`BaseState.out_of_work()`, default False; a `TradeState` that stopped at PLAN with no paying route, `ran_out`): its
ship waits NO_WORK_RERUN (15 min, `reruns`: ship -> when) and runs a fresh copy again, since prices recover and
scouts keep reading them; meanwhile the ship is idle, so the dispatcher lends it first. Such a pool does not end by
itself while its copies keep finding no work: a person removes or moves its ships (a rerun costs a few cached reads,
and the alternative, ending and releasing the ships, left them idle in the dispatcher with no rule to use them). The
pool ends once every copy has ended, no rerun waits and none of its ships is on loan (`lent`, see the Dispatcher's
Lending) (END phase, after the outcomes are saved): DONE if all of its ships' copies ended DONE, else FAILED. Copies
of removed ships do not count. Cancelling the pool cancels its copies.

A **cyclical pool** (`CyclicalMultiShipState`, kind `multi_ship_cyclical`) only takes a `CyclicalState` template,
so each copy is one cycle of a ship's work. Each ship may have its own **init actor** (`inits`: ship -> actor state,
e.g. a trip from wherever that ship is to where the cycle starts), which its copy runs as the cycle's `init` part with
`prepare=INIT`; ships without one run the template as it is. It is the base for running cyclical actors on several
ships: in the next stage, cyclical pools take the place of single cyclical actors, and telling a cyclical actor to run
again (and how: `prepare`) becomes telling the pool to run a ship's cycle again.

**`MultiShipControl(supervisor, fleet)`** drives pools; `fleet()` returns the fleet as the caller knows it (symbol ->
`ShipInfo`, e.g. the dispatcher's scan):

- `start(template, prerequisites, ships)` / `start_cyclical(template, prerequisites, ships, inits=)` -> actor id;
- `await add_ships(id, "S1" | ["S1", "S2"], inits=)`: the ships join; the pool leases them at once and starts a copy
  on each (`inits` for cyclical pools only);
- `await remove_ships(id, ids, allow_finish_task=False, lend=False)` (with `lend` the ships are lent out: kept in
  `lent` until `add_ships` gives them back or `await unlend(id, ids)` gives them up) and `await remove_ship_count(id, n, allow_finish_task=False)`
  -> the removed ids. By count the pool picks (`removal_order`): idle ships, then the others, newest first. Running
  copies of removed ships are cancelled, except with `allow_finish_task` (cyclical pools only): a copy in the middle of
  its task (`CyclicalState.in_task()`, the cycle's main actor) when its ship is picked finishes the task and its cycle
  ends there (`request_stop`); a copy anywhere else (init, reset, condition) is cancelled. The call returns once every
  removed ship is free, so the caller can hand them to another actor at once; with a task finishing, that can take
  as long as the task. The ship leaves the pool's `ships` (and lease) at once; its finishing copy holds it until then.

Every erroneous call raises an `AllocationError` subclass and changes nothing (all or nothing): `UnknownShip`,
`PrerequisitesNotMet`, `ShipLeased` (another actor holds it), `ShipAlreadyHeld`, `ShipNotHeld`, `NotEnoughShips`,
`NotAPool` (unknown, finished, ending, not running or not a pool), and plain `AllocationError` for duplicate ids, a
bad count, no ships at start, an init for a ship not in the call, `inits` or `allow_finish_task` on a plain pool, or a
template or init without an actor. Each call is one `Supervisor.update` change, applied between two of the pool's
steps, that checks, updates the pool's entry in the `LeaseTable` and the state together, and is saved with the state
(the store writes the lease rows in the same transaction); changes apply one at a time, so concurrent calls never
pick the same ship. Adding nudges the pool (it waits with `awaiting_nudge` as well as on its copies). A removed
ship's copy is released with a change of its own (`release_copy`), applied between two of the copy's steps, so the
choice between finishing and cancelling is made at one point.

The pool claims every ship it holds, so its copies hold them on loan. Crash safety of removal: the released copy's id
waits in `dropped` (with its `allow_finish_task`) until the pool sees it end; a pool reloaded after a crash releases
what is still there again in `reconcile`, and starts copies for ships added just before the crash (crash-replay
tested, plain and cyclical with a personal init).

This is the mechanism for moving ships between actors at run time. A person decides the moves today, through the
dispatcher's member commands and HQ's `/operations/{id}/ships*` routes (Control seam); no allocator
decides them yet (see Roadmap, Ship allocation).

### Contracts and suppliers (`actors/contract_plan/`, `contract/`, `supply/`, `multi_step/`, `deliver/`, `mining/`)
A contract is worked in three layers: a **planner** decides where each good comes from, a **consumer** decides how
much flows from each source, and **suppliers** move a good from its source to the contract.

- **Suppliers** (`SupplierState`, `actors/supply/`): "get the good to waypoint X, then do Y with it". A supplier
  moves one `good` in one batch of at most `units` (its cap), and ends the line with its `dropoff` (Y), a
  `DropOffState` it `Call`s with the ship that holds the good. While it runs it reports `pipeline`: units acquired or
  still to acquire and not yet dropped off (it errs high). `cut_supply(units)` (a `Supervisor.update` change) lowers
  a running batch's cap at once: acquisition stops there, what is aboard still goes on. `ships()` and
  `capacity(holds)` tell the consumer which ships a batch commands and how much it can carry. A finished batch
  reports `acquired`, `dropped` and `left` (still aboard).
  Every actor a supplier runs for a ship is a **CyclicalActor** (below): one cycle per batch, the drop-off (Y)
  appended to the task of the ships that carry the good to the end of the line with a **SequenceActor**. The
  consumer sets `prepare` (INIT on a supplier's first batch, else RESET; TERMINATE for the wind-down batch, which
  runs only each ship's `terminate` part), which the supplier passes on.
  - `DirectTradeSupplier` (kind `direct_trade_supply`): one ship, one cyclical actor whose task is
    `SequenceActor([BuyGood at market, drop-off])`.
  - `MultiStepSupplier` (kind `multi_step_supply`, `actors/multi_step/`): `steps`, a list of lists of
    `CyclicalState` templates (one per ship), and `meet` (where step i hands over to step i + 1; by default where
    the first step acquires). A first-step template's task holds its acquisition (any `AcquireState`: mining in
    practice, but not only). The supplier fills in each leg: the task becomes `SequenceActor([...template task,
    end])` where the end is an `OfferState` (stand by at the meeting point until emptied or released) or, for the
    last step, the drop-off; a later step's start condition is a `ReceiveState` (stand by at the meeting point until
    the hold is full, or released once every giver has finished). **The supplier does every hand-over**: a leg that
    is ready (at the meeting point, in orbit, waiting) nudges it; it pairs a ready giver holding the good with the
    ready receiver with the most room, transfers (one per step), and writes both holds into the legs
    (`Supervisor.update`). Legs never transfer between themselves. A later-step leg that finished its task while the
    step before still runs is restarted (RESET), so a hauler comes back for more; offers still waiting once every
    receiver is done for good are released (the rest stays aboard: `left`). The supplier splits its cap over the
    first step by hold size and spawns every leg at once (`wait="any"`, also woken by nudges). It holds every ship's
    lease and lends it to the legs; it only transfers between legs that are waiting, which make no request then.
- **CyclicalActor** (kind `cyclical`, `actors/cyclical/`): one cycle of one ship's work, then it ends; its parent
  starts a new one for the next cycle. Parts, each an actor template or None (skipped): `init`, `reset`,
  `terminate`, `start` (a `ConditionState`: DONE with `fulfilled`; None means true at once) and `task`. The
  `prepare` flag (`Prepare`: INIT, RESET by default, TERMINATE) picks what runs first: `init` or `reset`, then the
  condition, then the task; TERMINATE runs `terminate` instead and ends there. `init` gets the ship to where a
  cycle begins, `reset` brings it back to square one before every later cycle, and `terminate` winds it down when
  no more work will come (it need not get back to square one: sell what is left, wait somewhere useful for the next
  lease). An unfulfilled condition (or `request_stop`) ends the cycle without the task. Finished parts are kept in
  `results`. The parts are chosen where the cyclical actor is built, never in the base class: where the task is an
  intra-system trip from A, `init` is a trip to A and `reset` the trip back to A (`build_suppliers`: the market or
  the asteroid), and the suppliers' `terminate` is `SellCargo`.
- **SellCargo** (kind `sell_cargo`, `actors/sell/`): sells everything aboard but `keep` (FUEL), each good at the
  market the cache knows pays best (else one known to trade it, imports first); goods with no known buyer, or that
  the market turns out not to trade, stay aboard (`kept`). Market by market: travel and dock, read the market fresh,
  sell in `tradeVolume` lots.
- **SequenceActor** (`actors/sequence.py`): `SequenceBase` runs steps one after the other as sub-actors of one
  tree (so a ship's lease passes from step to step), with hooks to build each step from what the earlier ones learnt
  (`build_step`, `step_done`), to handle a failed step (`step_failed`, default: fail) and to wait before a step
  (`before_step`). `SequenceState` (kind `sequence`) is the plain one over a list of actor templates; `TravelTo` is
  one whose steps are its route's hops. Composite actors expose their parts through `BaseState.pending_parts()` and
  `done_parts()`, which the generic helpers of `runtime/parts.py` use (`for_each_part`, `apply_to_parts`,
  `result_nodes`, `history`), so neither actor knows the other.
- **Drop-offs** (`DropOffState`): `ship`, `good`, `max_units`; report `dropped` and the hold. `DeliverContract`
  (kind `contract_deliver`, `actors/deliver/`) reads the ship and the contract, travels to the term's destination
  (docked) and delivers `min(held, still needed, cap)`; it claims only the ship (the consumer holds the contract, and
  several drop-offs deliver side by side). The `deliver` job runs it for an idle ship. Storage and sales are future Ys.
- **Acquisitions** (`AcquireState`: `ship`, `good`, `at`, `units` more to get; report `held`, `gained`, the ship):
  `BuyGood` (kind `acquire_buy`: travel, read the market fresh, buy in `tradeVolume` lots; with a price limit it
  re-reads the price before every lot and takes turns at the market, holding its `trade_lease` while it buys, so
  ships arriving together never buy on one stale price: `actors/supply/turns.py`) and `MineGood` (kind
  `acquire_mine`, `actors/mining/`: travel, orbit, jettison other yields, survey when it can and no cached survey
  has the good, extract with the best cached survey; DONE at `units` gained or a full hold). Both fix `start_held` at
  their first read and decide from the hold, so lowering `units` while they run stops them.
- **The consumer** (`FulfillContract`, kind `contract`, `actors/contract/`): `ContractState(contract_id,
  suppliers)` for an accepted contract. It reads every ship once (holds), then plans in rounds: take the running
  batches' pipelines, read the contract fresh, and per good `uncovered = still needed - pipelines`. Positive: shared
  over the idle suppliers of the good (no ship in a running batch; a ship may serve several suppliers, one batch at a
  time; lately failed suppliers last), each batch capped by its capacity, spawned with `units`, `holds` and a
  `DeliverContractState` drop-off. Negative: the running batches are cut, latest first. It plans again when a batch
  finishes or after `poll`, and fulfills once nothing is needed and nothing runs. Pipelines are taken before the
  contract is read, so a delivery in between counts twice: the plan acquires too little rather than too much, and
  catches up the next round. A supplier is given up after `max_failures` failed batches in a row without a delivery;
  a good with every supplier given up fails the contract (ContractError). Once fulfilled it winds down: one batch per
  supplier that ran (each ship once) with `prepare` TERMINATE, so every supplier ship runs its `terminate` part.
  `stop_contract` (a `Supervisor.update` change, also for a tree holding the contract) gets there early: nothing new
  is sent, running batches are cut to what they have, then the wind-down; DONE, fulfilled only if all was delivered.
  **Price impact** (`actors/contract/impact.py`): a supplier with a `price_limit()` (a DirectTradeSupplier whose
  BuyGood has `max_unit_price` or `stop_above`) buys at one market and stops above that price, and every lot we buy
  lifts it. So per market and good a round sends at most `units_under(price, limit, step, volume)` units
  (`actors/supply/impact.py`): the price is the cache's last one there (at most 1 h old), lifted by our own last lot
  if that is what it shows (`price_now`: a purchase records the price it paid, not the one it left); the step is the
  largest our own purchases there showed in the last 6 h (`observed_step`), at least 5 %; less the pipelines of the
  running batches there (`sampled_at`). Limited buyers get those units over as few of them as can carry them (they
  buy in turns there anyway, `trade_lease`). Without a recent price one batch goes first and reads it. Units held
  back wait (`waiting` says why) and are planned again every `poll` while the price recovers; a round with nothing
  running and something waiting polls instead of failing. A soft limit (`soft_limit()`: a DirectTradeSupplier with
  only `pace_above`, the contract plan's default; its BuyGood is `paced`: it takes turns and re-reads per lot but never
  stops on price) holds no units back: the good gets every batch it needs in each round, at full speed whatever the
  price, spread over as few ships as can carry it (hold-sized batches). Live, a 2 % margin IRON contract under a hard limit sat docked 3+
  hours once the price climbed past it; the contract pipeline (about 300k/h) is worth far more than one contract's
  loss, so accepted contracts now never stall on price. Checked live (before this cap): three shuttles sent
  together after FAB_MATS (28 a lot, about +10 % a lot) under a price limit; the third arrived to a price above it.
- **The planner** (`PlanContract`, kind `contract_plan`): `ContractPlanState(ship, contract_id=None, negotiate=True,
  max_unit_price=None, price_max_age=1h, buyers=[], extraction="auto", burn=True,
  time_value=20.0)` picks
  the contract
  (the given one, else the first usable one, accepted first, else negotiates at the ship's waypoint), reads the
  waypoints and every market (`STATIC_MAX_AGE`), finds a source per good *before accepting*, accepts, and `Call`s
  FulfillContract. A sold good gets a seller (the cheapest known recent price, from the reads and
  `CacheReader.cheapest`, else the shortest trip, exports first) and one DirectTradeSupplier per buying ship (the ship
  and `buyers`). Its buyers are paced by the contract's payment per unit (`limits.py`, `unit_limits`: the good's
  known price at its seller x (onAccepted + onFulfilled) / the known cost of every bought unit the contract
  requires, the factor at least 1) as a soft `pace_above`: FulfillContract sizes batches by it, but buyers never stop
  on price (above). Without a known price for every bought good there is no limit; an explicit `max_unit_price`
  replaces it as the one, hard, limit: batches are sized by it, and a buyer that bought nothing under it fails (live,
  the minimum of both had kept a 330 limit stuck at the 276 known price). Before accepting
  the plan records `expected_margin` (`margin.py`: the payment less every unit still needed at its seller's known
  price, a good with no seller free, and one CRUISE round trip of fuel per hold at DEFAULT_FUEL_PRICE; None when a price is
  unknown) and accepts even when it is negative (`accepted_at_loss`): the API has no way to decline an offer, and
  negotiating is refused (4511) while any contract is unfulfilled, so the plan never waits or polls for a better
  one. Both show on HQ `/actors/{id}`. A good no market sells needs a running extraction operation that yields it
  (else the plan fails before accepting).
  **Sourcing** (`sourcing.py`, `candidates.py`, `divert.py`; the contract no longer mines with ships of its own, the
  former `mine_contract` job and the `miner`/`hauler` roles are gone). Once, before borrowing and accepting, a pure
  rule decides per good: the buy-only plan costs units x the cheapest known price (+ the antimatter of a round trip's
  jumps, both ways, per round when the seller is in another system) and takes rounds (units over the holds of the
  plan's ship, its buyers and `borrow`) x the round trip; a running extraction operation of the system that yields the
  good (its measured yield rates x the good's share of the site, from surveys, else the goods seen, else the gases)
  is used only if its opportunity cost, max(its normal profit per second x units / the good's rate, units x the good's
  net value per unit), plus 2-way jump antimatter per trip for a far site, is below the cost of buying the same
  units; it supplies at most rate x (window - lead) units, the window being 2 x the buy-only time (at least 10 min),
  the lead the first load's fill time plus its haul; the cheapest operations first; the rest is bought at once. No
  known price: extraction only. `never`: buy only. The decision (`Sourcing`: per good choices with units, seconds and
  opportunity cost, units to buy, the numbers compared, why) is on the plan state and HQ `/operations/{id}` `params`.
  After accepting, with operations chosen, the plan waits in DIVERT (at most 60 s) while the dispatcher puts
  `diversion_request()` to each (`Supervisor.update` of `claim_diversion`, idempotent, like `ship_request` /
  `offer_ships`) and tells the plan (`diversions_granted`). The operation (`actors/extraction/diversion.py`) carries
  the good itself: a leg built while units are open (and a transport waiting for its load, patched in place) delivers
  the good (a DeliverContract before the sale: transports; extractors at a site selling here / best) up to the units
  reserved for the leg, sells the rest as usual, never jettisons the good; delivered units are learned from the
  finished leg. The claim lapses at the window's end, or when the plan ends (the operation checks its holder every
  step), and the plan releases it after the haul. FulfillContract samples what the operations still owe as pipeline
  (so it neither over-buys nor stops while they carry), and buys what is still missing once a claim has lapsed.
  A buyer may leave the running haul (`remove_members`): idle, it is `gone` at once; buying, it is `leaving`: its
  batch finishes (what it holds is delivered), no new batch, then it is `gone` and its lease released; no wind-down
  batch for it.
  `burn` and `time_value` are the contract's travel settings: `build_suppliers` puts them into every part it builds
  (init/reset trips, SellCargo) and into the suppliers (`SupplierState.burn`/`time_value`: BuyGood, the
  stand-bys), and the plan into FulfillContract (`ContractState`: the DeliverContract drop-offs); each turns them into
  `TravelState.allow_burn` and `TravelState.time_value`. `time_value` defaults to `CONTRACT_TIME_VALUE`, 20 credits/s
  (72k/h, about what a contract hauler earned live): a documented constant, not an estimate from the contract's
  reward over its duration (not known when the trips are built). At 20/s routes are nearly the fastest; it keeps BURN
  off only where it saves too little time for its fuel. None: by time, the fastest route.
- **Crash safety.** Every actor decides from what it last read (cargo, the contract's `unitsFulfilled`, the other
  ships), never from counts of what it did; reconcile sends an actor back to a fresh read after a mutating request
  (purchase, extract, transfer, deliver, accept, fulfill, ...), so a request applied unseen shows as cargo or progress
  and is not repeated. Batches and legs are saved with their parent when spawned; the supplier's releases and the
  holds it writes after a transfer are `Supervisor.update` changes awaited before its step commits. A transfer lost
  to a crash or a failure makes both legs read their ships again; a reloaded leg reads its ship and nudges again, and
  a reloaded supplier looks at once. Every actor has a crash-replay test.
- **Jobs.** `contract` (params `contract_id`, `negotiate`, `max_unit_price`, `buyers`, `extraction`, `borrow` (default 3: pool ships it may borrow as extra buyers, see Dispatcher lending), `burn`
  (default true), `time_value` (default 20 credits/s; null: the fastest route)) declines ships without a hold. A contract that fails as infeasible (any `ContractError`) is remembered in process
  memory for `INFEASIBLE_COOLDOWN` (1 h, `recently_infeasible()`), and the job declines meanwhile.
- **Not yet:** selling or storing what is left aboard (`left`), a storage drop-off between mining and contracts,
  selling jettisoned ores, several asteroids, moving miners off an exhausted asteroid; the earlier `MineContract`
  sell mode (mine and sell at a market) is gone until a "sell" drop-off exists.

- **Checked live** with the earlier single-ship FulfillContract (before suppliers; X1-DG43, 43 IRON_ORE to H54,
  command ship with a 40-unit hold): the contract was picked from the
  list, 27 markets read, accepted (+1,447), IRON_ORE bought at the exchange B7 (52/unit, `tradeVolume` 180, so
  40 units in one purchase), delivered 40, a second round trip bought and delivered the last 3, fulfilled (+7,082).
  Spent 2,236 on goods and about 800 on fuel; net +5,501 credits, 84 requests for the resumed part plus ~50 before.
  The process was killed mid-flight to H54 with 40 units aboard; `resume_all()` resumed the stored tree, the hop
  reconciled (one GET of the ship), docked, delivered the 40 once and carried on: no repeated purchase or delivery.
  All response bodies validated against the models. The burst of market reads drew two 429s, which the scheduler
  absorbed (paused and retried; a 429 is never applied, so retrying the navigate was safe).

### Trade routes: `TradeRoute` (`actors/trade/`)
`TradeState(ship, min_profit=500, price_max_age=1h, rounds=1, burn=True)` buys a good where it is cheap and
sells it where it pays more, inside the ship's system, from known prices. It claims the ship.
- **Planner** (`plan_trades`, pure, unit tested): every (good, buy market, sell market) from the known quotes seen
  within `price_max_age`: the cache's (`CacheReader.system_prices`, filled by scouts and by every fresh market read)
  merged with the actor's own reads (`quotes`, newest per market and good; a caller without a cache may seed it).
  **Our own price impact** (`impact.py`): each quote is then moved by `price_step` per `tradeVolume` of units we
  traded there since it was read (the ledger: purchases up, sales down, both prices together) and of units the other
  running trade actors' plans will still buy or sell there (`Supervisor.running()`, walking called sub-actors). A read
  newer than our trades wins. Without it, pool copies planning from the same cache herded onto one route (live: four
  shuttles on FOOD, the last two at +493 and -3,335 against +11,135 for the first).
  Bought only where the good is an EXPORT or EXCHANGE (imports are not sold to us, as for contracts); sold anywhere it
  is listed. Units: at most the free hold, at most `max_batches` (3) transactions of `tradeVolume` per side, and what
  the credits buy after fuel. **Price drift** is modelled conservatively: each transaction of
  `tradeVolume` units moves the price by `price_step` (5%) against us (purchase up, sale down), and units are added
  only while the next one still earns something (`trade_units`). Flights: the direct flights ship -> buy -> sell
  (routing/ formulas), each in CRUISE or, with `burn` (default on), in BURN where a BURN hop fits the tank; of the
  mode pairs the one with the best profit per hour wins (`TradePlan.modes`; refuel stops are not priced). Fuel: what
  they burn at the cheapest known FUEL price (default 100 per market unit; `TradePlan.fuel_price`); the trip
  back is not counted (the next round starts there). Time: those two flights plus `ROUND_OVERHEAD_SECONDS` (5 s:
  measured live, each stop adds 1-3 s to the flight formula; it was 60 s, which made short routes look up to 40%
  slower than they are). Ranked by profit per hour, then profit; only routes with `profit >= min_profit` count.
  Each finished round appends a `RoundRecord` to the state's `history` (the latest 20): the plan's units, gross
  (revenue - cost) and seconds next to what the round sold, earned and took, to measure the planner's error live.
- **No route:** the actor finishes **DONE** with `reason` set (not a failure: nothing is wrong, there is just nothing
  worth doing). The `trade` job's factory declines in the same case from the cache, so the dispatcher does not start a
  job that ends at once; a run that ends without trading is also remembered for `NO_TRADE_COOLDOWN` (30 min,
  `recently_idle(ship)`, process memory) and the factory declines that ship meanwhile, which covers the case where the
  cache looked better than the fresh reads (a stale cached price).
- **Phases:** SHIP (fresh) -> waypoints (STATIC_MAX_AGE) -> CREDITS (fresh) -> PLAN (no API call) ->
  `Call(TravelState(buy market, dock=True))` (with `burn`: `allow_burn` and `time_value` = the plan's profit per
  second, floored at 0, at the plan's fuel price, so the router makes the choice the plan priced) -> MARKET (fresh) -> re-check: with the fresh purchase price (the first
  trip is sunk) the round must still clear `min_profit`, else, if nothing is bought yet, the plan is dropped and PLAN
  runs again from here with the fresh price known (at most `MAX_REPLANS` = 3 per round, then DONE) -> CREDITS (fresh)
  -> BUY `min(tradeVolume, target - held, free hold, credits // price)` per step until the target is held,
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
- **The `trade` job** (params `min_profit`, `price_max_age` in seconds, `rounds`, `burn` (default
  true: time-valued, so it only burns where it pays), `cross_system` (default false: also the systems our gate links,
  see Jumping between systems), `jump_cooldown`; `wants_context`):
  declines ships without a hold or with a full one, without a cache, when the cache knows no route that clears
  `min_profit` (cached prices within `price_max_age`, cached waypoint coordinates, the cached agent's credits; the
  cached ship's speed or 30), and during the ship's no-trade cooldown.
- **Checked live** (X1-DG43, read-only): with the command ship docked at H54 and the satellite at H55, a fresh read of
  all 27 markets (34 requests) showed prices only at those two waypoints, and no good bought at one sells for more at
  the other: the planner found no route, so nothing was traded. Trading there needs scouted prices: the agent has one
  probe, and `ScoutMarkets` (below) with more probes would keep the candidate markets' prices within `price_max_age`.

### Prospecting other systems: `ProspectSystems` (`actors/prospect/`)
Stage 1 of trading beyond the home system (stage 0 is the price history, to measure how markets recover).
`ProspectState(system)` needs no ship: it reads the system's waypoints (its JUMP_GATE), the gate's connections
(`FetchJumpGate`, cached in `jump_gates`), what the gate still needs if it is under construction
(`FetchConstruction`, never cached: other agents supply it too; kept on the state), then each connected system's
waypoints (its gate's status in `neighbour_gates`) and every one of its markets. Listings need no ship there, prices
do. Static reads accept cached answers up to STATIC_MAX_AGE, so a rerun costs one request.
`system_prospects(reader, home, now, ship)` guesses each system's best trade routes from its listings alone, priced
at the median price we know for each good under that listing (`typical_prices`), run through `plan_trades` for a
ship of the given speed, hold and tank. It ranks systems against each other and against the home system priced the
same way; it is not a rate (real prices vary by market, supply and our own trading). HQ: `GET
/systems/{system}/prospects`. A jump needs both gates complete, orbit at the gate, and buys one ANTIMATTER from the
gate's market (about 5,000 credits live), with a reactor cooldown: see Jumping between systems below.

### Opportunities across known systems (`actors/prospect/opportunities/`)
The live operator kept answering "any business opportunities?" with SQL over the cache; these read-only views do it
with the planners the actors use, from real cached prices (no API call). `Prospecting(reader, now, ...)` shares the
assumptions: the trade ship is our fleet's most common trader (hold >= 20, a tank, no extractor mounts), else a
light shuttle; prices within `max_age`; `cooldown` per jump. Trade (`trade_prospects`): one `plan_routes` (score.py,
the same `plan_trades` call `prospect` makes) over every known system's quotes, moved by our ledger trades and the
running trade actors' plans (trade/impact.py), with every built link of every cached gate (`known_links`) plus paths
of up to `max_jumps` jumps (`multi_jump_links`: a system has one gate, so the jumps follow one another; ANTIMATTER
and cooldowns summed): intra and inter routes in one ranking, net of the jumps. The trade job itself still jumps
once (`cross_system`). Extraction (`extraction_prospects`): `rank_sites` and `with_earnings` per system and mode,
with the spot markets within SELL_HERE_DISTANCE (`nearby_markets`), their prices and trade volumes, a drone's
credits per hour hauled and sold on the spot (`sale_values`), its rate measured by our running extraction there
(`measured_rates`) else from our drone's mounts else the defaults, and the nearest seller of a mining or siphon
drone (payback hours). Ships (`ship_prospects`): each type's price per yard against the median, outliers beyond
OUTLIER_FACTOR (3). `all()` ranks rates first, then ship price spreads by saving. HQ: `GET /prospects`,
`/prospects/trade`, `/prospects/extraction`, `/prospects/ships`; each estimate carries the age of its oldest price.
Not modelled: our price impact on a spot market, and the trip to a route's buy market.

### Jumping between systems (`actors/jump/`, `actors/travel/journey.py`)
Our gate (X1-AN9-I59) is built, so ships can leave the home system. The client call is `Fleet.jump(ship,
waypoint)`: `POST /my/ships/{ship}/jump {waypointSymbol}`, response `nav`, `cooldown`, `transaction` (a
MarketTransaction: one ANTIMATTER bought at the origin gate) and `agent` (`JumpResponse`, checked against the spec).
The ship must orbit a built gate, the destination must be a built gate it connects to, and the jump starts a reactor
cooldown (no second jump or extraction before it ends). Write-back: `note_response` stores nav (the cached ship's
system changes), cooldown and credits; the ledger records the ANTIMATTER as kind **JUMP** (`runtime/ledger.py`), so
earnings show it and trade impact ignores it.
- **JumpTo** (`JumpState(ship, gate)`, kind `jump`): read the ship fresh; at `gate` already -> DONE (a jump whose
  response was lost is never repeated); in transit -> wait for the landing; a cooldown -> `busy_until` its expiration;
  docked -> ORBIT; then JUMP. Reconcile after ORBIT or JUMP goes back to SHIP. `antimatter` and `cooldown_until`
  record the jump.
- **Journey** (`JourneyState(ship, dest, dock, trip)`, kind `journey`): reads the ship's system's waypoints (its
  JUMP_GATE) and the gate's connections (STATIC_MAX_AGE), picks the connection into `dest`'s system and runs three
  legs as a `SequenceBase`: TravelTo our gate (left in orbit), JumpTo, TravelTo `dest`. Both TravelTo legs take the
  `trip` options (escape reserve, BURN, time value, cargo fuel), so each system's fuel rules hold, and the last leg
  reads the new system's waypoints and markets through the fetch actors. **TravelTo** starts a Journey when `dest` is
  in another system and `allow_jump` is set (default False: NoRouteError, as before), so every actor that travels with
  TravelTo can cross by passing it: TradeRoute (`cross_system`), BuyShips (`allow_jump`), the `station` job (`jump`).
  One jump only: routes through a third system are not planned (NoRouteError).
- **Costs** (`links.py`, `view.py`): `JumpLink(origin, dest, antimatter, cooldown)`; `gate_view(reader, system)` is
  the cached gate, whether it is built (a cached complete construction read wins over an older waypoint list that still
  says under construction) and each connection with its jump price both ways: the cached ANTIMATTER price at the
  origin gate, else `DEFAULT_ANTIMATTER_PRICE` (5,000; 5,057 seen live at I59). `DEFAULT_JUMP_COOLDOWN` (600 s) is a
  guess: replace it with a live jump's `cooldown.totalSeconds`. `cached_links` gives both directions of each link
  whose gates are both known to be built. HQ: `GET /systems/{system}/jump-gate?cooldown=`.
- **Cross-system trade:** `plan_trades(..., jumps=links)` prices a leg between two systems as the flight to the
  link's gate, the jump (ANTIMATTER credits in `TradePlan.jump_costs`, subtracted from the profit and the budget; the
  cooldown added to `seconds`, so it is valued at the plan's profit per second) and the flight on from the far gate;
  systems without a direct link are not traded between. Without `jumps` (the default) nothing changes. TradeRoute
  with `cross_system` (job param `cross_system`, also `jump_cooldown`) plans over its home system's links (`home`:
  the system first seen) with every linked system's cached prices and coordinates, and its trips pass `allow_jump`.
  A one-off arbitrage run is the same with `rounds: 1`. Prices of the other systems come from the cache only
  (`prospect` reads listings; prices need a ship or a probe there).
- **Buying ships over there:** BuyShips with `allow_jump` (job param `jump`) lets the presence ship jump to a shipyard
  in another system (`shipyard` there; `system` defaults to the shipyard's). Once ships are there, an order with that
  `system` picks one of them and needs no jump. Without `shipyard` and `system` an order goes to the cheapest known
  yard anywhere, jumping as needed (several jumps: TravelTo / Journey / Station `via`, the gates in turn; see
  "Buying ships").
- **FakeServer** (`jumps.py`): 4214 in transit, 4236 not in orbit, 4254 not at a gate, 4256 origin under
  construction, 4255 not connected, 4262 destination under construction, 409/4000 cooldown, 4600 credits; the price is
  the origin gate's ANTIMATTER listing, else `antimatter_price`; `jump_cooldown` (600); `jumps` logs them. Navigating
  into another system answers 4202 and nav shows the ship's own system. Crash-replay tested: JumpTo, TravelTo through
  the gate (with and without the cache), a cross-system TradeRoute, BuyShips at a far shipyard.
- **Open (unchecked live):** the cooldown's length (and whether it depends on distance); whether a jump needs the
  ship in orbit only or also refuses docked ships with 4236 as the fake does; the error codes for a gate under
  construction at either end (4256 / 4262 assumed from the error list) and for too few credits; whether the antimatter
  price rises per jump; whether jumps need fuel (the fake uses none).

### Building the gate: `BuildGate` (`actors/build_gate/`, `actors/construction/`)
Our gate must be finished before any jump. **`SupplyConstruction`** (kind `construction_supply`, a `DropOffState`)
is the construction drop-off, shaped like DeliverContract: read the ship (nothing of the good aboard: DONE), read the
site fresh (`FetchConstruction`), travel there docked, `POST .../construction/supply` min(held, required -
fulfilled, `max_units` target), then look again; reconcile after a supply re-reads both, so a lost supply is not
repeated. The client call is `Systems.supply_construction` (body `shipSymbol`, `tradeSymbol`, `units`; response
`construction` and `cargo`, per the spec). The docked requirement is assumed (as for deliveries; unverified live);
the FakeServer answers 4802 (not at the site), 4244 (not docked), 4800 (not a material), 4801 (more than required),
4219 (not held). Each fresh read and each supply response goes into the cache's `constructions` table
(`CacheReader.construction`, write-back `note_construction`): fetches never take it, HQ shows it at `GET
/systems/{system}/waypoints/{waypoint}/construction`.

**`BuildGate`** (kind `build_gate`; the `gate` job, or `POST /actors` with no ship) is a small consumer like
FulfillContract, over DirectTradeSuppliers built per round (the market may change). Setup: the system's waypoints
(the JUMP_GATE unless `gate` is given), every market's listings (STATIC_MAX_AGE), each ship's hold. Each round: take
the batches' pipelines, read the site, cut excess, and if a material is still uncovered read the credits. The
budget is credits - what running batches may still spend (pipeline x unit
price), at most `max_spend` less `spent` if set. Per material the seller is the cheapest price the cache knows within `price_max_age` (else the market nearest
the gate); the **unit price** is `max_unit_price` (one for all, or per good), capped at the known price x
`PRICE_MARGIN` (1.25), or that alone without a limit. A known price above the limit, or no price and no limit: the
material waits (`waiting` says why) until the cache shows a lower one or the old price ages out. Each idle ship gets
a batch of at most its hold and the budget at that unit price, whose BuyGood has `stop_above` = the unit price: it
re-reads the market before every lot and ends DONE with what it has once the price is above it. A material is
planned only up to `units_under(...)` (`actors/supply/impact.py`, the measured step, as for contracts above) less the
running batches' pipelines, so no ship is sent that would arrive to a price above its limit; the rest waits. So a scarce good
(ADVANCED_CIRCUITRY live: small trade volume, the price climbs as we buy) is bought in rounds, each only while it is
cheap enough, and never beyond the budget. When material is uncovered and affordable but no idle ship is left, it
asks to borrow up to `borrow` (default 3) ships, kept while it runs (`ship_request` / `offer_ships`, Dispatcher
lending); they go back to their pools when it ends. Complete: one TERMINATE batch per ship that ran (SellCargo),
then DONE. A ship with `max_failures` failed batches in a row is left out; with none left and nothing to borrow,
BuildGateError. Every step of a round takes over finished batches (a step that did not would drop them: found by the
crash replay). Purchases reach the ledger under BuildGate. Crash-replay tested (BuildGate with its batches, and the
drop-off), and with the Dispatcher lending pool ships.

### Buying ships: `BuyShips` (`actors/buy_ships/`)
`BuyShipsState(order={"SHIP_MINING_DRONE": 2, "SHIP_LIGHT_HAULER": 2}, ship=None, system=None, max_total_price=None,
fleet_target=False, dock=True, price_max_age=1h)` buys ships. The API sells a ship only while one of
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
- **Cheapest source (the default, user decision 2026-12-09):** with neither `shipyard` nor `system` (`anywhere`), at
  the first listing each type gets the yard with the cheapest cached price (within `source_max_age`, a day) in any
  known system (prospects' `ship_prospects`) that a presence ship can reach: one of ours docked there, else `ship`,
  else the unleased ship with the cheapest trip, within `max_jumps` (3) over the cache's built links (`jump_path`).
  Live, probes cost 21-34k in most systems and 216-237k in X1-DG43, so where one buys matters more than the trip.
  Unpriced yards are never chosen; a type with no priced reachable yard falls back to the system's shipyards (below).
  With `delivery` (off by default) the ranking adds the presence ship's trip and the bought ship's trip to its target
  (`TripMap`: straight CRUISE fuel at the cheapest cached FUEL price, ANTIMATTER per jump, flight and jump cooldowns
  at `time_value`, default 20 credits/s), so a dearer yard next to the target can win. The chosen yard (`yards`) and
  the best three with their breakdown (`sources`) are on the state and in `GET /ships/orders`. A presence trip of
  several jumps is one TravelTo with `via` (the path's gates; the Journey jumps each in turn). A given `shipyard` or
  `system` keeps the old behaviour.
- **Delivery to the target:** each `then` entry's target is `deliver_to`, else a job's `waypoint` / first site, an
  extraction role's `site`, or a pool's system. A ship bought in another system than its target is handed over as a
  `station` job (with `jump` and `via`) to the target, which hands it on to `then` on arrival (a station `then` just
  gets `jump` / `via`); receivers in the yard's system travel themselves, as before.
- **Stationed ships:** where another ship of ours is docked at the chosen shipyard (as last listed; e.g. a probe held
  there by a `Stay` actor, `actors/stay.py`), the actor buys there without travelling and without a presence ship of
  its own (with `ship=None` it then claims only `BUY_SHIPS_LEASE`, never the stationed ship: a purchase sends no
  request for it). A probe kept at each shipyard makes every purchase immediate, so a growing income turns into ships
  without taking a working ship off its job. The `stay` job's `unique` param (it declines while another ship's
  running `stay` keeps that waypoint) lets a policy park one probe per shipyard with one rule per yard.
- **Budget:** a type is skipped (`skipped[type]` = why) when its next ship would cost more than the
  credits (or the budget refuses it), push `spent` above `max_total_price`, or is not sold in the system / at the shipyard; the actor ends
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
- **After each purchase** the ship joins the cache's ship list (`SqlFetchCache.note_bought`, no reload) and
  every running dispatcher actor is nudged (found in `supervisor.snapshot()` by kind), so it rescans and can give the
  new ships jobs at once rather than when the order finishes.
- **The `buy_ships` job** (params `order` = fleet size wanted per type, `system` (none: anywhere), `max_total_price` (per run),
  `jump` (a ship of another system jumps to the shipyard); `wants_context`) uses the idle ship it is offered as the presence ship and builds
  `BuyShipsState(fleet_target=True)`. Restrict the rule to suitable ships (e.g. `frames: ["FRAME_PROBE"]`). It declines
  while any actor holds `BUY_SHIPS_LEASE` (`JobContext.leases`), without a cache or a complete cached ship list (the
  dispatcher's scan writes it), for a ship in another system (unless `jump`), when the cached fleet already has the order (counted
  with the specs of cached priced shipyard reads; a type never seen priced counts as 0, and the actor then recounts at
  the shipyard and ends without buying if satisfied), when no cached shipyard sells a missing type (if the cache knows
  the system's shipyards), and when the cached credits pay for no missing type at its known price.
  So a satisfied or unaffordable order is not restarted in a loop. One-off orders go through `POST /actors` with
  `{"kind": "buy_ships", "order": {...}, ...}`.
- **Buy and hand over** (`then`, `actors/buy_ships/handover.py`, `actors/dispatcher/handover.py`; HQ `POST
  /ships/buy`, command `BuyShipsOrder`, job param `then`). What each ship bought is for: `{"job": kind, "params"}`,
  `{"hold": true}` or `{"actor": id, "role", "site", "mode"}` (a running pool, or an extraction by role); one entry for
  all ships, or a list consumed in purchase order. No window for the dispatcher: the purchase step records the ship
  (with its ShipInfo) and claims its lease in the same commit; while a `then` order runs, `known_fleet()` makes the
  dispatcher skip every ship the order has not listed yet (a purchase whose response was lost is found by the next
  listing and claimed). The Dispatcher serves `ship_handovers()` after each step of the buyer: (1) picks the receiver
  (builds the job, checks the pool or extraction; else held with the reason, e.g. the receiver has ended) and records
  it in `DispatcherState.handovers` with the ship held; (2) the buyer lets go (`hand_over`, its live lease shrinks in
  the same change); (3) delivers (starts the job as an assignment, `AddShips`-like add to the pool, `AddRole` to the
  extraction; held if that fails); (4) tells the buyer (`handed`), then drops the record and emits
  `dispatcher.ship_handed`. At start every record is settled (still leased by the buyer: served again; with its
  receiver: settled; with nobody: delivered again). An order that fails or is cancelled with ships it never let go
  of has them held. The order waits in phase HAND until every ship is handed; without a running Dispatcher nothing
  hands them over. A receiver stored unfinished but not running yet (not resumed after a restart, or stopped by a
  shutdown) is waited for (`actors/dispatcher/waiting.py`; retried on its STARTED event, also for ships on loan
  rejoining a pool): only a finished, unknown or non-receiving actor makes the ship held. `then` is checked before anything is bought (unknown job kind, unknown actor, ended or not taking
  ships, bad role).  The `station` job's `then` uses
  the same hooks (`Station`: `ship_handovers()` once it has arrived; `planned_handovers()` lets a manual assign check
  `then` first).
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
(FakeServer, `StateStore.in_memory()`, FakeClock) and call the app over `httpx.ASGITransport` (`tests/test_hq_*.py`).

| Method and path | What |
|---|---|
| `GET /health` | status, dispatcher actor id, running/paused actor counts by kind, `ApiScheduler.stats()` (+ `recorded`: every request in the database, across restarts), `stalled`: counts of `/actors/stalled` at 20 minutes |
| `GET /actors/stalled?minutes=20` | read-only: stalled actors and idle ships (below the table); check it at every check-in |
| `GET /actors?kind=&paused=` | running top-level actors (paused included), live; `ActorView` = common fields + `state` |
| `POST /actors` | body: a state as JSON (`{"kind": "travel", "ship": ..., "dest": ...}`); StartActor; 201 |
| `GET /actors/{id}` | live state, else stored (finished history too); 404 if unknown |
| `GET /leases` | persisted leases joined with the cached ship (a debugging view: who holds a ship is `GET /fleet/ships`) |
| `GET /operations`, `/operations/{id}`, `/operations/kinds`; `POST /operations` | the operation read model and the start door (kinds, roles, params, `{buy}` entries); lifecycle: `POST .../pause\|resume`, `DELETE` (stop), `PATCH`; members: `/operations/{id}/ships` (GET, POST add and/or `buy`, `/remove`, `/move`), sites: `/operations/{id}/sites` (GET, `PATCH\|DELETE .../{waypoint}`) |
| `GET /fleet/ships[/{ship}]`, `POST /fleet/ships/hold\|release` | every ship with its state, operation and role; keep idle ships from automation, or give them back |
| `GET /automation`, `PATCH /automation`, `POST /automation/rescan`, `/automation/rules*` | automation's switch, the rules one by one (CRUD, order, preview) |
| `GET /overview` | credits, net per hour, ships by state, running operations, `attention` items with ready-made fixes |
| `POST /ships/buy` | BuyShipsOrder: `ship_type`, `count` (1), `shipyard`, `system` (neither: the cheapest known yard anywhere), `ship` (presence), `max_price` (per ship), `then`, `delivery` (rank by price + trips), `deliver_to`, `time_value`; 201 with the order's `actor_id`; 404/409/422 for a bad `then` before anything is bought, 409 while another order runs |
| `GET /ships/orders?finished=` | running ship orders (with `finished`, all), each bought ship with its `then` and `handed` (where it went); `yards` (chosen per type), `sources` (top 3 with their cost breakdown), `targets` |
| `GET /earnings?hours=` | the ledger summed: total, `by_ship`, `by_actor` (the job or pool), `by_kind` |
| `GET /ledger?hours=&limit=` | credit movements, newest first |
| `GET /agent` | the cached agent (seeded at startup) |
| `GET /systems/{system}/markets`, `GET /markets/{waypoint}` | cached markets, with the last known trade goods and `prices_at` |
| `GET /goods/{good}/prices?system=&max_age_seconds=` | `buy` (`CacheReader.cheapest`) and `sell` (`best_sale`) |
| `GET /systems/{system}/shipyards`, `GET /shipyards/{waypoint}` | cached shipyards; `ships` (prices, specs) from the last read that had them |
| `GET /ship-types/{ship_type}/prices?system=&max_age_seconds=` | known prices of a ship type, cheapest first (`CacheReader.ship_prices`) |
| `GET /events?kind=&actor_id=&type=&include_state=&snapshot=` | Server-Sent Events of actor changes (below) |
| `GET /requests?minutes=` | API requests per minute over the window (default 60; empty minutes as zeros) and its total: 429s, errors, latency, queue wait, `by_priority`; across restarts (`runtime/api_usage/`) |
| `GET /requests/endpoints?minutes=&source=` | the same per endpoint template and method, most first, with `share`; `source`: one actor kind |
| `GET /requests/summary?minutes=&rate_limit=` | requests/min average (from the window's first request) and peak, `limit_share_*` of `rate_limit` (2/s) * 60, `by_priority`, `by_source` (actor kind, "" outside actors), `by_status`, wait avg/max and `wait_p95_at_most` (1/10/60 s, null: longer) |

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

Stalled view (`GET /actors/stalled`; `runtime/state/progress.py`, `runtime/stalled.py`,
`actors/dispatcher/stalled.py`). After every committed step the runner hashes the top-level tree's progress marker
(`BaseState.progress_marker()`: every node's fields except timers, errors, sub-actor ids, fetch results and the class's
`progress_ignores`, e.g. a contract's per-round `waiting` and `sampled`). A marker not among the last 8 is progress
(`progress_at`, persisted on the state); otherwise `idle_steps` counts up (failed steps too; reconciles do not count).
An actor is stalled when it is running and unpaused, has `idle_steps > 0` and neither it nor a running actor it
spawned made progress for `minutes`: a loop that re-arms `busy_until`, or cycles through a few phases, shows; a long
flight or park (one step, then a wait) does not. A stalled family is listed once, at its top (`stalled_children`).
Each entry: actor id, kind, ships, active path, `since`, `idle_steps`, `reason` (the nodes' `progress_note()`, e.g.
the contract's `waiting`, then the leaf's queued request, next step and last error). Idle ships: ships of the last
scan no actor has held for `minutes`, held from the dispatcher or not, with where they are and why (held, reserved,
backing off, no job in the policy). How long a ship has been free comes from the in-memory `LeaseTable.free_since`,
so it counts at most from the process start. No API call, no behaviour change.

### Price scouting: `ScoutMarkets` / `ScoutProbe` (`actors/scout/`)
Prices (`tradeGoods`) are only visible while one of our ships is at the market, so probes (no fuel tank, cheap) are
parked at markets and re-read them; the fetch actor hands each read to the cache, where `cache.reader.cheapest()` /
`best_sale()` find it. The scout never touches the cache itself: with `cache=None` it still reads, but the prices
go nowhere.
- **`ScoutProbeState(ship, system, markets, refresh=15 min, max_rounds=None)`**, one ship (claims its lease): for each
  market of its rotation in turn, `Call(TravelState(dock=False))` (probes orbit; seeing prices does not need docking),
  then `Call(FetchMarketState(max_age=None))`, and at the markets in `shipyards` (also shipyards: filled from the
  waypoint traits by the scout job and ScoutMarkets) `Call(FetchShipyardState(max_age=None))`, so ship prices (shown
  only while a ship is there) reach the cache too; a failed shipyard read counts like a failed market read. A pass over the rotation is a round; a round starts at most once per
  `refresh` (`round_started`, waited out with `busy_until`), so a parked probe makes **one request per refresh** and
  stops travelling after its first arrival, and a rotating probe never re-reads a market sooner than `refresh`.
  Runs until cancelled, or for `max_rounds` rounds (tests, one-off reads). The state keeps only the latest read
  (`last_market`, `last_read_at`, `last_goods_priced`, `last_ships_priced`, `last_problem`) and counters, never a history.
- **`ScoutMarketsState(system, ships, markets=None, refresh, max_rounds)`**: `FetchShips` (positions; in transit:
  the destination), `FetchWaypoints` (`STATIC_MAX_AGE`; traits name the marketplaces; `markets=None` watches all of
  them), `assign_markets`, then one `Spawn(..., wait="any")` of a `ScoutProbe` per probe that got markets, and `COLLECT`
  (woken by any probe finishing or a restart falling due).
- **Split** (pure, deterministic): `split_tour` builds a closed tour over the markets (nearest neighbour from the one
  farthest from the centre, then 2-opt) and cuts it into k arcs, over every offset, so the costliest arc's rotation
  (per market a read and a 15 s + distance CRUISE flight at probe speed 9, back to the start) is least, then the sum of
  squares (memoized: probes ask after every market). `balanced_shares` matches arcs to probes: the largest overlap
  (Jaccard) of a probe's current rotation with an arc first, then the nearest; each share starts at its market nearest
  the probe, in the shorter direction. Running probes thus keep what they scout, a newcomer gets what is left, and
  spare probes (more probes than markets) get nothing. `assign_markets` (ScoutMarkets, allow-list jobs) is the same
  with no rotations: on a 4x3 grid, 3 probes in one corner get 4 markets each (the old nearest-seed clusters gave
  18/2 and 14/3/1/1/1 live).
- **Never leave a waypoint unread** (`here.py`, a user rule): before any trip the probe reads the market where it
  is, and its shipyard if it is one, unless the cache shows a read (`prices_at`, by any probe) under `HERE_FRESH`
  (1 min) old, whether or not that waypoint is in its share (steps HERE / HERE_SHIPYARD, an extra read before
  TRAVEL). Where it is (`position`) comes from a ship read when not known (a new probe, a failed trip; in transit:
  it waits for the arrival); `checked` marks a position already read at this stop.
- **First-read order** (`rotation.next_market`): within a round a probe visits the market it is at first (so each
  round starts where the last one ended, with no flight), then never-read shipyards (no ship prices cached), then
  never-read markets (no prices), then the rest in rotation order. `CacheReader.first_read(system)` (`FirstRead`: counts, unread lists, `complete`)
  says whether every marketplace is priced and every shipyard read with ship prices; HQ `GET /systems/{s}/scouting`
  shows it with each probe's `markets`, its re-cut `target`, `visited`, `recuts`, and the `unscouted` marketplaces.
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
  is retried through the dispatcher's job backoff). Params: `system` (default and only allowed value: the ship's
  own), `markets` (allow-list), `refresh` (seconds, default 900). Markets come from the cached complete waypoint list.
  Without an allow-list the probe is **balanced** (below) and its share is `system_shares` with this ship and the
  other idle probes of the system (`JobContext.idle_ships`) as newcomers, so it gets a share even when every market
  is covered. With one, the allowed markets no running probe covers are split between the idle probes
  (`assign_markets`) and kept as given. Declines when its share is empty, without a cache, or for another system.
  With no complete waypoint list cached, the first probe gets a **discovery** job (`markets=[]`: one `FetchWaypoints`
  into the cache, then DONE; the dispatcher is nudged and plans again) and the others decline while it runs;
  discovery FAILS if the list still is not in the cache, so the dispatcher's backoff stops a loop.
- **Re-cuts without a coordinator** (`peers.py`, `rotation.recut`): nobody hands markets over. After every market a
  balanced probe computes `system_shares`: the system's marketplaces less those that unbalanced probes (ScoutMarkets'
  children, allow-lists) or ScoutMarkets restarts cover, split between the live balanced probes of the system
  (`Supervisor.running()`; each seated at its `current` market with its rotation), and takes its own share (markets
  visited this round stay visited; `recuts` counts changes); none left: DONE. The job computes the same function, so
  the others give up a newcomer's share at their next market, and a probe that ends (cancelled, failed, moved) leaves
  its markets to the others at theirs. Converges because shares only move toward the matching (each adopted share
  is then its probe's full overlap). Costs: until every probe has re-cut a market may be read twice or wait (a parked
  probe re-cuts after its `refresh` wait); an idle probe that an earlier policy rule gives another job counts as a
  newcomer until the running probes re-cut without it. Crash safe: a re-cut is part of the step that commits it, and
  derived only from states and the cache. Stored probes from before (a `cursor`) load at the same market
  (`current`, `visited`); the top-level ones (the scout job's, also allow-list ones) become balanced.
- **Rate budget:** both actors run at `Priority.BACKGROUND` (inherited by their trips and fetches), so a refresh
  waits behind income and movement requests. N parked probes at a 15 min refresh cost N/900 requests per second.
- **Crash safety:** the steps only `Call` (TravelTo reconciles itself) or `Spawn`; ScoutMarkets' reconcile only
  restores its restart timer. Crash-replay tests cover the parent (with and without the SQL cache), restarts (a probe
  that fails, is restarted and given up), and a rotating probe, bounded by `max_rounds`. The dispatcher end-to-end
  test runs the `scout` job with two probes (discovery, split, prices in the cache, no overlap); `test_scout_balance`
  runs it with 3 probes idle together, arriving one by one, and one cancelled, and replays a re-cutting probe.
  The FakeServer can drift prices (`add_good(..., drift=)`, per `drift_period`) so the tests see new prices land.
- **Live** (one round, parked probe at X1-DG43-H55, SQL cache): 8 requests (ships; 5 waypoint pages; the probe's
  trip read the waypoints from the cache and found it already there, 1 ship GET; 1 market read with 3 priced goods).

### Exploring through the gates: `Explore` (`actors/explore/`)
Probe expansion across systems, the work done by hand until now; the package docstring has the loop. One top-level
actor (`explore`, no ship of its own; `POST /actors {"kind": "explore", "probes": [...]}` or the `explore` job) whose
state holds the **claims** (`systems`: one probe per system, so two probes never share a target), the probes (`fleet`:
role `stay` = the one that claimed the system and stays, `onward` = bought there, goes on; `step`), what the gates showed
(`gates`: built or under construction, links) and the purchase rules. It claims `explore`, so one runs at a time.
Everything it commands is an existing actor, spawned per probe (`wait="any"`, one child per probe at a time): `TravelTo`
(`allow_jump`, `via` = the gates of the path), `BuyShips` (presence ship = the probe, `system`,
`max_unit_price` from `max_probe_price` and 3x the cheapest known probe price, `then` = hold) and a `ScoutLeg`, a thin
actor that `Call`s `ScoutProbe` (balanced shares of `actors/scout/`) one round at a time until
`CacheReader.first_read(system)` is complete. Decisions are pure over the state and the cache (`decide.py`, `moves.py`,
`graph.py`, `buying.py`); each reached system is mapped with fetch actors (waypoints, gate connections, the neighbours'
waypoints: only built gates are claimed). Bought probes are held by the dispatcher (`HandHold`: a spawned BuyShips is
served by the dispatcher too, `_serves`) and claimed by Explore from `bought`; `handover=False` skips that (tests).
Systems without a probe yard are served by the nearest claimed one that sells probes at a normal price: a settled probe
there has its `forever` leg cancelled (`Supervisor.cancel`, a step may; a crash leaves the cancelled leg to be absorbed
as a settled probe whose leg ended) and buys for the unclaimed systems nobody is free for. Limits: `max_systems`,
`max_depth`, `max_probes` per order; BuyShips' budget claim and a pre-check on known prices guard the credits.
Tests: `test_explore_*` (FakeServer chain and fan of systems, crash replay of a two-system run, `keep_scouting` with the
cancelled buyer leg, a dispatcher holding the bought probes), `test_hq_explore`.
Not built: reading a system's gate costs (ANTIMATTER) into the choice of target, probes that return to a system left
without one, a stayer that is replaced by a bought probe, exploring beyond a gate under construction once it is built
(the frontier is re-read only for systems Explore reaches), and ranking systems by what they hold.

### Surveys: `SurveyWaypoint` (`actors/survey/`)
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
  skipped when there; `one_way`: `drift_escape`, for a far site; `trip_seconds` keeps the plan's time) -> ARRIVED -> ORBIT (only if the trip did not end in orbit) -> SURVEY, repeated. SURVEY checks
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

### Mining (`actors/mining/`, `actors/multi_step/`)
`MineGood` is a mining acquisition inside a MultiStepSupplier (see Contracts and suppliers): X miners stay at one
asteroid, and the supplier moves the good from them into Y haulers in orbit there. No contract uses it any more:
a contract's mined goods come from running extraction operations (diversion, in Extraction sites below; the
`mine_contract` job and the contract's miner/hauler roles are gone). The API and FakeServer details:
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

### Extraction sites (`actors/extract/`, `actors/extraction/`)
The game has no buildable storage, so a parked "store" ship in orbit buffers each site. One `Extraction` actor
(kind `extraction`) holds every ship of every site plus the shared transports and runs one cyclical leg per ship
(details in `actors/extraction/__init__.py`): extractors run `ExtractCargo` (MINE with the best survey by value, or
SIPHON at a gas giant) until free room is under one yield, then wait to be emptied; the actor transfers
extractor -> store and store (or extractor) -> waiting transport. Transports then sell on a sale route planned per
trip (`SellCargo(route=True)`: price, distance, time and our own price impact) and jettison only what no market buys.
A surveyor keeps `surveys` valid surveys cached.
**Diversions** (`diversion.py`, `diversion_model.py`; design in Contracts and suppliers, "Sourcing"): a contract plan
may claim units of a good (`ExtractionState.diversions`: holder, contract, good, `units`, `until`, `delivered`,
`reserved` per ship). A leg built while units are not reserved gets a DeliverContract before its sale (transports:
after loading; extractors at a site selling here / best: after extracting) for at most the units reserved for it, the
extractors never jettison the good (`keep`), and a transport already waiting for its load has its task patched in
place (`attach_to_waiting`, a `Supervisor.update` of the leg). Delivered units are read off the finished leg
(`learn_delivery`); `diverted_outstanding` is what the contract may count on (0 after `until`); a claim lapses when its
window is over and no leg holds units, or when its holder ended (`lapse`, every RUN step); the plan's
`release_diversion` removes it at once. HQ `/operations/{id}/sites` shows the site views; `diversions` are on the actor.
- **When a transport leaves** (live finding: leaving only for a full store left the siphon drone idle behind a full
  store, and leaving early wastes fuel): a free transport leaves for a site the moment the site will fill its free
  hold completely on arrival: held now (store, retiring stores, every extractor's hold) + the active extractors'
  measured rates x the transport's trip there (BURN where allowed: the shorter estimate), capped at what the site's
  holds take, less the room of transports already heading there; or at once if the site will be full by then (a
  site smaller than the transport). At the site it waits until full while any extractor there runs a leg; never a
  partial load but on removal, wind-down or a site with nothing more coming. Several transports may serve a site;
  the fullest waiting one is filled first. A waiting transport whose site has nothing to give it now is sent on,
  keeping its cargo, to a site whose uncovered waiting cargo would fill it or blocks the site (`redirect.py`; live
  finding: both transports sat at a mine whose miners were drifting while the siphon's store was full).
- **Yield rates** (`rates.py`): ExtractCargo reports kept units and its extracting time (first extraction to the end
  of the last cooldown); an extractor's rate is over its 5 latest cycles, 0.02 units/s before any (conservative:
  a Mining Laser I drone kept 3-5 units per ~70 s live).
- **Low-value goods**: an extractor jettisons, right after extracting, goods worth less per unit (net of hauling,
  `good_values`) than the site's `min_value`, else `min_value_share` (default 0.35) x the best good the site is
  known to yield; with ores of 50+ that drops ICE_WATER (13) and QUARTZ_SAND (18). A unit of hold carries one unit
  whatever it is, and transports are the bottleneck, so cheap goods only displace better ones. Goods only listed (no
  known price) fall under the threshold too.
- **Far sites and empty sites on a running extraction** (`reach.py`, `closing.py`): `add_extraction_ships` /
  `move_extractors` take `drift` (None: `site_drift` asks `access.py` per ship and site from the dispatcher's scan and
  the cache, True forces, False refuses; AllocationError if a ship cannot get there at all); the result is set on the
  site (new or existing). A site left with no extractor and none on the way (`close_empty_sites`, in the RUN step)
  retires its store (cargo given to the transports, which now leave for what is left, `departure.py`) and surveyor,
  and is dropped once they and the transports heading there are gone; with no site left the extraction stops (DONE).
  `remove_extraction_site` (HQ `DELETE /operations/{id}/sites/{waypoint}`) removes a site's extractors; the
  rest follows. Removals that hold ships hold the stranded store and surveyor too (`stranded`).
- **Growing a site** (`control.py`): `ExtractionControl` adds free ships to a running Extraction by role
  (extractor at a site, a new site made with a mode and no store; transport; store or surveyor, replacing the
  site's one, which retires: a retiring store gives its cargo to transports or the new store, then leaves), removes
  ships (each finishes its cycle; a transport waiting to load goes selling what it holds) and moves extractors to
  another waypoint after their cycle. Like MultiShipControl: changes through `Supervisor.update`, leases taken in
  the change, an `AllocationError` changing nothing on any erroneous request. Dispatcher commands
  `AddMembers`, `RemoveMembers` (holds the ships), `MoveMembers`; HQ
  `/operations/{id}/ships*`. The store is optional (`want_store: false`): with many extractors and transports always
  present, extractors give straight to the waiting transports.
- **Sale modes** (`site.sale`, `sale.py`, `sell_here.py`, `nearby.py`; live: X1-DH7-B15E has market X1-DH7-B16F at
  its coordinates, X1-NX75-X10E has X1-NX75-Z11B): who sells a site's yield, chosen when each extractor's cycle is
  built, so a switch (`SetExtractionSale`, HQ `PATCH /operations/{id}/sites/{waypoint} {sale}`) applies from each
  extractor's next cycle, never mid-sale, and is crash-safe (a `Supervisor.update` of the site). `transport` (the
  default, everything above). `here`: no store, no transport; the extractor's task is `ExtractCargo` then
  `SellCargo(markets=sell_at)` (the markets within `SELL_HERE_DISTANCE`, 10 units, listing a good the site yields,
  nearest first; co-located at 0): it fills its hold, docks at the market, sells (jettisoning what those markets do
  not buy) and the next cycle flies back and extracts, so the sale runs inside the cooldown the last extraction
  started; goods kept by those markets' prices. `auto`: here, unless transports net at least 25% more per unit
  after their haul (mean over the site's goods; e.g. once our own sales pushed the local price down): then
  `transport`. Owner's rule: when a site does not sell on the spot, dedicated transports should carry it, so a site
  switched to transports with none in the actor keeps selling here (`no_transport` in the view) and the actor asks
  for one (`transports_wanted` >= 1); extractors waiting for a transport at a site now selling itself are released
  and sell in their next cycle. `best` (extractors sell on a sale route, leaving the site) is only ever an explicit
  manual choice. here / auto are checked when set (job `sale`, `add_extraction_ships` / `move_extractors` `sale` for
  a new site, `set_extraction_sale`): `NoSaleMarket` (an `AllocationError`, 422 in HQ) if the cache knows no such
  market (an asteroid needs surveys first: its yield is unknown). Extractors' sales are their own ledger entries
  (and the extraction actor's) and count in `earned`, `trips` (with `at`) and `max_trips`; `sizing` shows 0
  transports for a site not sold by transports. One actor may mix modes. The view shows `sale`, `using`, and per
  good the `here` and `transport` net values; HQ `extraction-sites` shows `market_here` and `sell_here_markets`.
- **Transports needed** (`sizing.py`, state `sizing`, HQ `GET /operations/{id}/sites`): per site, its rate x a
  transport's cycle (to where its last load was sold and back, plus 120 s of selling) / the hold, for the actor's
  largest transport and for 40 and 80 unit holds; the sum over sites. The operator buys: the largest holds (light
  haulers, 80) while the shortfall is at least one of them, shuttles (40) for the last fraction.
- **Far sites** (beyond the tank from fuel, e.g. X1-AN9-B20, 164 from C41 for 80-fuel drones): every leg's trip
  may carry FUEL (`use_cargo_fuel`; the planner buys it only where the trip needs it) and keeps the escape FUEL in the
  hold; ExtractCargo, MineGood, SellCargo and the stand-bys `keep` FUEL, so it is never jettisoned, sold or
  transferred. A site's `drift` lets its extractors, store and surveyor fly there with only the fuel to drift out
  where no CRUISE escape fits (`drift_escape`); the surveyor (no hold) needs it for a far site, and parked there it
  needs no fuel. `SurveyState.one_way` (and the `survey` / `survey_sites` jobs' `one_way`) does the same for a
  survey trip, with `trip_seconds` from the plan.
- **Site choice:** `rank_sites` values each site's goods at the best known sell price minus a round trip's time (at
  `HAUL_TIME_VALUE`, 2 credits/s) and fuel per hold unit; MINE sites by their surveys (deposit shares x value, size
  weighted), SIPHON sites by equal shares of HYDROCARBON / LIQUID_HYDROGEN / LIQUID_NITROGEN (a guess).
  `survey_candidates` lists unsurveyed, non-STRIPPED asteroids near markets, as a nearest-neighbour tour. With
  `crafts` (the site's ships; HQ `ships=` and `drift=`), `access.py` plans each ship's trip from its nearest fuel
  station as TravelTo would (`site_access`: CRUISE, CARGO_FUEL with the units kept, DRIFT, or out of reach, with the
  seconds there and back); a site some ship cannot reach (DRIFT counts only for drifting crafts) ranks last, and
  `trip_seconds` is the slowest one-way trip. The "auto" waypoint skips sites the named cached ships cannot reach.
  About 25 ms per site and ship (worst 0.4 s) on an 80-waypoint system. `earnings.py` adds one extractor's
  expected `credits_per_hour` per site (kept value per unit with low-value goods at 0 x units per extraction
  (strength + 1 per mount, or given) x 3600 / cooldown (the ship's cached one, else 70 s)); HQ sorts by it.
- **Jobs:** `survey_sites` (a surveyor surveys the candidates, or given `waypoints`; `one_way`), `extraction`
  (`sites`: extractor, mode inferred from mounts, waypoint or "auto", store, `want_store`, surveyor, `drift`,
  `min_value`, `sale`; `transports` or `transports_wanted` borrowed from pools; `max_trips`; `time_value`;
  `min_value_share`). `stop_extraction` winds it down.
- **HQ:** `/systems/{s}/waypoints?type=`, `/surveys`, `/systems/{s}/extraction-sites` (with `extractor=`,
  `cooldown=`, `min_value_share=`: `credits_per_hour`), `/systems/{s}/survey-candidates`, `/earnings/rates` (net per
  hour per ship); `GET /operations/{id}/sites` (sites, ships by role, rates), `POST /operations/{id}/ships`
  ({role, ships, site, mode, sale, drift}), `.../ships/remove`, `.../ships/move` ({ships, site, mode, sale, drift}),
  `PATCH /operations/{id}/sites/{waypoint}` ({sale}), `DELETE .../sites/{waypoint}`.
- **FakeServer:** `siphon` (MOUNT_GAS_SIPHON_I/II/III: 4/7/10 per mount, 60/70/80 s cooldown, at a GAS_GIANT added
  with `add_gas_giant`).
- **Not yet:** live checks of siphon yields and mount rules, and of the strength + 1 yield estimate for siphons;
  buying transports from `transports_needed` (the operator does); re-picking a site when it is exhausted or destabilized
  (only backoff); a sale route re-planned during a trip.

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
table (see Persisted leases), and `resume_all()` rebuilds it from the unfinished actors, ancestors first (a
lease lent to a descendant is only recognised once the lineage between them is known). Rule: put a ship into the state in one step and use it from the next, so it is leased
before the first request.

### Persistence (`runtime/store.py`)
SQLAlchemy, one row per top-level actor (`actor_id`, `kind`, `status`, `parent_id`, JSON state, `updated_at`), plus
its lease rows. SQLite in WAL mode by default (`StateStore.sqlite("state.db")`, see Database layout), in-memory for
tests. Writes are synchronous: one small upsert
per step; `save_many()` writes a spawning parent and its children in one transaction. There are no schema migrations:
`create_all` does not add columns to an existing table, so delete an old `state.db` (or `state.cache.db`)
after a schema change.

### Supervisor (`runtime/supervisor/`)
`add()` and `resume_all()` start runners in tasks named `actor:<kind>:<id>`; `spawn()` does the same for children.
`stop()` cancels every task and starts nothing meanwhile (a parent seeing a cancelled child end would otherwise
start it again).
`wait()` / `wait_all()` return final states (`wait_any()` / `finished()` back `Spawn(wait="any")`; `running()`
lists live states), `pause()` / `resume()` / `cancel()` control actors (see Control),
`remove()` kills and deletes an actor and its children, and
`snapshot()` returns live JSON for every actor, including `waiting_for`. If an actor dies of a `BaseException` (the
process is being killed), every `wait()` raises it too instead of hanging. If a runner itself crashes (a bug, not a step error), it is restarted from its last save, up to 3
times. Shutdown saves nothing extra: the store already holds each actor's last completed step.

### Clock (`runtime/clock.py`)
`RealClock` / `FakeClock`. The scheduler and runner only use the injected clock, so tests run in virtual time.

### Startup script (`scripts/startup/`)
`python -m scripts.startup --symbol S --faction F --token-file T` registers a new agent (the token
into `T`, 0600, never printed; a saved token is reused) and runs it unattended until the home jump gate is
complete. Run the same command again after a crash: it resumes.
- **A client of HQ.** `serve.py` starts HQ inside the script's process through HQ's one entry point for that
  (`hq/launch.py` `launched_hq(settings)`: database, token, port, game URL; `live_services` behind the HTTP API), with
  its own database (`--db`), and from then on the script only speaks HTTP to it: reads, commands and `GET /events`.
  The one other import of the code base is registration's `client/` (there is no agent for HQ to run yet);
  `tests/test_startup_imports.py` allows exactly these two. One process, so one token holder; the database can be
  handed to `python -m hq` afterwards to keep the agent running.
- **The controller** (`controller.py`) is a front end, not an actor: each tick (`waker.py`: when `/events` shows a
  top-level actor finishing, else every `tick_seconds` of the run's clock) it observes (`look.py` / `snapshot.py`:
  agent, waypoints, shipyards, construction, surveys, `GET /observation` and HQ's computed views, such as site ranks,
  flight times and the scout plan), sets the automation rules the phase wants (`policy.py` builds them, `rules.py`
  turns the difference to the stored rules into `AddRule` / `UpdateRule` / `DeleteRule` / `OrderRules` /
  `SetAutomation`: a rule equal to a stored one keeps it whatever its id, so a resumed run does not churn the rules)
  and applies the phase's decisions (`phases/`, pure functions returning `Action`s). It speaks the operations interface
  (operations design, "Step 8 as built"): `StartOperation` (trade pool, extraction), `AddMembers` (with `buy`
  entries), `RemoveMembers`, `StopOperation`, `UpdateOperation` (the `startup` labels); `StartActor` only for what is
  no operation (reads, the fleet purchases, the borrowing gate).
- **Phases**, forward only: BOOT (waypoints and shipyards read; contracts start) -> PROBES (one probe parked per
  shipyard we buy from with unique `stay` rules, plus the scouting probes that keep every market re-read within `scout_refresh`, HQ's scout plan; `phases/topup.py` buys what is missing later) -> TRADE (`phases/trade.py`:
  `trade_ships` (5) cargo ships, one at a time, into one trade pool; below) -> FLEET (2 mining drones, 3 surveyors,
  siphon drone, the stores and the transports the pool does not give, each when the credits cover it; each surveyor runs `survey_sites` over its share of the candidates) -> EXTRACTION (passes at once; in the background one
  `extraction` operation (`StartOperation`, ships by role, each site named `auto` and told apart by its mode): the
  miners' site and the gas giant site, "auto" ranked; its `pool_transports` (1) transports are taken out of the trade
  pool (`RemoveMembers`, held; the start lifts the hold); started with
  what can run, a mining site with no survey yet added to the running operation later, `phases/mining.py`) -> GATE (BuildGate with no ship of its own, borrowing `gate_buyers`
  ships from the pool; without a pool the old way: shuttles bought, borrow 0) -> DONE.
- **The end** (`finish.py`): the run ends the moment the home gate is complete, from any phase. The controller reads
  HQ's cached construction site at every event (`ScriptController.urgent`) and first thing in each tick, so it sends
  no further command, and a resumed run exits at once (a report already `DONE`: without even starting HQ). Nothing is
  unwound: the actors, cargo and budgets stay in the database (with `--serve-hq` HQ stops with the process) and go on
  when HQ next runs it (`python -m hq`, `scripts.expand --db`). The old `--target-credits` is accepted and ignored.
- **TRADE** (a week of live numbers: contracts alone +10k/h net one week, 420k/h another; trading paid well while its
  routes were fresh, then about 6k/h per shuttle). The cargo type is `cargo_type`, else the best credits per hour
  per credit of price among the cached ship types with a hold, a tank and no extractor mounts (`cargo.py`: each
  type's spec from the shipyard reads, its best route per hour from `trade_prospects` for a ship of that hold and
  speed; no route pays: the cheapest hold per credit; nothing known: the light shuttle). The first ship is bought
  as the buy entry of a `StartOperation` of kind `trade` (the operation is a record
  until the ship arrives and its arrival builds the pool, never a held ship in between; a cargo ship an older run
  bought held starts the pool at once; a pending pool nothing buys for is stopped after `buy_retry` and started
  again); each later one is an `AddMembers` buy entry of one, at the cheapest known source (the order's default),
  whenever the credits cover the price. The pool's ships
  stay lendable (contracts and BuildGate borrow from it). TRADE ends once `trade_ships` cargo ships exist, the pool runs and no order is
  handing a ship over (milestones `trade_pool_started`, `trade_ships_ready`).
- **Keeping the pool at `trade_ships`** (`phases/refill.py`, from FLEET on; `pool_refill`, default on): a cargo
  ship that left the pool for good (the extraction's transport, a ship lost) is bought again the way TRADE buys:
  one `AddMembers` buy entry of one at a time, cheapest source. Members are the pool's running ships plus
  the ones lent out of it (`lent`), so a loan (contracts, BuildGate) never buys anything; a lost ship (gone from the
  fleet scan) is not counted; the command ship (not a hauler) is not counted. Priority, phase purchases first: FLEET
  waits while the extraction fleet is short; Once the extraction runs, a
  cargo ship no actor holds (and the extraction does not hold) is added to the pool instead of buying another (the
  cut-short handover above). Report: `refill:<type>` decisions ("refill the trade pool ...: 4 of 5 cargo ships ...")
  and a `refill` wait with its reason. Tested in `tests/test_startup_refill.py` and, with a kill during the refill
  purchase, `tests/test_startup_run.py`.
- **The command ship: contracts or trading** (`choice.py`, `income.py`, `phases/command.py`; from TRADE on, every
  tick; a change is a logged Decision, the mode and the last measured contract rate are in the report and the
  summary). Rates are net credits per hour from the ledger (`observe_trade.py`): contracts = everything the
  `contract_plan` actors earned and spent from the window's first entry to the last payment of a contract paid twice
  (so unfinished goods bought for the next one are not counted); trading = the pool's net per ship-hour over the
  ships' own measured time, until `min_rate_span`, then the planner's best route for the command ship's hold x
  `trade_quote_factor` (0.5: routes wear down as our trades move prices), at most `trade_quote_cap` (150,000/h; live a
  quote of 736,832/h sent the ship trading, which measured 97,930/h against contracts' 174,078/h, and it switched back).
  Rule (`choice.py`, `contract_window.py`): contracts run until they lose money: the net (opportunity log `contract` rows, actual = ledger net by operation) of the runs that finished `done` within the last `contract_window` (5 h) is negative; unfinished, failed and stopped runs count for nothing, no window run means contracts. Then the ship trades until the losing runs age out of the window; a choice holds `contract_dwell` (30 min). The rates above only appear in the Decision text. Contract mode: the dispatcher's `contract`
  rule is on and the ship leaves the pool when empty (`RemoveMembers` with `release`); trade mode: the rule is off (policy
  is set after the decisions, so no new contract starts) and the ship joins the pool once no contract plan holds it.
  A running contract is never interrupted: no endpoint declines one, and the plan accepts at once. Before TRADE the
  ship does contracts only.
- **Determinism and resumability:** every threshold is a `StartupConfig` field documented with the live number
  behind it (`--config` overrides any as JSON); every action and every new reason to wait is a `Decision` in the
  JSON report (with milestones and credits over time; a markdown summary next to it). Decisions come from game state
  (fleet targets via BuyShips `fleet_target`, running actors, the cached construction), never from counters, so a
  resumed run neither buys twice nor starts a second operation (tested by killing a run at several points, TRADE
  included: the pool, its ships and the choice are all read back from the database and the report). A handover served
  before its pool runs again waits for it (see Buy and hand over); as a fallback, once the extraction runs the refill
  adopts a cargo ship no actor holds into the pool instead of buying another.

## Verification

1. **By construction:** the runner owns the loop, step copies are transactional, and phase coverage is checked when
   the class is defined.
2. **Step lint** (`runtime/step_lint/`, run by `tests/test_step_lint.py` over `actors/` and `tests/`):
   - every API call is written directly in a step or `reconcile` as `await <...>.api.<...>(...)`; any other use of
     the API (in a helper, in a nested function, through an alias, or passed as an argument) fails;
   - a step makes at most one API call;
   - a step does not `await` inside a loop.

   Exempt a function with `# step-lint: allow` on its `def` line. The lint recognises the API by the name `api`.
3. **Crash replay** (`tests/harness/crash.py`): `assert_crash_safe(make_world, make_state)` runs the actor once
   without crashes, then crashes it before and after every request, resumes from the store (all unfinished actors,
   as a restarted process would), and requires the same game outcome and the same number of stored actors. `tests/harness/fake_server/` is an in-memory SpaceTraders that implements only the endpoints used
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

- **Ship allocation by utility (the direction for multi-ship actors):** today the dispatcher gives an idle ship the
  first job whose rule matches, and a job keeps its ships until it ends. The goal is a dynamic allocation system:
  jobs and multi-ship actors (pools, `actors/multi_ship/`) each report a utility score for having one more ship and
  for losing one (marginal value, e.g. expected credits per hour from cached prices, contract deadlines, idle time),
  and an allocator moves ships between them (`remove_ships` / `remove_ship_count` from one, `add_ships` to another)
  whenever a move raises the total utility by more than the cost of moving (travel, an interrupted cycle, hysteresis
  against flapping). Built so far: pools and their add/remove interface, cyclical pools with per-ship init actors,
  removal that lets a running task finish, manual allocation (dispatcher commands and HQ routes: start pools, add,
  remove and move ships, hold and release them, start an operation by hand), and the earnings ledger per
  ship and per job or pool (the first measured input for utility). Next steps, little by little: cyclical pools in
  place of single cyclical actors (the pool, not the cyclical actor, decides whether and how a ship runs another
  cycle); utility reporting on pools and jobs; the allocator itself (in or beside the dispatcher), first only for
  idle ships, then moving busy ones; making existing multi-ship work (ScoutMarkets, suppliers) pools.
- **Automatic ranking vs manual override:** once an allocator ranks moves by utility, manual allocation and the
  allocator will disagree (a person moves a ship the allocator would move back; a hold the allocator cannot see the
  reason for). How the two settle (e.g. whether a manual move pins a ship for a while, overrides only until the next
  ranking, or feeds the ranking as a constraint) is deliberately left open: a mechanism for it will be decided when
  the allocator is built. Until then the only rule is today's: held ships and ships under a `hold` rule are never assigned
  automatically, and manual commands act at once.
- **Rules over the whole operation lifecycle:** automation rules (`actors/automation/`: `match`, `do` = `join` /
  `start` / `hold`) only add ships or start operations today. Extend them to create, edit (live params, sites, sale
  modes, targets), pause, resume and cancel operations on conditions (e.g. pause trade when no route pays, switch a
  site's sale when its spot price falls, cancel an extraction whose net per hour stays below a floor, start a
  contract when one is offered), checked by the dispatcher's PLAN like the current rules, through the same commands
  and limits as `/operations` (no kind-specific branches), with each action recorded in the operation's history and
  previewable like `/automation/rules/preview`.
- **Waiting for a lease:** a conflicting `Call`, `Spawn` or `add()` fails today. Queueing it until the ship is free
  would let work for one ship be submitted ahead of time (watch out for deadlocks between actors waiting on each
  other).
- **MCP interface on top of HQ (built):** `mcp_server/` (usage: `docs/mcp.md`). A front end like HQ's HTTP API,
  and a thin one: each tool is one request to a running HQ (`HQ_URL`), so validation, refusals and state stay in HQ
  and nothing in `runtime/` or `actors/` imports it. Tools mirror the operations interface (overview, budget, fleet
  ships and hold / release, operations and their kinds, start / stop / pause / resume / patch / target, members and
  sites, automation rules, prospects, ship buy orders); outputs are compact (empty fields dropped, lists cut,
  `detail=true` for HQ's JSON); errors pass HQ's uniform body (`code`, `fix`, `blocked_by`). Transports: stdio and
  standalone streamable HTTP (not mounted on the HQ app: it would tie the MCP session lifespan to HQ's and a second
  copy of HQ's state would be no gain). Inherits HQ's lack of authentication: local only until auth exists. Not
  built: an events summary (HQ's `/events` is an SSE stream; the overview's `attention` covers what an agent acts on).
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
- **Membership changes:** `BuyShips` adds each ship it buys to the ship list; scrapping takes the ship out of it. Snapshots of other lists (contracts) will need the same.
- **More cached reads:** jump gates, systems (coordinates), contracts; cache pruning (markets of systems
  we left) and a price history table if trade planning needs trends rather than the last price.
- **Route planning:** `TravelTo` plans CRUISE and DRIFT, and BURN (twice the fuel, about twice as fast) when the trip
  allows it (`allow_burn`; contracts and `trade` do by default through their `burn` switch). BURN is one more mode per
  edge. Built: the time-valued cost (`time_value` credits/s against fuel burned at `fuel_price`): trade trips are
  valued at their plan's profit per second (the planner prices both modes per leg), contracts at a constant 20/s;
  without a time value the planner takes the fastest feasible mix as before. The BURN formulas (fuel
  `max(2, 2*round(d))`, time multiplier 12.5) matched the first live BURN flight exactly; probes are not planned in
  BURN (unknown whether a tankless ship may). Open: a contract time value derived from its reward and an estimated
  duration; the ship's other work after the trip (its opportunity cost) is not in the value; the trade planner does
  not price refuel stops (a leg too long for one BURN hop is priced in CRUISE only). Trips between systems go through one jump (Journey; no multi-jump routes, no warp). The escape
  reserve is the direct CRUISE fuel to the nearest fuel station; a multi-hop escape could need slightly less.
- **Contracts:** sellers are chosen by distance unless the cache has recent prices (scouting fills them); a scouting
  job that keeps the candidate markets' prices fresh would make cheapest-first buying the rule, and allow an estimate of the total cost (price rises per purchase) before accepting. Not built: mining or
  siphoning for goods that are not sold (mining is built: a MultiStepSupplier), selling unrelated cargo to make room,
  negotiating at the HQ when the ship is elsewhere, TRANSPORT/SHUTTLE contracts, a profitability
  check (payment vs. purchase and fuel cost) before accepting.
- **Mining:** not built: selling the goods miners jettison (a hauler trip to a market that buys them, worth it for
  valuable ores) and the leftovers of a batch (`left`: extraction overshoots the cap by up to one yield per miner,
  and givers keep what no receiver took); a storage drop-off between mining and contracts; several waypoints, or moving miners when a
  waypoint is exhausted or destabilized (4253 is retried with the runner's backoff today); siphoning gas (HYDROCARBON
  contracts) with `MOUNT_GAS_SIPHON`; refining; picking the miner/hauler split from yields and trip times; a separate
  surveyor actor feeding the miners (today a miner with a surveyor surveys only when no valid survey has the good);
  (Extraction sites now sell jettison-worthy ores, siphon gas and run
  a separate surveyor: see Extraction sites.)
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
- **Scouting:** ScoutMarkets keeps its first assignment (the `scout` job's balanced probes re-cut); a parked probe
  re-cuts only after its `refresh` wait (a nudge would make it give up a newcomer's share at once); weight markets by
  trade volume or by what trading actors ask for; vary `refresh` per market (busy markets more often); scouting other
  systems (jumps; the listings are read by `ProspectSystems`). The `scout` job has no crash-replay test of its own
  (the dispatcher never finishes; its probes are covered).
- **Wait-any parents that fail** leave their running children running (reachable with `cancel(parent)`); cancelling
  them automatically would need the runner to call the supervisor from `_fail`.
- **Measured clock offset:** the fixed 1 s `wait_margin` covers the skew seen so far. The `Date` header is a poor
  source (it lagged the rate limiter's clock by up to ~0.9 s); the scheduler's offset estimate from
  `X-RateLimit-Reset` (`stats().clock_offset_seconds`, ~0 here) could be checked against ship arrival times.
- **State migrations:** `schema_version` is stored on every state; add a per-kind migration hook before changing a
  state class incompatibly.
- **Several processes on one IP** share the limit. Header sync corrects the per-second estimate and new processes
  start with an empty pool, but the burst pool is still guessed; running all agents in one process stays best.
