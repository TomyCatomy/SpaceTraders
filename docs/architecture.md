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
  refilling at 30/60 s) used only when the first is empty. That allows 32 requests at once after an idle spell and
  2.5/s sustained. Checked live: 110 requests in two rounds, no 429. The server refilled the pool faster than this
  model assumes, so the model is conservative.
- On 429 the whole dispatcher pauses for `Retry-After` (every request would be refused), drains both buckets, and
  requeues the request at the front.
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

### Multi-hop travel: `TravelTo` (`actors/travel.py`, `actors/routing.py`)
`TravelState(ship, dest, dock=True)` gets a ship to any waypoint of its system, refuelling on the way. It claims its
ship for the whole trip; each hop is a `Call(NavigateState(...))` that uses the same lease.
- **Gather**, one call per step: the ship; the system's waypoints (`list_waypoints(limit=20)`: one call expression
  that pages internally. That is several requests in one step, accepted because they are idempotent GETs; a crash
  part-way just repeats them). Waypoint traits name the marketplaces, so no separate `traits=MARKETPLACE` call is
  needed. If the fastest route ignoring fuel fits the fuel on board it is optimal as is and no market is read;
  otherwise every market is read, one per step: it sells fuel if FUEL is in its `exports` or `exchange`.
- **Plan** (`plan_route`, pure): Dijkstra over (waypoint, fuel left). A hop is allowed if its fuel fits what the
  ship departs with: its fuel, or a full tank where fuel is sold. Cost is (CRUISE seconds, refuels, hops). Probes
  (fuel capacity 0) have no fuel constraint. No route raises `NoRouteError`, which `TravelTo.is_permanent` treats as
  permanent. The formulas are in `actors/routing.py`; the FakeServer uses the same functions.
- **Execute:** `hops` (each with a `refuel` flag) and `cursor` live on the state; one `Call` per hop, the cursor
  advances when it returns. Only refuel stops dock; the last hop docks if `dock`. What a hop learnt about the ship
  is passed into the next `NavigateState`, so hops do not re-read the ship. A ship in transit at the start is
  planned from its destination while it flies; the first hop waits for the arrival.
- **Reconcile** (once a route exists and no hop is in progress): one `GET` of the ship, then replan from where it
  really is with the fuel it really has. On-route this reproduces the rest of the plan (it was optimal), so it
  resynchronises the cursor; off-route it recovers. `replans` counts replans other than this on-route one.
- **Failed hops** (`NEXT` uses `allow_failed=True`): a hop that failed for lack of fuel (4203, so the plan's fuel
  was stale) or only after exhausting its retries goes to `REPLAN`: one `GET` of the ship, then plan again (reading
  the markets first if fuel stops are now needed). At most `MAX_HOP_FAILURES` (2) per trip, counted in
  `hop_failures`; any other failure (no credits to refuel, an invalid destination, ...) fails the trip.

### Contracts: `FulfillContract` (`actors/contract.py`)
`ContractState(ship, contract_id=None, max_unit_price=None)` completes a PROCUREMENT contract with one ship by
buying the goods and delivering them. It claims the ship and, once known, the contract (`contract_lease`), so two
actors never work one contract.
- **Contract:** read the ship (position, cargo), then the given contract, or the agent's contracts: the first usable
  one (unfulfilled PROCUREMENT before its deadlines, accepted ones first). With none, dock and negotiate one at the
  ship's waypoint (which needs a faction there; the actor does not fly to one). Other contract types fail.
- **Feasibility before accepting:** read the waypoints and every marketplace (one per step, like `TravelTo`). A
  market sells a good it lists under `exports` or `exchange`. Every open term's good needs a seller, or the actor
  fails *without accepting*. Then accept.
- **Choosing the seller:** prices (`tradeGoods`) are only shown at markets where the agent has a ship, so "cheapest"
  can rarely be known in advance. If every candidate's price is visible, the cheapest wins; otherwise the shortest
  trip ship -> market -> destination, exports before exchanges. The choice is stored per good (`sellers`) so that a
  resumed run buys where the first one did.
- **Rounds:** `Call(TravelState(dest=seller, dock=True))`, read the market there (price, `tradeVolume`), read the
  agent's credits, then buy `min(tradeVolume, units still to buy, free hold)` per step until the term's remaining
  units are held or the hold is full; `Call(TravelState(dest=destination))`, deliver, repeat. Then the next term;
  finally fulfill. Cargo of other goods is left alone (it only reduces the free space).
- **Permanent failures** (`ContractError`): good not sold in the system, not for sale at the chosen market, price above
  `max_unit_price`, credits below `units still to buy x current price` (checked once per market visit, before
  buying), a hold full of other goods. Prices rise as we buy, so the server can still refuse a later purchase (4600,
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
  would show. `bought`/`spent`/`delivered`/`earned` are bookkeeping only and miss a request whose response was lost.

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
  remainder there would be cheaper. Discovery reads every market once per actor (no cache yet), and the first
  TravelTo needing a fuel stop reads them all again.

### Resource leases (`runtime/leases.py`)
At most one actor commands a ship at a time. A state declares what it needs with `claims()`; `NavigateState` claims
`ship_lease(self.ship)`. A top-level actor leases the union of its whole tree's claims (itself plus the sub-actors it
has `Call`ed), so a called sub-actor uses its caller's lease. The Supervisor checks leases:
- in `add()`, which raises `LeaseConflict`;
- when a step `Call`s a sub-actor or `Spawn`s children: on conflict the step is discarded and the node fails at once,
  before any request touches the ship (siblings may not share a ship either);
- leases are released when an actor finishes or is removed, and shrink when a called sub-actor finishes.

Two actors may hold the same resource only if one is an ancestor of the other: a parent that spawns a child for its
own ship is waiting meanwhile, so the lease is lent to the child. Leases are not stored; `resume_all()` rebuilds them
from the unfinished actors. Rule: put a ship into the state in one step and use it from the next, so it is leased
before the first request.

### Persistence (`runtime/store.py`)
SQLAlchemy, one row per top-level actor (`actor_id`, `kind`, `status`, `parent_id`, JSON state, `updated_at`). SQLite
in WAL mode by default (`StateStore.sqlite("state.db")`), in-memory for tests. Writes are synchronous: one small upsert
per step; `save_many()` writes a spawning parent and its children in one transaction. There are no schema migrations:
`create_all` does not add columns to an existing table, so delete an old `state.db` after a schema change.

### Supervisor (`runtime/supervisor.py`)
`add()` and `resume_all()` start runners in tasks named `actor:<kind>:<id>`; `spawn()` does the same for children.
`wait()` / `wait_all()` return final states, `remove()` cancels and forgets an actor and its children, and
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
- **Status endpoint:** a small HTTP app (aiohttp or FastAPI) on the same event loop serving `supervisor.snapshot()`
  and `scheduler.stats()` (queue depth by priority, calls/min, 429 count, oldest wait). The data is already there.
- **Tighter burst model:** the server refilled the burst pool faster than the 0.5/s we assume (see above).
  Learning the real refill from `X-RateLimit-Reset` could squeeze out more requests.
- **Static data cache:** systems, waypoints and their traits rarely change; cache them on disk, shared by all actors.
- **Route planning:** `TravelTo` plans CRUISE only (see stranded ships above). DRIFT (1 fuel, slow) would reach waypoints with no fuel in range
  and BURN would be faster; `routing.py` already has their formulas, the planner would add the mode to each edge.
  Trips between systems (jump gates, warp) are not planned. Market reads would be cheaper with the static data cache.
- **Contracts:** sellers are chosen by distance because prices are invisible without a ship at the market; a probe
  parked at each candidate market (or a price cache filled by every ship that docks) would allow real cheapest-first
  buying, and an estimate of the total cost (price rises per purchase) before accepting. Not built: mining or
  siphoning for goods that are not sold, selling unrelated cargo to make room, negotiating at the HQ when the ship is
  elsewhere, TRANSPORT/SHUTTLE contracts, several ships per contract (one `Spawn`ed buyer per ship), a profitability
  check (payment vs. purchase and fuel cost) before accepting.
- **Stranded ships:** `TravelTo` plans CRUISE only, so a ship with too little fuel to reach any market has no route
  (the live command ship once had 70 fuel at a waypoint 270+ units from every market). DRIFT costs 1 fuel per hop and
  would rescue it; the live drift matched the DRIFT formula in `routing.py` to the second.
- **Measured clock offset:** the fixed 1 s `wait_margin` covers the skew seen so far. Estimating the offset from
  the `Date` header would adapt to other machines and waste less time.
- **State migrations:** `schema_version` is stored on every state; add a per-kind migration hook before changing a
  state class incompatibly.
- **Several processes on one IP** would each think they own the full rate limit. Run all agents in one process, or
  share the limit through an external store.
