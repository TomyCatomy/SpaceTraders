# Operations: the operator-facing model (design, 2026-12-15)

Status: proposal, no code changed. Breaking changes are accepted. Basis: `docs/usability-review.md`, `docs/hq-operator.md`,
the roadmap's "Ship allocation by utility", and the code of `hq/routes/*`, `runtime/control/*`, `actors/dispatcher/*`,
`actors/jobs/*`, `actors/multi_ship/*`, `actors/extraction/*`.

## 0. Summary and where the agreed direction is refined

An **operation** is the only thing an operator starts, lists, pauses, changes and stops. Everything else (pools, jobs,
assignments, extractions, orders, stays) becomes either an operation kind or an internal detail. Four refinements to
the agreed direction, each forced by the code:

1. **The operation id is the actor id** of its top-level actor (ids are preassignable: `BaseState.actor_id` has a
   default factory, nothing more). No second id space, `GET /actors/{id}` remains the debug view of the same thing, and
   the ledger, leases, events and stored startup reports already speak that id. The *record* (title, kind, roles,
   params, origin, history) lives in `DispatcherState.operations`, so that an operation can exist before its actor
   (see 2.4: buy-into-new-operation) and survive as history after it.
2. **A kind is a registered job with roles.** `JOBS` (a name and a per-ship factory) grows into `OPERATION_KINDS`:
   name, description, params model (pydantic, so JSON Schema is free), roles (min/max/live-add/prerequisites), a
   `build(ships_by_role, params, context)` factory and a `describe(state)` hook for title/status/waiting_on. The
   dispatcher's job rules and the operator door call the same factory, so there is one code path and one set of
   declines.
3. **Single-ship work is a one-member operation** *without* making every kind a pool. Kinds that are naturally
   per-ship and repeating (`trade`, `scout`) become pools of N (a pool of 1 is the normal case). Kinds that are one
   plan with a lead ship and helpers (`contract`, `gate`, `explore`, `station`, `survey`) stay single actors with
   roles and no live add. Extraction keeps its own roles per site.
4. **"Held" disappears as an operator concept** except as one of four ship states (section 4); `reserved`, the
   `held` list, and `assignments` collapse into one derivation.

Internals stay separate (pool, extraction, plan actors). One optional internal unification is proposed in 4.4.

## 1. Concepts and glossary

- **Operation**: one running (or finished) business: kind, title, ships by role, params, status, net/h. Id = actor id.
- **Kind**: what sort of business (`trade`, `contract`, ...); has a params schema, roles and prerequisites.
- **Role**: what a ship does inside an operation (`ship` in a trade; `extractor`, `store`, `surveyor`, `transport`
  per site in an extraction; `lead`, `buyer`, `miner`, `hauler` in a contract). A kind with one role calls it `ship`.
- **Ship state**: `idle | working | incoming | held` (section 4). A working ship has `operation_id` and `role`.
- **Rule** (automation): "when a ship matching X is idle, join operation Y / start operation of kind Z / hold it".
- **Loan**: a ship working in operation B on behalf of operation A (`home_operation_id` A).
- **Purchase**: a `{buy: ...}` ship entry, or the one-shot kind `purchase`. Not a noun the operator manages.

Old term -> new:

| Old | New |
|---|---|
| job (`/jobs`, `JobRule.job`, `AssignJob`) | operation kind (`/operation-kinds`); `JOBS` is internal, becomes `OPERATION_KINDS` |
| actor, `POST /actors`, `StartActor` | internal; `GET /actors*` stays read-only debug; the operation id *is* the top-level actor id |
| pool (`StartPool`, `/pools`) | a `trade` or `scout` operation with N members; `MultiShipState` internal |
| extraction (`/extractions`) | operation of kind `extraction`; sites are a sub-resource |
| order / `BuyShipsOrder` / `/ships/orders` | `{buy: ...}` ship entry; one-shot `purchase` operation when no operation is wanted; `BuyShips` internal |
| station / stay (jobs) | kinds `station` (travel, optionally stay) |
| held (list), reserved (policy), leased, claimed (handover), idle | ship states `held`, `incoming`, `working`, `idle` (4.1) |
| hold / release | `held` <-> `idle` (`POST /ships/hold|release`, unchanged) |
| assign (`/ships/{s}/assign`, `replace`) | `POST /operations` (+ `replace`) or `POST /operations/{id}/ships` |
| cancel | stop (`DELETE /operations/{id}`); `CANCELLED` is the status `stopped` |
| policy / `JobRule` / `SetPolicy` | rules (section 5), editable one by one |
| loan, lend, borrow, `ship_request` | loan (kept; visible per member), `borrow` param stays on `contract`, `gate` |
| handover, `Then`, `HandJob/HandHold/HandActor` | internal; operator says `then` = start / join / hold (same shape in rules) |
| lease, `claims()`, `known_fleet`, `unseen` | internal (the mechanism behind ship states) |
| `held_by`, `assignment.actor_id` on `/ships` | `operation_id`, `role`, `home_operation_id` |
| stalled / parked | `attention` item `stalled`; parked actors show as status `waiting` with `waiting_on` |
| `replace: true` | kept, defined precisely (2.3) |

## 2. Resource model and routes

Resources: `kinds`, `operations` (with `ships` and `sites` sub-resources), `ships` (fleet), `rules`, `overview`.
Reads of markets, prospects, ledger, requests, events, health are unchanged. All writes return the new operation view
(or ship view) and set `Location` on 201. Verbs: POST create/act, PATCH edit, DELETE remove/stop, never `POST .../remove`
except for bulk ship removal (a body is needed). Removed: `/commands`, `/ships/{ship}/assign`, `/pools*`,
`/extractions/{id}/ships*`, `/extractions/{id}/sites*`, `POST /actors`, `/actors/{id}/pause|resume|cancel`,
`/ships/buy`, `/ships/orders`, `/explore`, `PUT /policy`, `/jobs`, `/leases` (folded into `/ships`, `/actors` debug).

### 2.1 Discovery

`GET /operation-kinds` -> list; `GET /operation-kinds/{kind}`:

```json
{"kind": "trade", "title": "Trade", "description": "Buy low, sell high from cached prices until no route pays.",
 "roles": {"ship": {"min": 1, "max": null, "live_add": true,
                    "prerequisites": {"min_cargo_capacity": 1}, "description": "A ship with a hold."}},
 "params_schema": {"type": "object", "properties": {"min_profit": {"type": "integer"}, "credit_reserve": {"type": "integer"},
                   "burn": {"type": "boolean", "default": true}, "cross_system": {"type": "boolean", "default": false}}},
 "needs": [{"what": "cached prices", "ok": true}, {"what": "a priced market in the ship's system", "ok": false,
            "fix": {"method": "POST", "path": "/operations", "body": {"kind": "scout", "ships": {"probe": ["<probe>"]}}}}],
 "singleton": false, "visibility": "operator"}
```

`needs` is evaluated now (the hidden prerequisites of the usability review: scouted markets, a cached gate, a known
yard). Each unmet item carries a `fix` request. `?include=internal` lists kinds hidden from forms.

### 2.2 Start

`POST /operations {kind, ships: {role: [entry]}, params, title?, labels?, replace?}` -> 201, the operation view.

A ship entry is `"SYMBOL"`, `{"ship": "SYMBOL", "site": "<waypoint>"}` (extraction roles that belong to a site) or
`{"buy": "SHIP_TYPE", "count": 1, "site"?, "shipyard"?, "system"?, "max_price"?, "credit_reserve"?, "delivery"?,
"deliver_to"?, "time_value"?}`; `count` expands the entry (a list of `count` ships in purchase order, as `then` lists do
today). Validation is complete before any request or credit is spent: kind, params against the schema, every existing
ship known and meeting the role's prerequisites, `buy` types sold somewhere (else 422 `no_shipyard` with the scout fix).

Errors, one shape everywhere (`error_kind` keeps today's mapping 404/409/422/503/501):

```json
{"ok": false, "error_kind": "conflict", "code": "ship_in_operation",
 "message": "SHIP-3 works in operation 9f2c... (trade, 3 ships)",
 "fix": [{"label": "move it", "method": "POST", "path": "/operations/9f2c.../ships/move",
          "body": {"ships": ["SHIP-3"], "to": "<operation id>"}},
         {"label": "take it out first", "method": "DELETE", "path": "/operations/9f2c.../ships/SHIP-3"}],
 "blocked_by": []}
```

`code` values: `unknown_kind`, `bad_params`, `unknown_ship`, `prerequisites_not_met`, `ship_in_operation`,
`ship_incoming`, `ship_lent`, `no_shipyard`, `no_market_data`, `kind_not_live`, `role_full`, `singleton_running`,
`needs_replace`, `operation_finished`. `blocked_by` lists unmet `needs` with their fixes (503/422 become next steps).

Examples.

**Trade with 3 ships** (one ours, two bought; the bought ones can never be taken by the dispatcher in between):

```json
POST /operations
{"kind": "trade", "title": "Home trade",
 "ships": {"ship": ["SHIP-1", {"buy": "SHIP_LIGHT_HAULER", "count": 2, "credit_reserve": 20000}]},
 "params": {"credit_reserve": 20000, "burn": true}}
-> 201 {"id": "9f2c...", "kind": "trade", "title": "Home trade", "status": "starting",
        "waiting_on": {"reason": "2 ships being bought", "since": "..."},
        "ships": [{"ship": "SHIP-1", "role": "ship", "state": "working", "doing": "buying FUEL at X1-A-B2"},
                  {"ship": null, "role": "ship", "state": "incoming", "buy": "SHIP_LIGHT_HAULER", "purchase": "p1"},
                  {"ship": null, "role": "ship", "state": "incoming", "buy": "SHIP_LIGHT_HAULER", "purchase": "p2"}],
        "net_per_hour": null, "started_at": "...", "origin": {"by": "operator"}}
```

**Extraction with 2 sites** (site facts in `params.sites`, per-ship site on the entry):

```json
POST /operations
{"kind": "extraction",
 "ships": {"extractor": [{"ship": "D1", "site": "X1-DH7-B15E"}, {"ship": "D2", "site": "X1-DH7-B15E"},
                         {"ship": "D3", "site": "X1-DH7-A2"}, {"buy": "SHIP_MINING_DRONE", "site": "X1-DH7-A2"}],
           "surveyor": [{"ship": "S1", "site": "X1-DH7-A2"}], "transport": ["H1"]},
 "params": {"sites": [{"waypoint": "X1-DH7-B15E", "mode": "SIPHON", "sale": "here"},
                      {"waypoint": "X1-DH7-A2", "mode": "MINE", "sale": "transport", "drift": null}],
            "burn": true}}
```

**Contract** (lead plus helpers; borrowing from trade operations stays a param):

```json
POST /operations
{"kind": "contract", "ships": {"lead": ["SHIP-1"], "buyer": ["SHIP-4"]},
 "params": {"negotiate": true, "max_unit_price": 900, "borrow": 3, "burn": true}}
```

**Buy into an existing operation** (the guarantee: claimed in the purchase commit, handed over by the dispatcher):

```json
POST /operations/9f2c.../ships
{"ships": {"ship": [{"buy": "SHIP_LIGHT_HAULER", "max_price": 150000}]}}
-> 200 {"added": [{"ship": null, "state": "incoming", "purchase": "p3"}], "operation": {...}}
```

### 2.3 Read, edit, lifecycle

- `GET /operations?status=&kind=&ship=&finished=true&since=&limit=`: running by default; `finished=true` adds history.
  Each item: `id, kind, title, status, status_since, waiting_on {reason, since, detail}, ships [{ship, role, site,
  state, lent_from, lent_to, doing}], net_per_hour, earned, spent (ledger by `actor_id` incl. sub-actors, window
  `?window=1h|24h|all`), started_at, finished_at, outcome {status, reason}, origin {by: operator|rule, rule_id},
  labels, attention [{code, message, fix}], actions [{label, method, path, body}], actor_id (= id, link to debug)`.
  Status is **one enum**: `starting | running | waiting | paused | done | failed | stopped`. `waiting` = running by
  design but idle (parked probe, trade with no paying route, contract awaiting a better offer); `stalled` is not a status
  but an `attention` item (progress-ignoring steps, from `runtime/stalled.py`).
- `GET /operations/{id}`: the item plus `params`, `children` (one level of sub-actors, titles only), `loans`,
  `history` (rounds / cycles / purchases, from each state's `history`), and kind detail under `detail`
  (extraction: sites with rates, `transports_needed`, `no_transport`; contract: plan, margin; explore: frontier).
- `PATCH /operations/{id} {title?, labels?, params?}`: `params` limited to those the schema marks `"x-live": true`
  (trade `min_profit`, `credit_reserve`; contract `max_unit_price`; ...). 422 `not_live` otherwise.
- `PATCH /operations/{id}/sites/{waypoint} {sale?, drift?}` and `DELETE /operations/{id}/sites/{waypoint}?then=hold|idle`
  (extraction only; replaces `.../sites/{w}` and `.../sites/{w}/remove`). Adding a site = adding ships with a new `site`.
- `POST /operations/{id}/pause`, `/resume` (idempotent, recursive over sub-actors, ships kept), `DELETE
  /operations/{id}?then=hold|idle` (default `hold`, as cancelled ships are held today; `idle` hands them to the
  rules at once). Stopping an operation also gives loaned-out ships back (they rejoin their home operation) and
  cancels its purchases. Idempotent: on a finished one it returns the view, status unchanged.
- **Ships door**: `POST /operations/{id}/ships {ships: {role: [entry]}}` add (existing or `buy`; `kind_not_live` 409
  where the kind has no live add, naming `DELETE` + start as the fix); `POST /operations/{id}/ships/remove {role?,
  ships | count, finish_task?, then?}`; `DELETE /operations/{id}/ships/{ship}?finish_task=&then=` (sugar); `POST
  /operations/{id}/ships/move {to, ships | count, role?, to_role?, site?, finish_task?, params?}` (target extraction
  roles and sites as in add; `finish_task` = the cyclical copy ends its task first, result `finishing: [...]`, events as
  today). Removing the last ship of an operation: for pool kinds it ends DONE (status `done`), for extraction the site
  winds down exactly as `closing.py` does today.
- **`replace`**: on `POST /operations` and `.../ships`, `replace: true` lets the request take a ship that works in an
  operation *where it is the only member*: that operation is stopped (listed in `stopped: [ids]`, ships held between,
  as `replace.py` does). A ship in a bigger operation, an incoming one, or a lent one is never taken: 409 with the
  `move` / `remove` fix. Without `replace`, the same case is 409 `needs_replace` with the request prefilled.
- **Lending (loans)**: unchanged mechanics (`lending.py`: `ship_request`, `Loan`, `lent`). In the model: the borrower
  (contract, gate) lists the ship as a member with `role: "borrowed"`, `lent_from: <home id>`; the home operation lists
  it as `state: "working"` with `lent_to: <borrower id>`; `GET /ships` shows `operation_id` = borrower and
  `home_operation_id` = home. A lent ship cannot be removed or moved from either side (409 `ship_lent`, fix: stop the
  borrower, or wait: `waiting_on` of the borrower says "borrowing ships"). The operator can cap or forbid lending with
  the home operation's param `lendable` (default true for pool kinds) and the borrower's `borrow` count. Loans end by
  themselves when the borrower ends; the ship rejoins its home (a copy is started on it) as today.

### 2.4 Buying without or before an operation

A `buy` entry in `POST /operations` whose operation has no ship yet creates the **record first** (status
`starting`, `actor_id = id` reserved), starts the internal `BuyShips` actor with `then = Join(operation id, role,
site)`, and creates the real actor when the first ship is handed over (pools need at least one ship). This replaces
the startup script's "buy, hold, then `StartPool`" two-step and its `_adopt` repair. Until then the dispatcher sees
the ships as `incoming` for that record. If the operation is stopped meanwhile, the order is cancelled and ships
already bought are held with the reason. For a kind without live add (contract) the operation waits in `starting` until
every bought ship arrived. No operation wanted: kind `purchase` (`params: {ship_type, count, ..., then: {hold} |
{join} | {start}}`, result ships idle or held), plus `grow` (today's `buy_ships` job: keep the fleet at a target).
Both are listed with `GET /operations`, replacing `GET /ships/orders` (`yards`, `sources` under `detail`).

### 2.5 Fleet and overview

- `GET /ships`, `GET /ships/{ship}`: `{symbol, state, operation_id, role, home_operation_id, location, nav, fuel, cargo,
  eligible_at (backoff), held_reason, last_outcome, actions[]}`; `?state=&operation=&system=`. `POST /ships/hold`,
  `/ships/release` stay (state moves `idle` <-> `held`; 409 on a working ship with the stop/remove fix).
- `GET /overview`: `{credits, net_per_hour {1h,24h}, ships_by_state, operations_by_status, attention: [{code, subject,
  message, fix}], purchases: [...open...], top_opportunities: [... with a prefilled POST /operations body ...],
  api_load}`. `attention` merges stalled/parked ships, failed operations in the last day, idle ships when automation is
  off, rules that match nothing, operations `waiting` > 30 min, credit shortfalls of open purchases. Pure composition.
- `GET /actors*`, `GET /events` (gains `operation.*` events, same bus), `/health`: read-only, debug.

## 3. Kind mapping

"Live add" = `POST .../ships` on a running operation. Backing = what `build` returns today.

| Kind | Roles (min..max) | Backing today | Live add | Notes |
|---|---|---|---|---|
| `trade` | `ship` (1..) | `MultiShipState(template=TradeState(rounds=None))`; was single-ship `trade` job and the startup pool | yes | out-of-work reruns -> status `waiting`, `waiting_on` "no route pays"; `lendable` |
| `scout` | `probe` (1..) | `MultiShipState(template=ScoutProbeState(balanced=True))` per system; was one actor per probe (`scout` job) | yes | shares already follow probes without handoff, so a pool changes nothing in behaviour; param `system`, `markets`, `refresh` |
| `extraction` | `extractor`, `store`, `surveyor` (per `site`), `transport` | `ExtractionState` (`extraction_job`) | yes, all roles; add of an unknown `site` creates it | `site`/`mode`/`sale`/`drift` as `AddExtractionShips`; `PATCH`/`DELETE` on sites |
| `contract` | `lead` (1), `buyer`, `miner`, `hauler` | `ContractPlanState`; absorbs `mine_contract` (`prefer_mining`, `miners`/`haulers` given explicitly) | no | `borrow`, `burn`, `time_value`; one at a time (`singleton`) |
| `gate` | `lead` (1), `buyer` | `BuildGateState` | no | borrows; singleton; declines when gate complete (a `needs` item) |
| `explore` | `probe` (1..) | `ExploreState` | no (it buys and claims its own; `handover` param stays) | singleton (lease `explore`); detail = today's `GET /explore` |
| `survey` | `surveyor` (1) | `SurveyState` / `SequenceState` of them (`survey` + `survey_sites`, `waypoints` optional) | no | |
| `station` | `ship` (1) | `Station` / `TravelState` (+ `StayState` with `stay: true`) | no | params `waypoint`, `dock`, `jump`, `stay`, `then` |
| `purchase` | none | `BuyShipsState` | no | one-shot, 2.4 |
| `grow` | none | `buy_ships` job | no | target count of a ship type |
| internal | | `mine` (superseded by extraction), `deliver` (a contract's drop-off), `fetch_*`, `prospect`, `sell` ... | | `visibility: internal`; reachable only through rules / debug |

Role to ship type guidance (`prerequisites`) reuses `ShipPrerequisites` (cargo, fuel, mounts, `can_survey`, roles,
frames, system) and is part of the kind description. A one-member `trade` stopped by `replace` is the common case
(a pool of one).

## 4. Ship states

### 4.1 The enum

| State | Meaning | Today |
|---|---|---|
| `idle` | nobody has it; rules may give it work (`eligible_at` set while backing off) | no lease, not in `held`, no handover, not `reserved`, not `unseen` |
| `working` | an operation (or sub-actor of one) holds its lease; `operation_id`, `role`; lent ships add `home_operation_id` | a `ship_lease` holder; `assignments`, pool `ships`, loans |
| `incoming` | bought or being handed over; claimed by a purchase and promised to `operation_id`; cannot be taken | `Handover` record, buyer's lease until `hand_over`, `known_fleet`/`unseen` |
| `held` | kept from automation until an operator acts; `held_reason` (`operator`, `removed`, `stopped`, `handover_failed: ...`) | `DispatcherState.held`, `policy.reserved`, held-after-cancel |

Four states, each with one question answered: may a rule take it (idle only), may the operator take it without stopping
something (idle, held), is something running on it (working), is it on its way (incoming).

### 4.2 Derivation (one function, `ship_state(symbol)`, in the dispatcher)

In order: a `handovers[ship]` record or a purchase with `known_fleet` not yet listing it -> `incoming` (the record
already adds the ship to `held` today, so this check comes first); a lease holder (`supervisor.leases.snapshot()`) that
belongs to an operation's tree -> `working` (`operation_id` from the top-level ancestor, which is the operation id;
`home_operation_id` from `loans`); a lease holder that is no operation (a debug-started actor) -> `working` with
`operation_id: null`; in `held` -> `held`; else `idle`. `reserved` is removed: `SetPolicy`'s list is migrated into
`held` once. Backoff (`retry_after`) stays a field of an idle ship, not a state.

### 4.3 How the mechanisms implement it (unchanged, renamed in the API only)

- **Leases** remain the exclusion mechanism (`LeaseTable`, store `leases` table, same transaction as the state); the
  state is their read-out. An operation's `claims()` is its ships, so two operations never hold one ship; a request that
  hits a `LeaseConflict` becomes `ship_in_operation` with a fix, never an uncaught 500.
- **Handover** keeps its protocol (record + held, buyer lets go, deliver, buyer told, record dropped, crash-safe at each
  point). `Then` gains one case: `Join(operation, role, site)` replaces `HandActor(actor, role, site)` (it resolves to
  `MultiShipControl.add_ships` or `ExtractionControl.add_ships` by the receiver's kind, as `receivers.py` does), and
  `HandJob(job, params)` becomes `Start(kind, params, role)`, which builds the operation through the kind's factory and
  creates its record (the operation then has `origin: {by: "purchase"}`).
- **Handover for a record without an actor** (2.4): `receiver_kind` also accepts an operation record in `starting`; the
  first delivery builds its actor with the ship; later ones add.
- **Holds** (`holds.py`) keep `_hold/_release`; `hold`/`release` commands are the only manual writes to `held`; stopping
  with `then=hold` and a failed handover write it with a reason (new `held_reasons: dict[str, str]`).
- **Replace** keeps `Replacement` state and the "held in between" rule; it is only reachable through `replace: true`.

### 4.4 Optional internal unification (not required, recommended later)

Give `BaseState` an `OperationMembers` protocol: `members() -> list[Member(ship, role, site)]`, `accepts(role)`,
`add(role, ships, **kw)`, `remove(...)`. `MultiShipState` and `ExtractionState` implement it (they already have
`AddShips`/`RemoveShips`/`AddExtractionShips`/`RemoveExtractionShips` behind two controls), `receiver_kind`, the
`extraction_ops.py` / pool branches in `handover.py` and the `ships` field of the views collapse to one code path, and
the operation view of any state is generic. A further step, making `contract`/`gate`/`explore` pools of roles, is **not**
proposed: their plans differ and the gain is cosmetic.

## 5. Automation rules

Today `DispatcherPolicy {enabled, rules[JobRule{job, roles, frames, ships, params}], reserved, rescan_seconds}` is
replaced whole by `PUT /policy`, and the first matching rule that does not decline wins. New model, same evaluation
order (list order, first non-declining rule wins, factories may decline):

```json
{"id": "r1", "name": "probes scout where they are", "enabled": true,
 "match": {"roles": ["SATELLITE"], "frames": [], "ships": [], "system": null, "min_cargo_capacity": null},
 "when": "idle",
 "do": {"join": {"kind": "scout", "role": "probe", "same_system": true}, "else_start": {"kind": "scout", "params": {}}},
 "limits": {"max_members": null, "max_operations": 1, "max_per_hour": 4}}
```

`do` is exactly one of: `{"join": {"operation": "<id>" | "kind": "<kind>", "role", "same_system"?}}` (join the running operation
of that id, or the oldest running one of the kind that accepts the role; `else_start` optionally starts one); `{"start":
{"kind", "role", "params"}}` (a new operation of that kind with this ship; the kind's `build` may decline: the rule then
falls through); `{"hold": true}` (replaces the `reserved` list and the "ignore" use). `when` is only `idle` now; the
field exists so the utility allocator can add `rebalance` later (the roadmap) without another break. `limits` caps pool
growth and start storms (replacing the `trade`/`scout` factories' own "one at a time" declines).

Routes: `GET /automation` and `PATCH /automation {enabled?, rescan_seconds?}`; `GET /rules`, `POST /rules {rule,
position?}` (201), `GET|PATCH|DELETE /rules/{id}`, `POST /rules/order {ids: [...]}`, `POST /rules/{id}/preview` and `POST
/rules/preview` (dry run on the current idle ships: per ship `would: join|start|hold|decline|no_match`, the operation,
the decline reason) , `POST /automation/rescan` (replaces `/dispatcher/rescan`). Each change is one stored edit and
nudges the dispatcher; there is no whole-document race. Operations a rule started carry `origin.rule_id`; deleting the
rule does not stop them.

Backoff (`job_backoff`, `retry_after`), `known_fleet` skipping and the infeasible-contract cooldown stay inside the
dispatcher; `GET /ships/{s}` shows `eligible_at` and `last_outcome`.

## 6. Startup script changes (`scripts/startup/`)

It is a front end sending `Dispatcher.execute(command)` with `SetPolicy`, `StartPool`, `AddShips`, `RemoveShips`,
`AssignJob`, `CancelActor`, `BuyShipsOrder(then=HandActor)`; it keeps report state with actor ids. Changes:

1. Commands: new in-process commands mirroring the routes (`StartOperation`, `AddOperationShips`, `RemoveOperationShips`,
   `MoveOperationShips`, `StopOperation`, `SetRule`/`DeleteRule`, `SetAutomation`). `Action.command` carries them; the
   controller's error handling uses the new `code`/`fix`.
2. `phases/trade.py`: `_start_pool` + `_buy` + `_adopt` become one `StartOperation(kind="trade", ships={"ship":
   [{buy: ...}]})` then `AddOperationShips(... buy ...)`; no held-then-start window, no stray-adoption repair (kept
   one release only to heal a run started on the old code).
3. `phases/extraction.py`, `late.py`, `command.py`: `AssignJob(extraction)`, `StartPool`, `AddShips` -> `StartOperation` /
   `AddOperationShips`; `RemoveShips` -> `RemoveOperationShips`; `CancelActor` -> `StopOperation`.
4. `policy.py`: builds rules (`SetRule`) instead of one policy document; `reserved` becomes `hold` rules or `held`.
5. `observe*.py`, `income.py`, `choice.py`: read `operations()` / `ship_states()` instead of `actors()`, `pools()`,
   `assignments`; `obs.trade_pool()` becomes "the running operation of kind trade labelled `startup`". Operations are
   created with `labels: ["startup:<phase>"]` so resume finds them without id lists.
6. Resume: reports store actor ids, which equal operation ids; the migration backfill (7.1) creates records for them, so
   an old report resumes unchanged. New reports store operation ids.
7. Tests: `tests/support/startup.py` FakeServer world is unchanged; `test_startup_*` assertions on commands and phases
   change; kill-and-resume (`test_startup_run.py`) gains a crash between purchase and first handover.

## 7. Migration plan

Each step merges alone, tests stay green, old routes keep working until step 8. Sizes: S < 1 day, M 1-3 days, L > 3.

1. **Operation records and read model** (M). `DispatcherState.operations`, backfill from running/finished top-level
   actors (id = actor id, kind by state kind: `multi_ship` -> by template kind, `extraction`, `contract_plan`...),
   `describe()` hooks, `GET /operation-kinds` (read-only registry view over `JOBS`), `GET /operations`, `/operations/{id}`.
   Tests: `tests/test_hq_operations.py` (listing, status mapping for each state kind, history after finish, restart
   backfill), `test_operation_describe.py` per kind, crash-replay for the dispatcher with records.
2. **Ship states** (S). `ship_state()` and fields on `GET /ships` (`state`, `operation_id`, `role`, `home_operation_id`,
   `held_reason`), `/overview`. Tests: `test_ship_states.py` (table: idle/working/incoming/held/lent/backoff/replacement
   in flight), extend `test_hq_views.py`, `test_pool_loans.py`.
3. **Uniform errors** (S). `code`, `fix`, `blocked_by` on `CommandResult` and the HTTP body; `needs` on kinds. Tests:
   per `code` in the HQ tests; replaces assertions on message text.
4. **Lifecycle and ship doors on operations** (M). `POST pause|resume`, `DELETE`, `/ships`, `/ships/remove|move`,
   `DELETE /ships/{ship}`, sites sub-resource; thin wrappers over the existing `AddShips`/`RemoveShips`/`MoveShips`/
   `*Extraction*` commands, resolving the receiver kind. Old routes stay as aliases. Tests: port `test_hq_pools.py`,
   `test_hq_extractions.py`, `test_dispatcher_allocation.py` to the new routes (old ones keep one smoke test each).
5. **Start door and buy entries** (L). `OPERATION_KINDS` with roles/params models and `build_operation`; `POST
   /operations`; `{buy}` entries via `Join(operation)` / record-before-actor (2.4); `trade` and `scout` as pools; `contract`
   absorbs `mine_contract`; `station` absorbs `stay`; `purchase` and `grow`. Tests: new `test_operations_start.py` (per
   kind), `test_operations_buy.py` with crash-replay at every request (`assert_crash_safe`, the guarantee: the ship
   is never idle or double-owned), `test_step_lint.py` stays; replace `test_dispatcher_assign.py`/`_replace.py`;
   `tests/test_multi_ship_handover.py` for `Join` with a record that has no actor yet.
6. **Rules** (M). Rule model and routes, migration of `DispatcherPolicy` to rules (`reserved` -> `held`), preview, the
   dispatcher evaluating rules through `build_operation`. Tests: `test_dispatcher_control.py` rewritten per rule
   action, `test_rules_preview.py`, policy migration test on a stored old state.
7. **Startup script** (M). Section 6; `tests/test_startup_*` updated, a live dry run via `scripts/live_smoke.py`.
8. **Removals and docs** (S). Delete `/commands`, `/ships/{s}/assign`, `/pools*`, `/extractions/{id}/ships*`, `POST /actors`,
   `/ships/buy`, `/ships/orders`, `/explore`, `/policy`, `/jobs`, `/dispatcher/rescan`, `/leases`, the `Command` variants
   no front end sends, then CLAUDE.md and `docs/hq-operator.md` rewritten around operations. Tests: delete the old-route
   smoke tests, add a 404/410 test per removed path.
9. **(Optional) `OperationMembers` protocol** (M), 4.4. Tests: one conformance test run over `MultiShipState` and
   `ExtractionState`.

Steps 1-4 are purely additive and enough for a UI; 5-6 are where behaviour changes (trade/scout as pools; rules).

## 8. Open questions

1. **Is `purchase`/`grow` an operation, or should buying stay a fleet action (`POST /ships/buy`, `GET /ships/orders`)?**
   I propose operations for one list and one lifecycle; the cost is a kind with no roles.
2. **Default of `DELETE /operations/{id}`: ships `held` (today's behaviour after a cancel) or `idle` (rules re-use them at
   once)?** I propose `held` by default with `?then=idle`.
3. **Should the scout and trade pool kinds become the only way (no single-actor `trade`/`scout` any more), changing
   existing live actors?** Existing single-ship trade/scout actors would stay valid (they are backfilled as one-member
   operations that accept `add` only after being stopped and re-started); say if a live conversion is wanted instead.
4. **Drop `mine`, `deliver` and `mine_contract` as operator kinds?** I propose internal / folded into `contract`; `mine_contract`'s
   "wait until enough ships are idle" behaviour is lost (an operator or a rule starts it with explicit ships).
5. **Is a rule `limits.max_per_hour` / `max_members` enough, or is a per-operation `target_ships` (the operation asks
   automation for ships up to N) wanted?** The second is the first step toward the utility allocator; it changes `when`.
