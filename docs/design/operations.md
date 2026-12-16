# Operations: the operator-facing model (design, 2026-12-15, revised after review)

Status: approved direction; all nine steps built (see "as built" below). Breaking changes are accepted. Basis: `docs/usability-review.md`,
`docs/hq-operator.md`, the roadmap's "Ship allocation by utility", and the code of `hq/routes/*`, `runtime/control/*`,
`actors/dispatcher/*`, `actors/jobs/*`, `actors/multi_ship/*`, `actors/extraction/*`.

## 0. Summary

An **operation** is the only thing an operator starts, lists, pauses, changes and stops. Every operation is
**multi-ship with roles** from the operator's view; a "pool" is only an internal way a kind runs its members
(independent copies: `trade`, `scout`). Every kind implements one **members protocol** (add / remove / move live,
where it makes sense), so the routes and the dispatcher never branch on kind. Many operations of a kind may run at
once unless the kind declares a limit. Refinements to the first proposal, forced by the code:

1. **The operation id is the actor id** of its top-level actor (`BaseState.actor_id` has a default factory, so ids can
   be preassigned). `GET /actors/{id}` stays the debug view of the same thing; ledger, leases, events and stored
   startup reports already use that id. The *record* (title, kind, params, target, origin, history) lives in
   `DispatcherState.operations`, so an operation can exist before its actor (buy-into-new-operation) and survive as
   history.
2. **A kind is a registered job with roles.** `JOBS` grows into `OPERATION_KINDS`: name, description, params model
   (pydantic, so JSON Schema is free), roles (min/max/live/prerequisites), declared limits, `build(members, params,
   context)` and `describe(state)` (title, status, waiting_on). Rules and the operator door call the same factory.
3. **Members protocol is required** (4.4): every operation state exposes its members and accepts/removes/moves them.
4. **Four ship states** (section 4); `reserved`, `assignments` and the `held` list collapse into one derivation.
5. **Subroutes under the owning resource** (section 2): `/operations/kinds`, `/operations/{id}/ships`,
   `/automation/rules`, `/fleet/ships`.

## 1. Concepts and glossary

- **Operation**: one running (or finished) business: kind, title, members by role, params, status, net/h, optional
  target ship count. Id = actor id. Any number of one kind may run, except where the kind declares a limit.
- **Kind**: sort of business; has params schema, roles, prerequisites, limits, and a *run mode* (internal): `copies`
  (a pool: independent copies per ship) or `coordinated` (one plan over roles).
- **Role**: what a member does (`ship` in a trade; `command`, `buyer` in a contract; `extractor`,
  `store`, `surveyor`, `transport` per site in an extraction).
- **Member**: a ship in an operation with its role (and site).
- **Target**: `target_ships` per operation (optionally per role): automation fills it from idle ships/purchases (5).
- **Ship state**: `idle | working | incoming | held` (section 4).
- **Rule**: "when a ship matching X is idle, join operation Y / start an operation of kind Z / hold it".
- **Loan**: a ship working in operation B on behalf of operation A (`home_operation_id` A).

| Old term | New |
|---|---|
| job (`/jobs`, `JobRule.job`, `AssignJob`) | operation kind (`/operations/kinds`); `JOBS` internal, becomes `OPERATION_KINDS` |
| actor, `POST /actors`, `StartActor` | internal; `GET /actors*` stays read-only debug; operation id = top-level actor id |
| pool (`StartPool`, `/pools`) | internal run mode `copies`; operator sees a `trade`/`scout` operation with N members |
| extraction (`/extractions`) | operation kind `extraction`; sites are a sub-resource |
| order / `BuyShipsOrder` / `/ships/orders` | `{buy}` ship entry; kinds `purchase` and `grow` (operations); `BuyShips` internal |
| station / stay (jobs) | kind `station` (`stay: true` keeps the ship there) |
| held (list), reserved (policy), leased, claimed (handover), idle | ship states `held`, `incoming`, `working`, `idle` |
| hold / release | `held` <-> `idle` (`POST /fleet/ships/hold|release`) |
| assign / `replace` | `POST /operations` or `POST /operations/{id}/ships`, `replace` defined in 2.3 |
| cancel | stop (`DELETE /operations/{id}`); `CANCELLED` is status `stopped` |
| policy / `JobRule` / `SetPolicy` | `/automation/rules`, edited one by one |
| loan, lend, borrow, `ship_request` | loan (kept, visible per member); `borrow` param stays on `contract`, `gate` |
| handover, `Then`, `HandJob/HandHold/HandActor` | internal; operator says `then` = start / join / hold |
| lease, `claims()`, `known_fleet`, `unseen` | internal (mechanism behind ship states) |
| `held_by`, `assignment.actor_id` | `operation_id`, `role`, `home_operation_id` on `/fleet/ships` |
| stalled / parked | `attention` item `stalled`; parked = status `waiting` with `waiting_on` |
| `mine`, `deliver` jobs | internal kinds (not operator kinds) |
| `mine_contract` | removed: a contract's mined goods come from running extraction operations (diversion, step 6) |

## 2. Resource model and routes

Resources: `/operations` (with `/kinds`, `/{id}/ships`, `/{id}/sites`), `/automation` (with `/rules`), `/fleet`
(`/ships`), `/overview`. Reads of markets, prospects, ledger, requests, events, health are unchanged. Writes return
the new view and set `Location` on 201. Removed: `/commands`, `/ships/{ship}/assign`, `/pools*`, `/extractions*`,
`POST /actors`, `/actors/{id}/pause|resume|cancel`, `/ships/*` (moved to `/fleet/ships/*`), `/explore`, `/policy`,
`/jobs`, `/dispatcher/rescan`, `/leases`.

| Method + path | Purpose |
|---|---|
| `GET /operations/kinds`, `GET /operations/kinds/{kind}` | discovery: schema, roles, limits, `needs` |
| `POST /operations` | start |
| `GET /operations`, `GET /operations/{id}` | list (running; `finished=true` history), detail |
| `PATCH /operations/{id}` | title, labels, live params, `target` |
| `POST /operations/{id}/pause`, `/resume`; `DELETE /operations/{id}` | lifecycle (stop) |
| `GET /operations/{id}/ships`; `POST /operations/{id}/ships` | members; add |
| `POST /operations/{id}/ships/remove`; `POST /operations/{id}/ships/move`; `DELETE /operations/{id}/ships/{ship}` | remove, move, sugar |
| `PATCH|DELETE /operations/{id}/sites/{waypoint}` | extraction sites (a `sites` sub-resource of kinds that declare it) |
| `GET /automation`, `PATCH /automation`, `POST /automation/rescan` | enabled, rescan time |
| `GET|POST /automation/rules`, `GET|PATCH|DELETE /automation/rules/{id}`, `POST /automation/rules/order`, `POST /automation/rules/preview`, `POST /automation/rules/{id}/preview` | rules |
| `GET /fleet/ships`, `GET /fleet/ships/{ship}`, `POST /fleet/ships/hold`, `POST /fleet/ships/release` | ships |
| `GET /overview` | the first screen |

### 2.1 Discovery

`GET /operations/kinds/{kind}`:

```json
{"kind": "trade", "title": "Trade", "description": "Buy low, sell high from cached prices until no route pays.",
 "roles": {"ship": {"min": 1, "max": null, "live": true, "prerequisites": {"min_cargo_capacity": 1}}},
 "limits": [], "run_mode": "copies",
 "params_schema": {"type": "object", "properties": {"min_profit": {"type": "integer", "x-live": true},
                   "credit_reserve": {"type": "integer", "x-live": true}, "burn": {"type": "boolean", "default": true},
                   "cross_system": {"type": "boolean", "default": false}}},
 "needs": [{"what": "a priced market in the ship's system", "ok": false,
            "fix": {"method": "POST", "path": "/operations", "body": {"kind": "scout", "ships": {"probe": ["<probe>"]}}}}]}
```

`limits` is where per-kind restrictions are declared, each with the error `code` it yields: `explore`:
`{"code": "limit_one_running"}`; `gate`: `{"code": "limit_one_per_site", "per": "params.gate"}`; `contract`:
`{"code": "limit_one_running"}` (the agent holds one contract at a time). `needs` is evaluated now (scouted markets,
a cached gate, a known yard); unmet items carry a `fix`. `?include=internal` lists internal kinds (`mine`, `deliver`).

### 2.2 Start

`POST /operations {kind, ships: {role: [entry]}, params, title?, labels?, target?, replace?}` -> 201 operation view.

Entry: `"SYMBOL"`, `{"ship": "SYMBOL", "site": "<waypoint>"}` (roles tied to a site), or `{"buy": "SHIP_TYPE", "count": 1,
"site"?, "shipyard"?, "system"?, "max_price"?, "credit_reserve"?, "delivery"?, "deliver_to"?, "time_value"?}`. Everything
is validated before any request or credit is spent (kind, params schema, limits, ships known and meeting the role's
prerequisites, `buy` types sold somewhere).

Errors, one shape (`error_kind` keeps the 404/409/422/503/501 mapping):

```json
{"ok": false, "error_kind": "conflict", "code": "ship_in_operation",
 "message": "SHIP-3 works in operation 9f2c... (trade, 3 ships)",
 "fix": [{"label": "move it", "method": "POST", "path": "/operations/9f2c.../ships/move",
          "body": {"ships": ["SHIP-3"], "to": "<operation id>"}}],
 "blocked_by": []}
```

`code`s: `unknown_kind`, `bad_params`, `unknown_ship`, `prerequisites_not_met`, `ship_in_operation`, `ship_incoming`,
`ship_lent`, `no_shipyard`, `no_market_data`, `role_full`, `role_not_live` (that role cannot change while running),
`limit_one_running`, `limit_one_per_site`, `needs_replace`, `operation_finished`.

**Trade with 3 ships** (one ours, two bought; the dispatcher can never take a bought ship in between):

```json
POST /operations
{"kind": "trade", "title": "Home trade",
 "ships": {"ship": ["SHIP-1", {"buy": "SHIP_LIGHT_HAULER", "count": 2, "credit_reserve": 20000}]},
 "params": {"credit_reserve": 20000, "burn": true}}
-> 201 {"id": "9f2c...", "kind": "trade", "status": "starting",
        "waiting_on": {"reason": "2 ships being bought", "since": "..."},
        "ships": [{"ship": "SHIP-1", "role": "ship", "state": "working", "doing": "buying FUEL at X1-A-B2"},
                  {"ship": null, "role": "ship", "state": "incoming", "buy": "SHIP_LIGHT_HAULER", "purchase": "p1"},
                  {"ship": null, "role": "ship", "state": "incoming", "buy": "SHIP_LIGHT_HAULER", "purchase": "p2"}],
        "target": null, "origin": {"by": "operator"}}
```

**Extraction with 2 sites** (site facts in `params.sites`, the member's site on its entry):

```json
POST /operations
{"kind": "extraction",
 "ships": {"extractor": [{"ship": "D1", "site": "X1-DH7-B15E"}, {"ship": "D2", "site": "X1-DH7-B15E"},
                         {"ship": "D3", "site": "X1-DH7-A2"}, {"buy": "SHIP_MINING_DRONE", "site": "X1-DH7-A2"}],
           "surveyor": [{"ship": "S1", "site": "X1-DH7-A2"}], "transport": ["H1"]},
 "params": {"sites": [{"waypoint": "X1-DH7-B15E", "mode": "SIPHON", "sale": "here"},
                      {"waypoint": "X1-DH7-A2", "mode": "MINE", "sale": "transport", "drift": null}], "burn": true}}
```

**Contract** (command ship plus buyers; its goods may come from running extraction operations, `extraction`):

```json
POST /operations
{"kind": "contract", "ships": {"command": ["SHIP-1"], "buyer": ["SHIP-4"]},
 "params": {"negotiate": true, "max_unit_price": 900, "borrow": 3, "burn": true, "extraction": "auto"}}
```

**Buy into an existing operation** (the guarantee: claimed in the purchase commit, handed over by the dispatcher):

```json
POST /operations/9f2c.../ships
{"ships": {"ship": [{"buy": "SHIP_LIGHT_HAULER", "max_price": 150000}]}}
-> 200 {"added": [{"ship": null, "state": "incoming", "purchase": "p3"}], "operation": {...}}
```

### 2.3 Read, edit, lifecycle

- `GET /operations?status=&kind=&ship=&finished=true&since=&window=`: items: `id, kind, title, status, status_since,
  waiting_on {reason, since, detail}, ships [{ship, role, site, state, lent_from, lent_to, doing}], target,
  net_per_hour, earned, spent` (ledger by actor id including sub-actors), `started_at, finished_at, outcome {status,
  reason}, origin {by: operator|rule|purchase, rule_id}, labels, attention [{code, message, fix}], actions [{label,
  method, path, body}]`. **One status enum**: `starting | running | waiting | paused | done | failed | stopped`;
  `waiting` = running by design but idle (parked probe, trade with no paying route, contract awaiting an offer).
  `stalled` is an `attention` item (`runtime/stalled.py`), not a status.
- `GET /operations/{id}`: item plus `params`, `children` (titles), `loans`, `history` (rounds, cycles, purchases),
  `detail` (kind specific: extraction sites with rates, contract margin, explore frontier).
- `PATCH /operations/{id} {title?, labels?, params?, target?}`: `params` limited to those marked `x-live` (422
  `bad_params` otherwise).
- `PATCH /operations/{id}/sites/{waypoint} {sale?, drift?}`, `DELETE .../sites/{waypoint}?release=` (extraction).
- `POST .../pause`, `.../resume` (idempotent, recursive, ships kept). `DELETE /operations/{id}?release=false`: stop.
  Ships **stay held by default**; `release=true` makes them idle (rules may take them at once). Stopping gives loaned
  ships back to their home, cancels open purchases (ships already bought are held with a reason). Idempotent on
  finished operations.
- `GET /operations/{id}/ships`: members (as in the list item, with `eligible_at`, `doing`).
  `POST /operations/{id}/ships {ships: {role: [entry]}}` adds (existing or `buy`); `POST .../ships/remove {role?,
  ships | count, finish_task?, release?}`; `DELETE .../ships/{ship}?finish_task=&release=` (sugar); `POST
  .../ships/move {to, ships | count, role?, to_role?, site?, finish_task?}`. `finish_task` lets a cyclical copy end its
  task first (`finishing: [...]` in the answer, events as today). All go through the members protocol, so they work
  for every kind that declares the role `live`; otherwise 409 `role_not_live` (fix: stop and start again). Removing the
  last member ends the operation DONE (extraction: the site winds down as `closing.py` does).
- **`replace`**: `replace: true` on `POST /operations` and `.../ships` lets the request take a ship that is the *only*
  member of another operation: that operation is stopped (`stopped: [ids]`, the ship held in between, as `replace.py`
  does). A bigger operation, an incoming or a lent ship is never taken: 409 with the `move`/`remove` fix.
- **Loans** keep their mechanics (`lending.py`). The borrower lists the ship with role `borrowed` and `lent_from`; the
  home operation lists it `working`, `lent_to`; `/fleet/ships` shows `operation_id` = borrower, `home_operation_id` =
  home. A lent ship cannot be removed or moved from either side (409 `ship_lent`, fix: stop the borrower). Params:
  home `lendable` (default true for `copies` kinds), borrower `borrow` (count). Loans end with the borrower; the ship
  rejoins its home, which starts a copy on it as today.

### 2.4 Buying: operations, and buying into operations

A `{buy}` entry creates the operation **record first** (status `starting`) when it has no ship yet, starts the internal
`BuyShips` with `then = Join(operation, role, site)`, and creates the actor when the first ship is handed over (pools
need one ship). That replaces the startup script's "buy, hold, `StartPool`" and its `_adopt` repair. Stopping meanwhile
cancels the order. A kind whose roles are not live (nothing running to add to) waits in `starting` until every bought
ship has arrived. Buying with no operation to work for is itself an operation: `purchase` (`params: {ship_type, count,
..., then: {hold} | {join} | {start}}`; ends DONE with ships idle or held) and `grow` (keep the fleet at a target
count of a type; runs until stopped). Both appear in `GET /operations` (`detail`: `yards`, `sources`, each bought
ship), replacing `/ships/orders`.

### 2.5 Fleet and overview

- `GET /fleet/ships[?state=&operation=&system=]`, `GET /fleet/ships/{ship}`: `{symbol, state, operation_id, role,
  home_operation_id, location, nav, fuel, cargo, eligible_at, held_reason, last_outcome, actions[]}`.
  `POST /fleet/ships/hold|release {ships}` move `idle` <-> `held`; a working ship: 409 with the remove/stop fix.
- `GET /overview`: `{credits, net_per_hour {1h,24h}, ships_by_state, operations_by_status, attention [{code, subject,
  message, fix}], purchases, top_opportunities (each with a prefilled POST /operations body), api_load}`. `attention`
  merges stalled ships/operations, recent failures, idle ships with automation off, rules matching nothing, operations
  `waiting` > 30 min, operations below their target with no way to fill it. Pure composition.
- `GET /actors*`, `/events` (gains `operation.*`), `/health`: read-only/debug.

## 3. Kind mapping

"Live" = the role can change while running, via the members protocol. Many operations of a kind may run unless a limit is
shown.

| Kind | Roles | Backing today | Live roles | Limits / notes |
|---|---|---|---|---|
| `trade` | `ship` (1..) | `MultiShipState(TradeState(rounds=None))` (copies) | `ship` | out-of-work reruns -> `waiting`; `lendable` |
| `scout` | `probe` (1..) | `MultiShipState(ScoutProbeState(balanced=True))` per system (copies) | `probe` | param `system`; shares follow probes with no handoff |
| `extraction` | `extractor`, `store`, `surveyor` per `site`; `transport` | `ExtractionState` | all; an unknown `site` creates it | sites sub-resource |
| `contract` | `command` (1), `buyer` | `ContractPlanState` (diverts running extractions instead of `mine_contract`) | `buyer` joins the plan's next supplier round and may leave after its batch; `command` fixed | `limit_one_running`; `borrow` |
| `gate` | `buyer` (1..) | `BuildGateState` (its lead = first buyer) | `buyer` | `limit_one_per_site`; borrows |
| `explore` | `probe` (1..) | `ExploreState` | `probe` (joins the frontier; the state's `probes` list) | `limit_one_running` (lease `explore`) |
| `survey` | `surveyor` (1..) | `SurveyState` / `SequenceState` of them | no (`role_not_live`) | |
| `station` | `ship` (1..) | `Station` / travel (+ `StayState` with `stay`) | no | `then`, `jump`, `dock` |
| `purchase`, `grow` | none | `BuyShipsState` | n/a | one-shot / target count |
| internal | | `mine`, `deliver`, `fetch_*`, `prospect`, sell | | not operator kinds |

"Live" for the coordinated kinds is new work: each needs `add`/`remove` on its state (contract: new buyers
are given to the plan's supplier builder at the next round and removed after their cycle; gate: `buyers` list; explore:
probes list). Where a removal cannot be safe mid-step the protocol returns `finishing` as for copies.

## 4. Ship states

### 4.1 The enum

| State | Meaning | Today |
|---|---|---|
| `idle` | nobody has it; rules may use it (`eligible_at` while backing off) | no lease, not `held`, no handover, not `reserved`, not `unseen` |
| `working` | an operation holds its lease; `operation_id`, `role`; lent ships add `home_operation_id` | lease holder; `assignments`, pool `ships`, loans |
| `incoming` | bought or being handed over, promised to `operation_id`; cannot be taken | `Handover` record, buyer's lease until `hand_over`, `known_fleet`/`unseen` |
| `held` | kept from automation until an operator acts; `held_reason` (`operator`, `stopped`, `removed`, `handover_failed: ...`) | `DispatcherState.held`, `policy.reserved`, held-after-cancel |

### 4.2 Derivation (`ship_state(symbol)` in the dispatcher)

In order: `handovers[ship]` record, or a purchase whose `known_fleet` has not listed it -> `incoming` (the record also
adds the ship to `held` today, so this check comes first); a lease holder under an operation's top-level actor ->
`working` (`operation_id` = that actor id, `home_operation_id` from `loans`); a lease holder that is no operation (a
debug actor) -> `working`, `operation_id: null`; in `held` -> `held`; else `idle`. `reserved` is migrated into `held`
once. Backoff (`retry_after`) is a field of an idle ship.

### 4.3 Mechanisms (unchanged, renamed in the API only)

- **Leases** stay the exclusion mechanism (`LeaseTable`, store `leases` table in the state's transaction); a
  `LeaseConflict` becomes `ship_in_operation` with a fix.
- **Handover** keeps its protocol (record + held, buyer lets go, deliver, buyer told, record dropped; crash-safe at each
  point). `Then` becomes `Join(operation, role, site)` and `Start(kind, params, role)` (builds an operation through the
  kind's factory); `Hold` stays. A record in `starting` without an actor is a valid `Join` receiver: the first delivery
  builds the actor with the ship. A receiver is resolved through the members protocol only (4.4).
- **Holds** keep `_hold/_release` as the only writers of `held`, plus new `held_reasons`.
- **Replace** keeps `Replacement` and the "held in between" rule.

### 4.4 Members protocol (required)

Every operation state (every top-level kind) implements, on `BaseState`:

```
members() -> list[Member(ship, role, site=None, doing=None)]      # incl. loaned out / borrowed, flagged
roles() -> dict[str, RoleSpec(live, min, max, prerequisites)]
add_members(role, ships, *, site=None, **kw) -> None              # raises AllocationError subclasses with a code
remove_members(role=None, ships=None, count=None, *, finish_task=False) -> Removal(removed, finishing)
```

Implemented by `MultiShipState` (today's `add_ship`/`remove_ships`, `ShipPrerequisites` as `RoleSpec`), `ExtractionState`
(today's `ExtractionControl`: roles, sites, `drift`, `sale` as `kw`), and new small implementations on
`ContractPlanState`, `BuildGateState`, `ExploreState` (they already hold `buyers`/`probes` lists), with
non-live kinds declaring `live: false` per role. A move is `remove_members` on one and `add_members` on the other,
atomic through the dispatcher as `MoveShips` is today. Consequences: `receiver_kind` ("pool" / "extraction"),
`extraction_ops.py` and the pool branches of `handover.py`, `allocation.py` and `pool_views.py` collapse into one
generic path; `HandActor` needs no kind; the operation view's `ships` is `members()`; the conformance test (7, step 3)
runs over every kind. `claims()` stays the lease source and must equal the members plus the operation's other resources.

## 5. Automation

Today `DispatcherPolicy {enabled, rules[JobRule], reserved, rescan_seconds}` is replaced whole by `PUT /policy`. New
model: same evaluation order (list order, first non-declining rule wins; `build` may decline), one rule per resource,
plus **targets**.

```json
{"id": "r1", "name": "probes scout where they are", "enabled": true,
 "match": {"roles": ["SATELLITE"], "frames": [], "ships": [], "system": null, "min_cargo_capacity": null},
 "when": "idle",
 "do": {"join": {"kind": "scout", "role": "probe", "same_system": true},
        "else_start": {"kind": "scout", "params": {}}},
 "limits": {"max_members": null, "max_operations": 4, "max_per_hour": 4}}
```

`do` is exactly one of `{"join": {"operation": id | "kind": k, "role", "same_system"?}}` (a given operation, or any
running one of that kind with room for the role: the one furthest below its target first; `else_start` optionally
starts one), `{"start": {"kind", "role", "params"}}`, `{"hold": true}` (replaces `reserved`). `when` is `idle` today;
the field leaves room for the utility allocator's `rebalance`. `limits` are secondary guards against start storms.

**Targets** (primary): `PATCH /operations/{id} {"target": {"ships": 6, "roles": {"transport": 2}}}`. The dispatcher, on
each scan, counts members plus `incoming` against the target. For each shortfall it first offers idle ships that
match the role's prerequisites (`join`, nearest first; the operation's own `match` optional), and, if the target sets
`buy: {"ship_type": "SHIP_LIGHT_HAULER", "credit_reserve": 20000, "max_price": 150000}`, starts a `purchase` into it
(at most one open at a time). A surplus is never removed automatically (that is the allocator's job). Targets are
checked before rules, so an operation's stated need wins over a generic rule; the operation's `waiting_on` says "below
target: 4 of 6, no idle ship fits" when stuck. Idle-ship offers respect backoff, `held` and `incoming`.

Routes (all under `/automation`): `GET|PATCH /automation {enabled, rescan_seconds}`; `GET|POST /automation/rules`
(`position?`), `GET|PATCH|DELETE /automation/rules/{id}`, `POST /automation/rules/order {ids}`; `POST
/automation/rules/preview` and `POST /automation/rules/{id}/preview` (dry run on the current idle ships and targets:
per ship `would: join|start|hold|decline|no_match`, the operation, the reason); `POST /automation/rescan`. Each change
is one stored edit and nudges the dispatcher. Operations started by a rule carry `origin.rule_id`; deleting the rule
does not stop them. Backoff, `known_fleet` skipping and the infeasible-contract cooldown stay inside the dispatcher.

## 6. Startup script changes (`scripts/startup/`)

It is a front end sending `Dispatcher.execute` with `SetPolicy`, `StartPool`, `AddShips`, `RemoveShips`, `AssignJob`,
`CancelActor`, `BuyShipsOrder(then=HandActor)` and keeps actor ids in its report. Changes:

1. New in-process commands mirroring the routes (`StartOperation`, `AddMembers`, `RemoveMembers`, `MoveMembers`,
   `StopOperation`, `SetTarget`, `SetRule`/`DeleteRule`, `SetAutomation`); `Action.command` carries them; the controller
   reads `code`/`fix` from errors.
2. `phases/trade.py`: `_start_pool` + `_buy` + `_adopt` become `StartOperation(kind="trade", ships={"ship": [{buy}]})`
   and later `SetTarget(trade, ships=N, buy=...)` or `AddMembers(... buy ...)`; no held-then-start window. The `_adopt`
   repair stays one release to heal runs started on old code.
3. `phases/extraction.py`, `late.py`, `command.py`: `AssignJob(extraction)`, `StartPool`, `AddShips` -> `StartOperation` /
   `AddMembers`; `RemoveShips` -> `RemoveMembers`; `CancelActor` -> `StopOperation`. The command ship joining a pool
   becomes a role of the contract/trade choice (`choice.py` unchanged in logic).
4. `policy.py` builds rules (`SetRule`), `reserved` becomes `hold` rules.
5. `observe*.py`, `income.py`: read `operations()` / `fleet_ships()` instead of `actors()`, `pools()`, `assignments`;
   `obs.trade_pool()` is the running `trade` operation labelled `startup`. Operations get `labels: ["startup:<phase>"]`.
6. Resume: old reports hold actor ids = operation ids; the backfill (step 1) covers them. Running single-ship trade/scout
   actors are left alone until restart (they are one-member `copies` operations that cannot take `add` until recreated).
7. Tests: `tests/support/startup.py` world unchanged; `test_startup_*` command/phase assertions change; kill-and-resume
   gains a crash between purchase and first handover.

## 7. Migration plan

Each step merged alone and kept tests green; step 9 removed the old routes. Sizes: S < 1 day, M 1-3 days, L > 3.

1. **Operation records and read model** (M). `DispatcherState.operations` with backfill from running/finished top-level
   actors (id = actor id), `describe()` per state kind, read-only `GET /operations/kinds`, `GET /operations`,
   `/operations/{id}`. Tests: `tests/test_hq_operations.py` (listing, status mapping per kind, history, restart backfill),
   `test_operation_describe.py`, dispatcher crash-replay with records.
2. **Ship states and fleet routes** (S). `ship_state()`; `GET /fleet/ships[/{ship}]`, `/fleet/ships/hold|release` (old
   `/ships*` aliases), `/overview`. Tests: `test_ship_states.py` (idle/working/incoming/held/lent/backoff/replacement),
   extend `test_hq_views.py`, `test_pool_loans.py`.
3. **Members protocol** (L). `members()`, `roles()`, `add_members`, `remove_members` on `BaseState`; implementations for
   `MultiShipState` and `ExtractionState` (wrapping the existing controls), then `ContractPlanState`, `BuildGateState`,
   `ExploreState`; the dispatcher's `receiver_kind`, `extraction_ops.py` and pool branches replaced by the generic path,
   handover `Join` resolves through it. Behaviour of existing routes unchanged. Tests: a conformance suite
   `tests/test_members_protocol.py` run for every kind (add, remove, `finish_task`, move, prerequisites, claims equal
   members, crash replay), per-kind live-add tests in the contract/gate/explore test files, `test_multi_ship_handover.py`
   and `test_dispatcher_allocation.py` re-pointed at the generic path.
4. **Uniform errors** (S). `code`, `fix`, `blocked_by` in `CommandResult` and the HTTP body; kind `needs`/`limits` codes.
   Tests: one HQ assertion per `code`.
5. **Lifecycle and members routes** (M). `pause|resume`, `DELETE`, `/operations/{id}/ships*`, `/sites`, `PATCH`, thin
   wrappers over step 3. Old routes stay as aliases. Tests: port `test_hq_pools.py`, `test_hq_extractions.py` to the new
   routes (one smoke test per old alias).
6. **Start door, buy entries, kinds** (L). `OPERATION_KINDS` (roles, params models, limits), `POST /operations`; `{buy}`
   through `Join` and record-before-actor (2.4); `trade`/`scout` as `copies` pools; `contract` no longer has `mine_contract`: it diverts running
   extraction operations (see "Step 6, contract and extraction" below); `station` absorbs `stay`; `purchase`, `grow`; `mine`, `deliver` internal. Tests:
   `test_operations_start.py` per kind and per limit code, `test_operations_buy.py` with crash replay at every request
   (`assert_crash_safe`: ship never idle or doubly owned), `test_multi_ship_handover.py` for a record without actor;
   replace `test_dispatcher_assign.py` / `_replace.py`.
7. **Automation: rules and targets** (M). Rule model and `/automation/*` routes, policy migration (`reserved` -> `held`),
   preview, `target` on operations and the dispatcher's fill step (idle offers, then `purchase`). Tests:
   `test_dispatcher_control.py` rewritten per rule action, `test_rules_preview.py`, `test_targets.py` (shortfall filled
   from idle, then bought, never two open purchases, crash replay), old stored policy migration.
8. **Startup script** (M). Section 6. Tests: `test_startup_*` updated, live dry run via `scripts/live_smoke.py`.
9. **Removals and docs** (S, done: see "Step 9 as built"). Deleted the old routes and the `Command` variants only they
   served; CLAUDE.md, `docs/code-map.md` and `docs/architecture.md` / `docs/hq-operator.md` describe operations only. Tests: a 404 test per
   removed path (`tests/test_hq_removed_routes.py`).

Steps 1-2 are additive and enough for a read-only UI; 3 is the structural change (no visible behaviour change); 5-7 are
where the operator model appears.

## 8. Open questions (all resolved, 2026-12-15)

1. **Contract `command` role live?** Resolved: fixed (stop and restart); `buyer` is live.
2. **Gate "one per site": key.** Resolved: keyed on the gate waypoint, `params.gate` (default: our system's gate), so
   gates in other systems may run at once.
3. **Target with `buy`: spending guard.** Resolved: a buying target needs `credit_reserve` (required), `max_price`, and
   shows as an `attention` item in `/overview` while it buys. No per-day cap for now.

### Step 1 as built (read model)

- Records: `DispatcherState.operations` (`actors/operations/`; immutable, shared by the dispatcher's state copies, the
  oldest finished ones dropped beyond 200, and 20 for internal actors). Made by the dispatcher's START step (origin
  `rule`), `assign_job` (`operator`) and the handover job start (`purchase`), and by every PLAN step: first all
  finished top-level actors in the store (the backfill; `operations_cursor` then asks only for newer ones; finished
  ones get `started_at` unknown, `finished_at` = last save, history entry `adopted`), then each running actor that
  has none (origin `operator`, also `adopted`) and the changes of unfinished records. Nothing sends a command to the
  dispatcher actor for this: a change on it wakes it and costs a rescan, which changed live timing. So a pause that
  is resumed before any scan is not in the history, and an operator-started actor has no `started_at`. A read brings
  a copy of the records up to date (and sees actors that ended since the last scan), so it is always current.
- Stored `status` is the lifecycle (running, paused, done, failed, stopped); `starting` (no step committed yet) and
  `waiting` (parked by design, or a pool whose ships all wait out of work) are read live. History holds lifecycle
  entries only.
- Read routes: `GET /operations/kinds[/{kind}]` (roles, limits, run mode; no `params_schema`/`needs` yet),
  `GET /operations` (`status`, `kind`, `ship`, `finished`, `include=internal`), `GET /operations/{id}`. Actors that are
  no operator kind (a travel, a fetch) are internal. `net_per_hour`, `earned`, `spent`, `attention`, `actions`,
  `target` and `/overview` come with later steps.

### Step 2 as built (ship states, fleet routes, overview)

- `ship_state()` (`actors/dispatcher/ship_states.py`, pure; `fleet.py` is the dispatcher layer): computed on every read
  from the last scan, the dispatcher's records and the lease table, never stored (nothing grows the dispatcher state
  or wakes its actor). Order as in 4.2: handover record -> `incoming` (`operation_id` = the receiver when it is a pool
  or extraction, `incoming {buyer, to, job, reason}`; the `unseen` / `known_fleet` half of the design needs no check:
  a ship the scan does not list is not in the fleet view at all); lease holder -> `working` (`operation_id` = the
  top-level actor of the holder, `role`/`site` from that operation's members, `operation_kind`); a loan whose borrower
  has not leased the ship yet -> `working` for the borrower with role `borrowed`; `held` or `policy.reserved` -> `held`;
  else `idle`. A lent ship shows `lent`, `home_operation_id` (the pool). Backoff is `eligible_at` on idle ships only.
- Pending replacement (decision): no fifth state. The ship is `working` while the old actor still holds it, then `held`
  (the dispatcher holds it meanwhile); `replacement {cancelling, job}` is set in both, `held_reason` says "replacing ...",
  and release refuses it (409).
- `held_reason` is derived (`reserved`, `stopped` when the last outcome was a cancel, `replacing ...`, else `operator`):
  `removed` and `handover_failed: ...` need stored reasons, which come with step 7 (`held_reasons`).
- `GET /fleet/ships[?state=&operation=&system=]`, `GET /fleet/ships/{ship}` (404 when the scan does not list it): the
  design's fields, with `role` = the role in the operation (the registration role is `registration_role`) and `actions[]`
  (hold an idle ship, release a held one). `POST /fleet/ships/hold|release`: idle <-> held, idempotent; a working or
  incoming ship (and, for release, one being replaced) is 409 `ship_in_operation` / `ship_incoming` with `fix` requests
  (take it out of its pool, stop its operation: today's `/pools/{id}/ships/remove` and `/actors/{id}/cancel`, to be
  repointed at the step 5 routes); unknown ships 404 `unknown_ship`. The body has `ok`, `error_kind`, `code`, `error`,
  `ships`, `fix`; the uniform `CommandResult` form comes with step 4. `/ships/hold|release` and `/ships` are unchanged.
- `GET /overview`: `credits` (cached agent), `net_per_hour {last_hour, last_24h}` (ledger net over the last hour;
  24 h net / 24), `ships_by_state`, `operations_by_status` and `operations` (running operator kinds, with each one's
  ledger net over the last hour), `stalled` counts, `attention`, `api_load` (scheduler stats). `attention` items
  `{code, subject {kind, id}, message, fix [request]}`: `stalled_operation` (fix: stop), `idle_ship` (stalled view's
  ships that are not held; fix: hold), `automation_off` (idle ships and `policy.enabled` false; fix: the full `PUT
  /policy`), `operation_failed` (24 h; fix: GET its detail until the start door can restart it), `operation_waiting`
  (more than 30 min; fix: stop). Left out until the step that provides the data: `purchases` (step 6),
  `top_opportunities` with prefilled `POST /operations` bodies (step 6), rules matching nothing and operations below
  their target (step 7), `net_per_hour` per operation in `/operations` (it is in `/overview` only).


### Step 3 as built (members protocol)

- Protocol: `BaseState` mixes in `MembersProtocol` (`runtime/state/protocol.py`; values and errors in
  `runtime/state/members.py`): `members()`, `roles()` (`RoleSpec(live, min, max, site, prerequisites)`),
  `check_add_members` (a dry run, also used for a handover receiver with no ships), `add_members`, `pick_members`,
  `remove_members -> Removal(removed, copies, finishing)`, `move_members` (within an operation: extraction sites) and
  `dependents` (members that lose their reason to stay: a site's store). They run inside a `Supervisor.update` change
  and check before they mutate (a failed change still commits its copy). `check_add_members` is added to the design's
  list because the dispatcher must refuse a move or an order before it takes anything out or buys anything; `pick_members` because a
  removal by count is picked before the ships are held. The default `members()` is the ship leases as role
  `member_role` (a class attribute: `probe` for scout, `surveyor` for survey), the default roles are none: such an
  actor takes no ships. `describe.members_of` is now `state.members()`.
- `MembersControl` (`actors/members/`) is the one runner: it calls the state's checks, pre-checks the lease table
  (`ShipLeased`), changes the state, leases `tree_claims()`, nudges. `MultiShipControl` and `ExtractionControl` stay as
  typed facades over it (their API and errors are unchanged); `release_copy` moved to `actors/members/release.py`.
  Errors moved to `runtime/state/members.py` (re-exported by `actors.multi_ship`), each with a `code` attribute for
  step 4; new: `RoleNotLive`, `UnknownReceiver`, `ReceiverRefuses`.
- Dispatcher: `receiver_kind`, `extraction_ops.py`, `_pool_control` / `_extraction_control` in handover and the pool
  branches of `allocation.py` are gone; `members.py` (add / remove / move commands, pool and extraction forms over the
  one control) replaces them. `AddShips` and friends now work on any operation with one live role. A handover to an
  actor resolves through `check_add_members` and `member_label()` (`Handed.to` is `pool`, `extraction`, or the new
  `operation`; `HandActor.role` is any string, the receiver validates it). The site commands (`set_extraction_sale`,
  `remove_extraction_site`) are not membership: they stay on `ExtractionControl` in `actors/dispatcher/site_ops.py`.
  `lending.py` was split (`lending_back.py`: giving loans back).
- Kinds: pool (`ship` / `probe`, live, the pool's prerequisites; `lend` and `finish_task` as before). Extraction
  (roles by site; `move_members` is `move_extractors`; `mode`, `sale`, `drift` as keywords, the cache lookups for
  `sell_at` and `drift` moved into the state's add). Contract plan: `buyer` is live (a ship joins before the
  suppliers are built, or during the haul as one more supplier per bought good on the running FulfillContract, its
  hold taken from the fleet); `command` is fixed. (As built in step 3 a buyer left only before the haul started, and
  the plan had `miner` and `hauler` roles; both changed, see "Step 6, contract and extraction".) Gate: every ship is a `buyer`, live; a ship leaving
  mid-batch is `finishing` (`leaving`: no new batch, gone when its batch is taken over, no wind-down batch for it).
  Explore: every ship is a `probe`, live; a joining probe is read in the next planning round (the plan steps back to
  SHIPS), a leaving one is LOST at once (`removed`) and `finishing` while a trip, leg or order of its is running.
  Borrowed (lent) ships of a contract, gate or extraction go back with the loan, not through the protocol.
- Left out: `Member.doing` (no state tracks it), a move from an extraction into another operation in one command
  (the source frees its ships after their cycle, so `move_ships` is for sources that free them at once or through
  their copies), `HandActor` for a record without an actor (step 6).
- Tests: `tests/test_members_protocol.py` runs every kind (add, remove, count, `finish_task`, move, prerequisites,
  claims equal members, receivers, restart: a second supervisor on the same store resumes with the same members and
  leases); live-add tests in `test_contract_borrow.py`, `test_build_gate_borrow.py`, `test_explore_basic.py`.
  `test_multi_ship_handover.py` and `test_dispatcher_allocation.py` already went through the dispatcher commands and now
  take the generic path with no edit.

### Step 4 as built (uniform errors)

- `CommandResult` gains `code`, `fix` (`Fix {label, method, path, body}`) and `blocked_by` (operation / actor ids, or the
  buyer of an incoming ship); `error`, `error_kind` and every other field stay, so no client or test changed. The design's
  `message` is not added: `error` is it. `runtime/control/errors.py`: `failure(error, kind, ...)` builds the result from an
  exception (its `code`, `blocked_by`, `fix` attributes) or a plain message; `code_of` names the types without a code
  (`bad_params` for a validation error, `ship_in_operation` / `resource_held` for a `LeaseConflict`, `unknown_actor`,
  `invalid_request`). `LeaseConflict` now carries `resource` and `holder`; `Conflict` carries `code`, `blocked_by`, `fix`.
- Dispatcher: `actors/dispatcher/refusals.py` (`_Refusals`) turns every failed allocation, order and replace command into
  a uniform result and, for `ship_in_operation`, adds the freeing requests (take it out of its pool, stop its operation:
  still the old routes until step 5) and `blocked_by`. `hq/fleet_conflicts.py` is gone: `Dispatcher.refuse_ships(symbols,
  verb)` (also on `DispatcherControl`) builds the hold / release refusals the same way, and the routes just
  `command_response` it.
- HQ: `hq/errors.py`: `HQError(status, detail, code, fix)` and handlers, so every error body (route 404s, FastAPI's 422)
  has `ok`, `error_kind`, `code`, `error`, `fix`, `blocked_by`, plus FastAPI's `detail` unchanged.
- Codes (status): `unknown_ship` 404, `unknown_operation` 404 (also a handover receiver), `unknown_actor` 404, `unknown_kind`
  404/422, `not_running` 404/409, `not_cached` / `no_cache` / `not_recorded` / `no_event_bus` 404, `ship_in_operation`,
  `ship_incoming`, `ship_already_member`, `ship_not_member`, `not_enough_ships`, `role_not_live`, `not_accepting_ships`,
  `operation_finished`, `already_exists`, `dispatcher_running`, `dispatcher_not_cancellable`, `limit_one_running`,
  `limit_one_per_site` 409, `bad_params` (also the base `AllocationError`), `prerequisites_not_met`, `bad_policy`,
  `invalid_request`, `job_declined`, `no_position` 422, `dispatcher_not_started` / `hq_not_running` 503, `unsupported` 501.
- Limits are enforced now where an operator starts an actor (`StartActor`, so `POST /actors`): `actors/operations/limits.py`
  (`check_limits`: `limit_one_running`, `limit_one_per_site` by the `per` field of the state); `blocked_by` lists the
  running operations and `fix` stops them. Automation's own starts are not checked (they have their own guards).
- Left out until step 6, which has the start door: `needs` on kinds and its codes `no_shipyard`, `no_market_data`,
  `needs_replace`, `ship_lent` (a lent ship surfaces as `ship_in_operation`). The `fix` of a membership error still points at
  the old routes; step 5 repoints it. Tests: `tests/test_hq_errors.py` (one assertion per code, `blocked_by` / `fix`
  contents), code assertions added to `tests/test_hq_actors.py`.


### Step 5 as built (lifecycle and members routes)

- Routes (`hq/routes/operation_lifecycle.py`, `operation_ships.py`, `operation_sites.py`; bodies in
  `hq/operation_bodies.py`): `POST /operations/{id}/pause|resume`, `DELETE /operations/{id}?release=`, `PATCH
  /operations/{id}`, `GET|POST /operations/{id}/ships`, `POST .../ships/remove|move`, `DELETE .../ships/{ship}`,
  `GET /operations/{id}/sites`, `PATCH|DELETE .../sites/{waypoint}`. An unknown id is 404 `unknown_operation` on all of
  them (the dispatcher's own actor and spawned actors are no operations); every refusal has the step 4 body.
- New commands (`runtime/control/operations.py`, handled in `actors/dispatcher/operation_ops.py` and `moves.py`):
  `AddMembers`, `RemoveMembers`, `MoveMembers`, `StopOperation`, `UpdateOperation`. They go through `MembersControl` and
  the state's members protocol and never look at the kind (a role the state does not take is `role_not_live` /
  `not_accepting_ships`). The old pool and extraction commands stay: `MoveShips` is converted to `MoveMembers`
  (`moves.py` holds the one move implementation), the others are unchanged. Pause and resume are `PauseActor` /
  `ResumeActor`; the sites routes are `SetExtractionSale` / `RemoveExtractionSite`.
- Stop: the members that are not lent are held first (so automation never sees them), then the operation is cancelled;
  `release=true` leaves them idle (it also forgets the dispatcher's assignment, whose `_settle` would hold a cancelled
  job's ship). Idempotent on a finished operation (200, no ships). Add lifts a hold, remove holds (`release=true`:
  idle), as the old routes did.
- Every `fix` request now names the new routes: stop is `DELETE /operations/{id}`, taking a ship out is `POST
  /operations/{id}/ships/remove` (offered for any ship whose role is live in its operation, asked of the state's
  `roles()`: extraction ships get it too), also in the `ship_in_operation` refusals, `limit_*` limits, lease conflicts of
  `POST /actors`, the overview's attention items and the `NotReplaceable` messages. Left on the old paths because they
  are not operations: the dispatcher's `pause` fix (`/actors/{id}/pause`) and `PUT /policy` (step 7).
- The old routes (`/pools*`, `/extractions*`, `/actors/{id}/pause|resume|cancel`, `/ships/hold|release|{ship}/assign`)
  work as before; tests of both live side by side (`tests/test_hq_operation_routes.py`, `test_hq_operation_sites.py`,
  the old `test_hq_pools.py`, `test_hq_extractions.py`).
- Deviations: (1) `POST .../ships` takes the flat body `{ships, role?, site?, mode?, sale?, drift?}`, not the design's
  `{ships: {role: [entry]}}` with `buy` entries (those come with the start door, step 6, which needs record-before-actor
  anyway); the answer is the `CommandResult` (`ships`, `finishing`, `state`), not `{added, operation}`. (2) `PATCH`
  changes `title` and `labels` and returns the operation; `params` is 422 `bad_params` (no kind has a params model with
  `x-live` fields before step 6) and `target` is 501 `unsupported` (step 7). (3) `PATCH .../sites/{w}` takes `sale`
  only (`drift` is set when the ships join; there is no live change for it), unknown fields are 422. (4) `POST
  .../ships/move` without `to` moves ships to another `site` of the same operation (extractors, after their cycle).
  (5) No `POST .../sites`: a site is made by adding extractors with a `site` (and `mode`). (6) `GET .../sites` is
  the extraction's own site view (404 `no_sites` for a kind without them). (7) A stopped operation's `finishing`
  is not reported (stop waits for the cancel).


### Step 6, contract and extraction (as built so far)

Replaces "`contract` absorbs `mine_contract`" (the `wait_for_crew` setting is gone too): there is no `mine_contract`
job and the contract plan has no `miner` / `hauler` roles and no mining `MultiStepSupplier`. A contract's goods that
no market sells, or that running operations yield cheaply, come from the extraction operations that already run:

- **Rule** (`actors/contract_plan/sourcing.py`, pure, documented, `tests/test_contract_sourcing.py`): job / plan param
  `extraction`, `auto` (default) or `never` (buy only). Per good, once, before accepting: the buy-only plan costs
  units x price (+ 2-way antimatter of the jumps per round for a seller in another system) and takes rounds x round
  trip. An operation yielding the good is used only if its opportunity cost (its normal profit per second over the time
  it would be diverted, at least the units' own net value, + 2-way jump antimatter per trip when far) is below the cost
  of buying the same units; it supplies at most what it yields within the window (2 x the buy-only time, at least 10
  min) after its lead; the cheapest first; the remainder is bought at once. No known price: extraction only.
- **Mechanism**: a `Diversion` claim on `ExtractionState` (`actors/extraction/diversion.py`), set by the dispatcher on
  the plan's request (`diversion_request` / `claim_diversion` / `diversions_granted` on `BaseState`, in
  `runtime/state/diversions.py`, mirroring `ship_request` / `offer_ships`) and cleared by the plan after the haul, by
  lapse (window, ended holder) or `release_diversion`. The operation's legs deliver the good to the drop-off
  (DeliverContract) before selling the rest; no ship hands anything to a sibling. FulfillContract counts the claims'
  outstanding units as pipeline (`ContractState.diverted`).
- **Operations in other systems** (`actors/contract_plan/xsys.py`): candidates are the running extraction operations
  of the plan's system and of every system the cached gate links join to it (`reachable_links`: `known_links`, up to 3
  jumps; `route_between`: `jump_path` there and back, so no cached built gates, no candidate). Such an option carries
  `jump_cost` = the ANTIMATTER of a round trip, both ways, every jump (the rule's unchanged 2-way term, per delivery
  trip of `hold` units), and its lead includes the flight to its gate, the jump cooldowns (as time) and the flight on
  to the drop-off. The `Choice` / `DiversionItem` / `Diversion` carry `cross`, `via` (gates jumped to in turn) and
  `back`; the operation still delivers itself: `DeliverContract` runs TravelTo `allow_jump` + `via`, delivers, then
  (still `allow_jump`, `via=back`) returns to `home`, where it started (the site), before the leg sells the rest.
  Escape fuel and cooldowns are TravelTo's / JumpTo's. The buy side stays in the plan's system (buyers do not jump;
  `BuyOption.jump_cost` stays in the rule for a seller elsewhere). Budget: ANTIMATTER is bought by `JumpTo` as a plain
  step purchase (ledger kind JUMP) and is not a budget spender (like fuel and trade working cash it is not claimed);
  the rule already prices it into the comparison, so a dear jump keeps the operation out.
- **Buyers leaving the haul**: `remove_members` during the haul marks the buyer `leaving`
  (`ContractState.leaving`); its supplier's batch finishes, then it is `gone` (lease released, no wind-down batch);
  an idle buyer is `gone` at once. `Removal.finishing` lists the ones still working.
- Left for the rest of step 6: the start door `POST /operations` and `OPERATION_KINDS` params models, `{buy}` entries,
  `station` / `purchase` kinds.

### Step 6 as built (start door, buy entries, kinds)

- Kinds: `OPERATION_KINDS` (`actors/operations/kinds.py`, `KINDS` is its old name) gives each kind its roles (with
  `prerequisites`), `limits`, `run_mode` and a params model (`actors/operations/params.py`, pydantic: `extra=forbid`,
  `x-live` on the fields `PATCH` may change). `GET /operations/kinds[/{kind}]` serves `params_schema`, `live_params`,
  `startable`, role prerequisites and `needs` (`needs.py`, read from the cache now: `{what, ok, code, fix}`). The jobs
  registry is unchanged (a kind's job has the kind's name; `JOBS` is what the dispatcher's rules still use).
  Live: trade `min_profit`, `credit_reserve`, `price_max_age`, `burn`; scout `refresh`; gate `credit_reserve`,
  `max_unit_price`; explore `credit_reserve`, `max_probe_price`. Extraction, contract, survey and station have none.
- `POST /operations` = `StartOperation` (`runtime/control/operations.py`; `actors/dispatcher/start.py`): `{kind, ships:
  {role: [entry]}, params, title?, labels?, replace?}`, 201 with the operation view and `Location`. Entry: `"SHIP"`,
  `{ship, site?, mode?}` or `{buy: {type, count, site?, mode?, shipyard?, system?, max_price?, credit_reserve?,
  delivery?, deliver_to?, time_value?}}` (also flat as in 2.2: `{"buy": "SHIP_TYPE", "count": 2}`). Checked in this
  order, before anything is bought, cancelled or started: kind and params (`unknown_kind` 422, `bad_params` 422),
  roles and counts (`role_full`, `role_not_live` 409), ships known (`unknown_ship` 404), prerequisites
  (`prerequisites_not_met` 422), limits (`limit_one_running`, `limit_one_per_site`: pending starts count), needs
  (`no_market_data`, `no_shipyard` 409, each with a `fix`; a `buy` with a named `shipyard` is not checked against the
  cache), then who holds the ships (`replaceable()`: `ship_in_operation` with the freeing requests, `needs_replace`
  409 with the same request plus `replace: true`; with `replace` the single-ship holders are stopped, their ships
  held in between, as in `replace.py`).
- Starting is one state: a copies kind (trade, scout) is a `MultiShipState` pool over all the ships (trade template
  `TradeState(rounds=None)`; scout: the first probe's `scout_job` state, balanced, so every copy re-cuts its share),
  any other kind is its job factory over a lead ship with the others named in the job's params (`roles.py`: contract
  `buyers`, gate `buyers`, explore `probes`, extraction `sites` with each site's extractors, store,
  surveyor, and `transports`). So there is no half-started operation. `station` with `stay: true` runs the `stay` job
  (the `stay` job stays registered as the alias).
- Buy entries: with ships of ours the operation starts and one `BuyShipsOrder` per entry follows, `then =
  HandActor(operation, role, site, mode)` (the existing handover machinery; recorded in
  `DispatcherState.operation_orders`, dropped when the orders end). With only buy entries the operation is a record
  `starting` plus a `PendingStart` in `DispatcherState.starts` (`actors/operations/pending.py`), its id preassigned;
  `then` may name it (`receiver_label` knows pending starts); the first ship handed over builds the actor with that id
  (`_first_delivery`, `Handed.to = "operation"`, the built state on the handover record so a crash completes it), later
  ones join through the members protocol. Stopping a pending operation cancels its orders and ends the record
  `stopped`; orders that end without a ship fail it (`_expire_pending`). `actor_ids` of the answer lists the operation
  and its orders.
- `PATCH` `params`: `actors/operations/live.py` checks the names (`x-live`) and values against the model and applies
  them through `Supervisor.update` to the operation and a pool's template and running copies, field validation of the
  state included (seconds become a timedelta); anything else is 422 `bad_params`, a finished operation 409 `not_running`.
- Deviations: (1) `purchase` is not startable (`POST /ships/buy` stays; `grow` is not built). (2) `contract` has the roles `command` and `buyer` and the param `extraction` (`auto` | `never`) of the
  contract-extraction work; `mine_contract` and the `miner` / `hauler` roles are gone. `role_not_live` is no longer
  reachable from `POST` (no non-live role without a maximum is left); the code stays for buys into running operations. (3) `station` and `survey` take one ship (`max: 1`), not 1..; their roles are not live. (4) A buy-only start of
  a non-pool kind buys the kind's required role only (extraction: `extractor`; contract: `command`; the other roles
  join once it runs). (5) A bought ship's extraction `sale`/`drift` come from nowhere (only `mode`): set `sale` later with
  `PATCH .../sites`. (6) `limit_one_per_site` for a pending start compares `params.gate` as given (an unset one
  matches only another unset one). (7) The needs are `trade` (a priced market), `scout` (cached waypoints), `gate` (a
  cached jump gate) and the shipyard of each `buy`; other kinds declare none. (8) A crash between a start's order and
  `operation_orders` recording it leaves the order running but not stoppable with the operation (its ships are then held
  with the reason). (9) `unknown_kind` is 422 on `POST` (404 on `GET .../kinds/{kind}`). (10) The old routes (`POST
  /actors`, `/pools`, `/ships/buy`, assign) are untouched. Tests: `tests/test_operations_start.py` (one case per code,
  per kind), `test_operations_buy.py`, `test_operations_buy_crash.py` (a crash at every request: ship never idle or
  owned twice, one operation), `test_operations_kinds.py`.


### Step 7 as built (automation: rules and targets)

- **Rules** (`actors/automation/rules.py`; stored in `DispatcherPolicy.rules`, so the policy and `PUT /policy` carry
  them): `{id, name, enabled, match {roles, frames, ships, system, min_cargo_capacity}, when: "idle", do, limits}` with
  `do` exactly one of `join {operation | kind, role?, same_system?}` (+ `else_start`), `start {kind, role?, params}`
  (`kind` is a job of the registry, which has the operation kinds' names), `hold`. Limits: `max_members` (a join is
  skipped for an operation that has that many), `max_operations` (running operations whose origin names the rule),
  `max_per_hour`. First rule that does not decline wins, list order, per idle ship (`actors/dispatcher/choose.py`);
  a started operation's `origin` is `{by: rule, rule_id}`. A join picks, among running operations (unpaused, one step
  committed) that take the ship per their own members protocol (`check_add_members`), the one furthest below its
  target, then the smallest; START adds the ship through `MembersControl` (one change on that operation; a refusal
  holds the ship back for a minute; a replay after a crash that already joined it is a no-op).
- **Same limit checks as `POST /operations`**: a rule's start is built, then `check_limits` (`limit_one_running`,
  `limit_one_per_site`, pending starts counted) must pass, else the rule declines for that ship.
- **Old form and ids**: the old `JobRule` (`job`, `roles`, `frames`, `ships`, `params`) is accepted (also in stored
  policies and `HQ_INITIAL_POLICY`) and becomes `match` + `do.start`; `JobRule` is the `Rule` class. A rule without
  an id gets `r<position>` from the policy (stable, so the startup script's "same policy" comparison holds); the
  routes make an 8-character id. `Rule` has read-only `job`, `roles`, `frames`, `ships`, `params` properties.
- **Hold rules and `reserved`**: a `hold` rule keeps the matching ship from the rules after it; the fleet view shows
  it `held` with reason `hold rule` (the first enabled matching rule is a hold). The legacy `policy.reserved` list is
  not migrated into hold rules (step 9 removed `reserved`: a hold rule does it).
- **Routes** (`hq/routes/automation.py`): `GET|PATCH /automation` (`enabled`, `rescan_seconds`; null rescans only on
  events), `POST /automation/rescan`, `GET|POST /automation/rules` (201 + `Location`; `position`), `GET|PATCH|DELETE
  /automation/rules/{id}` (PATCH replaces each field given as a whole), `POST /automation/rules/order {ids}`, `POST
  /automation/rules/preview` (a draft rule `{rule, position?}`, or no body: every idle ship) and `POST
  /automation/rules/{id}/preview`. Every edit is one `Supervisor.update` of the stored policy, validated as a whole
  first, then a rescan. No pause/resume routes (the design has none: `enabled` does it). `PUT /policy` / `GET /policy` were removed in step 9. Commands: `AddRule`, `UpdateRule`,
  `DeleteRule`, `OrderRules`, `SetAutomation` (`runtime/control/automation.py`).
- **Preview** (`actors/dispatcher/preview.py`): per idle ship `would` = `start | join | hold | decline | no_match`
  (+ job / operation / role) from the same `decisions()` the dispatcher uses, over the policy with a draft inserted;
  `targets` lists the next fill. Nothing is started, joined, bought or stored.
- **Targets** (`actors/automation/targets.py`, `actors/dispatcher/fill.py`, `targets.py`): `PATCH /operations/{id}`
  `target: {ships?, roles?, buy?}`, `{}` removes it; `buy: {ship_type, credit_reserve (required), max_price?,
  shipyard?, system?}` (`shipyard` / `system` are additions). Kept in `DispatcherState.targets` while the operation
  runs (dropped when it ends); shown as `target` on `GET /operations[/{id}]` with `members`, `shortfall` (role ->
  missing) and `message`. On each scan, before the rules, an operation below its target (members, plus ships being
  handed over, per role; the total's shortfall goes to the operation's first live role) gets an idle ship that fits
  (its own members protocol; a system it already works in first, then by name), else, with `buy`, one `BuyShips` order
  for the whole shortfall with `then = HandActor(operation, role)` (the existing handover; recorded in
  `operation_orders`, so stopping the operation cancels it). At most one open purchase per target; one that ends
  skipped (reserve, price) or failed sets `last_error` and blocks the next for 10 minutes. A surplus is never
  removed. Errors: 404 `unknown_operation`, 422 `bad_target` (also unknown roles, `buy` without `ships`/`roles`),
  409 `role_not_live` (an operation that takes no ships while running, e.g. `station`), `no_shipyard` (buy type sold
  nowhere known), `not_running`. A pending start (no actor yet) takes no target.
- **Attention** (`hq/attention.py`): `target_buying` (a purchase is open), `target_cannot_buy` (the last purchase did
  not go through, with the reason), `target_below` (no idle ship fits, nothing to buy with), each with a fix that
  clears the target; the automation-off fix is now `PATCH /automation {"enabled": true}`. No daily spending cap.
- Not done: rules matching nothing as an attention item; `waiting_on` does not say "below target" (the target's
  `message` does); preview is not available for targets beyond the first fill; `held_reasons` stay derived.
- State and crash safety: `DispatcherState` gains `targets`, `pending_rule`, `pending_join`, `pending_target`. PLAN
  stores its choice, START carries it out; a purchase's actor id is fixed in PLAN, so a replay of START never opens a
  second one. Tests: `tests/test_automation_rules.py` (one case per route and code), `test_automation_dispatch.py`,
  `test_rules_preview.py`, `test_targets.py`, `test_targets_crash.py` (a crash at every request while a target is
  filled by a purchase), the old-policy migration in `test_automation_rules.py`.


### Step 8 as built (startup script)

The controller (`scripts/startup/`) still is a front end that sends `Dispatcher.execute` commands; what it sends now:

- **Trade pool**: the first cargo ship is the buy entry of `StartOperation(kind="trade", ships={"ship": [{buy}]},
  params={credit_reserve: trade_reserve}, labels=[startup, startup:TRADE])`: a record plus `DispatcherState.starts`
  until the ship arrives, no held ship between purchase and `StartPool`. Later ships: `AddMembers(buy=[...])`
  (new, see below). A cargo ship no actor holds (an older run bought it held) starts the pool with
  `StartOperation(ships={"ship": [ship]})`. A pending pool is waited for (`Observation.pending(kind)`: an operation
  `starting` with no actor); one with no running order and no incoming ship after `buy_retry` is stopped
  (`StopOperation` drops the record) and started again. The EARN pool is the same start over the free haulers.
  `_adopt` (a cargo ship no actor holds joins the pool) stays, now as `AddMembers(ships)`.
- **Extraction**: `StartOperation(kind="extraction")` with the crew by role (`crew.start_command`): every site named
  `auto`, told apart by the entry's `mode` (`roles._spec`: with two specs of one waypoint the mode decides), the
  transports as role `transport`. Crew ships still in the trade pool are taken out first with `RemoveMembers`
  (held; the start lifts the hold); a survey tour in the way is stopped with `StopOperation`.
- **Command ship**: `AddMembers` to join the pool, `RemoveMembers(release=True)` to leave it for contracts.
- **Rules**: `policy.desired_policy` builds the wanted rules (ids `startup-contract`, `startup-stay-<yard>`,
  `startup-scout`, `startup-survey`); `rules.rule_commands` diffs them against the stored policy and sends `AddRule`,
  `UpdateRule`, `DeleteRule`, `OrderRules`, `SetAutomation(rescan_seconds)`. A wanted rule equal to a stored one (ids
  and the empty name aside) keeps it, so rules stored by an older controller (`r1`, `r2`, ...) are not touched until
  a phase really changes them; adds come before deletes. `contract` kept `credit_floor = trade_reserve` (now the budget's `working_cash`, docs/design/budget.md); the trade
  pool keeps `credit_reserve = trade_reserve` (lean rounds). No `hold` rules and no `reserved` (the script never used
  it).
- **Labels**: operations the run starts carry `startup` and `startup:<phase>`; the trade pool, extraction and gate
  found without the label (an older run's, and the gate, started with `StartActor`) get it once
  (`phases/labels.py`, `UpdateOperation`, quiet).
- **New in the dispatcher**: `AddMembers.buy` (`BuyDetail` entries, `ships` optional but one of them is required):
  one `BuyShipsOrder` per entry with `then = HandActor(operation, role, site, mode)`, recorded in `operation_orders`
  (stopping the operation cancels them); the design's "buy into an existing operation" without the HQ route (the
  route still takes ships only). `roles._spec` disambiguation by mode (above).
- **Deviations**: (1) No `SetTarget` for the pool: a target counts a ship on loan as missing (`counts` skips `lent`
  members) so every loan of a contract or the gate would buy a ship, and a target takes idle haulers (the extraction
  fleet's stores, bought before the extraction starts); the refill stays the controller's, with its pacing
  (`purchase_wait`: credits above the reserve, a scan after the last order, `buy_retry`), now through `AddMembers(buy)`.
  (2) The gate is still `StartActor(BuildGateState)`: it has no ship of its own (it borrows), and `StartOperation`
  needs a lead ship (its role `buyer` needs 1). (3) Probes, the fleet (`BuyShipsState(fleet_target)`) and the one-off
  reads are `StartActor` too: `purchase` is not a startable kind and `grow` does not exist. (4) `obs.trade_pool()` still
  finds the pool by its state, not by the `startup` label (an older run's pool has none until it is labelled).
  (5) A rule edit does not clear `DispatcherState.held` as `SetPolicy` did; ships the script holds (crew taken from
  the pool, a stopped survey tour) are released by the extraction start, or stay held when it is skipped.
  (6) `StartOperation(trade)` is refused (`no_market_data`) while no market in the system has prices; the old
  `StartPool` was not, so TRADE waits for the scouts' first read (the retry is paced by `buy_retry`).
- **Resume**: no stored shape changed (`Progress`, pool and extraction states, handover and order records, the
  policy). `tests/test_startup_resume.py` builds stores with a snapshot of the old controller
  (`tests/support/old_startup/`: SetPolicy, StartPool, AssignJob, StartActor(BuildGate), BuyShipsOrder), kills it
  at five points (a cargo ship bought held with no pool yet, a pool of two, the extraction started, BuildGate
  running, a refill order running), rewrites the stored policy into the pre-rules form, and finishes the run with
  the new controller: same fleet, one pool, one extraction, one gate, a complete gate, no failed decision. The
  snapshot was removed in step 9 with the old commands.
- Tests: `test_startup_{trade,refill,decisions,choice,run}.py` assert the new commands; `test_startup_rules.py`,
  `test_operations_add_buy.py` (buy into a running operation, two `auto` sites).


### Step 9 as built (removals)

Breaking changes, no migration: a store written before step 9 is not guaranteed to load (a fresh agent starts on this
code); stored policies in the old rule form, `reserved`, the `stay` job and `replacements` are gone for good.

- **Routes removed**: `/pools*`, `/extractions*` (moved under `/operations/{id}/ships*` and `/sites`),
  `POST /actors/{id}/pause|resume|cancel` (`/operations/{id}/pause|resume`, `DELETE`), `POST /commands`,
  `/ships/hold|release` and `/ships/{ship}/assign` (`/fleet/ships/hold|release`, `POST /operations`), `GET /ships`
  (`/fleet/ships`), `GET|PUT /policy` (`/automation`), `GET /jobs` (`/operations/kinds`), `POST /dispatcher/rescan`
  (`POST /automation/rescan`). `tests/test_hq_removed_routes.py` asserts each is 404.
- **Kept, and why**: `GET /actors`, `/actors/{id}`, `/actors/stalled` and `GET /leases` (low-level reads for
  debugging; no operation view shows non-operation actors or non-ship leases); `POST /actors` (the only HTTP way to
  start an actor that is no operation kind: fetches, a bare travel, `buy_ships`, test actors; the state is JSON);
  `GET /explore` (a read view with no operation equivalent); `POST /ships/buy` and `GET /ships/orders` (a purchase
  handed to a job or a hold has no start-door form; `then` naming an operation is the same as `POST
  /operations/{id}/ships` with `buy`, which the route now takes too).
- **Commands removed**: `StartPool`, `AddShips`, `RemoveShips`, `MoveShips`, `AssignJob`, `AddExtractionShips`,
  `RemoveExtractionShips`, `MoveExtractors`, `SetPolicy`, with their dispatcher handlers, the pool views
  (`pools()`, `pool()`, `candidates`), `ships()`, `policy()`, `jobs()`, the `Replacement` records
  (`DispatcherState.replacements`; `StartOperation(replace)` stays) and `ReplacementView`. `DispatcherState` and
  `DispatcherPolicy` ignore the dropped fields. `_build_job(name, params, ship)` replaces `AssignJob` as an internal
  parameter object. Kept: `PauseActor`, `ResumeActor`, `CancelActor`, `StartActor` (what the operation routes and
  the startup script call), `HoldShips`, `ReleaseShips`, `SetExtractionSale`, `RemoveExtractionSite`.
- **Aliases removed**: `policy.reserved` (a `hold` rule), the `JobRule` name and its old constructor form (`Rule`
  takes `match` / `do`; `Rule.starting(kind, ...)` is the short form), the `stay` job (`station` with `stay: true`),
  `KINDS` (`OPERATION_KINDS`). The startup script's rules are built as `station` + `stay`.
- **Tests**: `tests/support/old_startup/` and its snapshot resume are gone; `test_startup_resume.py` kills and
  resumes the current controller. `test_hq_pools.py`, `test_hq_extractions.py`, `test_dispatcher_replace.py` were
  deleted; the others moved to the operation routes and commands (`start_pool` in `tests/support/allocation.py`
  starts a pool of test actors directly for tests that need one).
- `runtime/control/supervisor_control.py` is under 150 lines.
