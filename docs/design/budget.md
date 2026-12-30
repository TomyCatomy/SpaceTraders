# Budget: one owner of the agent's credits

Status: built (this note is the design and what was built). Code: `runtime/budget/`.

## Problem

Every spender checked its own floor: ship orders against `contract_reserve`, trade rounds against `credit_reserve`
plus lean rounds, contract buyers against a `credit_floor`, the gate against its `credit_reserve`, explore and
targets against theirs. Whoever spent first won; nothing ranked value, and two spenders could count the same
credits. The live failure: an expensive accepted contract drained the cash to 1.5k with no income, trading found no
route above its reserve, and the contract never completed.

## The budget

`Budget` (`runtime/budget/book.py`, on `StepContext.budget`; None means "no budget": spenders are limited by the
credits alone) owns a table `budget_requests` (runtime schema, so it survives a restart). A spender never spends
before it asks:

    grant = budget.ask(key, kind, credits, need, want, minimum, score, reason)

- `key` names the claim; asking again with the same key refreshes it and tops the reservation up to `want`
  (never doubles it), so a step replayed after a crash holds the same credits.
- `need` is what the claim still wants in all (ranks it and blocks the claims below); `want` is the reservation
  the spender wants now (0: only register the claim); `minimum` the least worth having (elastic buyers take a
  part, ship purchases all or nothing).
- `credits` is the spender's fresh reading; the budget never calls the API.
- The `Grant` says the reservation (`amount`) and, when short, why (`waiting`, naming the claims ahead).
- `spent(key, amount)` after the purchase (the credits left the account, so the reservation shrinks);
  `release(key)` when done.

## A budget's own money (`refill.py`)

A budget beside the default one may hold an allowance instead of a standing target: with `refill_seconds` (0, the
default: at once) its `balance` is topped up to the target once a period, never above. A one-time `drop`
(`POST /budget/budgets/{name}/drops`) adds cash on top, above the target too, until spent. `Budget.spent` takes a
payment out of the request's first budget when that one has either (balance first, then drop). Both are kept in the
stored spec, so they survive a restart and a redefinition; a spec stored without them is an immediate one.

## Ranking (`runtime/budget/ranking.py`, pure)

1. CONTRACT: the remaining goods of accepted contracts. Payment is near certain (contracts are always accepted,
   never declined), so they come first.
2. SHIP: ship purchases, by `score` = expected net credits per hour per credit of price, higher first, then older.
3. GATE: jump gate materials (a long-term investment), after the ships.
4. TRADE: a trade round's working cash is not ranked; see below.

JUMP (a jump's ANTIMATTER) ranks ahead of all of these: it is small and frees a ship already bound somewhere. It is
funded first of all, and after its own chain it draws from every other budget that has routes (`specs.chain`), filled
last first: nothing saved for a purchase holds a jump back. Live, a 4.4M savings budget filled ahead of exploring held
34 jumps at their gates for 53 minutes with 3M in the bank. No "jumps" budget is needed.

A claim may reserve `free - ahead` where `free` = credits less what the OTHER claims reserved and `ahead` =
what the claims ranked before it still need beyond their reservations (strict priority: a ship waits for a
contract's goods even if the cash does not pay for them yet). There is no reserve: money to keep back is a budget
(below) with no routes, which no request can draw from.

Trade working cash is what removes the deadlock: a trade claim is behind every ranked claim, but only those the
cash can pay in full: if `free` covers `ahead` trading gets the rest, otherwise ALL of `free` (waiting would not
fund the contract, trading will). The trade actor plans with that cash (`TradeState.cash`; under `lean_margin`
`min_profit` shrinks with it, actors/trade/lean.py), reserves the plan's cost for the round, and gives it back as it
buys and when the round sells or is dropped. A contract short of cash buys part of its goods, trading refills the
cash, and the buyer's next ask (every `CREDITS_WAIT`, 60 s) buys more.

## Score of a ship purchase (`runtime/budget/scoring.py`)

`score = rate / price`, `rate` = net credits per hour per ship, measured from the earnings ledger over the last 6 h:
1. of the ledger actor kind the ship is bought for (a `then` that names a job), when at least 5 entries back it;
2. else of every ship of the fleet;
3. else `DEFAULT_RATE_PER_HOUR` = 3,000 (the order of magnitude of a trade or mining ship in `docs/live-runs/`).
The note ("5000 credits/h measured for trade", "assumed") is part of the claim's reason, shown by HQ.

## Reservations

A granted claim holds its credits until spent (`spent`), released (`release`), or:
- its top-level owner ends (done, failed, cancelled): the runner calls `release_owner`;
- its owner no longer runs (a crash, a process restart): the dispatcher's PLAN `sweep`s claims whose owner is not
  a running actor;
- nobody asked for `LAPSE` (30 minutes: waiting askers re-ask every minute, a trip takes minutes; this only catches
  the forgotten).
An ask is idempotent per key, so replaying a step after a crash holds the same credits; a reservation left by a
crash between asking and spending is conservative (credits counted twice less, never once more) until the above.

## Spenders

| spender | claim | notes |
| --- | --- | --- |
| BuyGood with a `BudgetTag` (contract goods, gate materials) | `contract:<id>:<buyer>`, `gate:<site>:<buyer>` | registers its claim (need = units still to buy x price) when it reads its ship, asks per lot, waits CREDITS_WAIT when short, releases at its end. Replaces the old `credit_floor` / `completes` |
| BuyShips (targets, explore, startup orders, `POST /ships/buy`) | `ship:<type>:<actor>` | asks at the credits read of each yard visit; a refusal skips the type with the budget's reason; the credits are re-read after each purchase |
| TradeState | `trade:<actor>` | cash and reservation as above |
| JumpTo | `jump:<actor>`, `jump:hauler:<actor>` (a ship with a hold) | the origin gate's ANTIMATTER price + 5%; short, the ship waits at the gate and asks every 60 s; released once jumped |

## HQ

`GET /budget`: `credits`, `reserved`, `free` and `claims` in rank order (`rank`, `key`, `kind`,
`owner`, `need`, `reserved`, `score`, `reason`, `waiting`); 503 `budget_unavailable` when no budget is
wired. `GET /overview` `attention` gets `waiting_on_cash` items (with a fix request to `GET /budget`) for claims
held back for cash. `DELETE /budget/claims/{key}` cancels one (below).

Budgets beside the default one (`hq/routes/budgets.py`; MCP `budgets`, `set_budget`, `delete_budget`,
`cancel_funding`):

- `GET /budget/budgets`: their definitions, `held` included.
- `PUT /budget/budgets/{name}`: create or replace one whole (`target`, `routes`, `priority`, `funding`,
  `cargo_kinds`, `profit_cargo_kinds`, and `held` or `cargo`). With `cargo` = `{ships, destinations, per_unit}` HQ
  values the goods aboard itself (its ledger and cached ships) and stores that as `held`; it is valued at each PUT,
  so a caller that wants it current puts again. 422 `reserved_name` for `main`.
- `DELETE /budget/budgets/{name}`: 404 `no_budget`.
- `GET /budget/room?kind=&key=`: what that request (made or not) could hold now (`{"room": null}`: credits unknown).

## Startup script

The run keeps no reserve. It defines the `trading` budget (below); the gate's trickle and surplus spending are
bounded by `BuildGate.max_spend` (buy nothing that would take `spent` above it).

## Open points

- A waiting ship order ends (skipped) instead of waiting; its claim goes with it, so it blocks nothing; the target
  or script asks again. A persistent "wanted" claim for ships would let HQ show purchases waiting across retries.
- Scores of ship claims are fleet-wide when no operation kind is known; a role-aware rate would rank an extra
  probe against an extra miner better.
- The gate's own round sizing (`credits - committed`, and `max_spend`) still runs before its buyers ask.

## Budgets beside the default one

`Budget.define(BudgetSpec)` adds one (`runtime/budget/specs.py`); without any, the default budget works as above.

- **Target:** the credits it should hold. Cash fills the targets in `funding` order; the default budget has the rest.
- **Routes:** which requests go to it (claim kind, key prefix), and how: `boost` of the score, `main_first` (ask the
  default budget first), `jumps` (go ahead of its queue when coming from elsewhere), `compounds` (a claim ahead that
  cannot be paid in full does not block).
- **Held back:** a budget with no routes is money nobody can spend, jumps included (in place of a reserve).
- **Priority:** a request that fits several budgets tries them highest first, the default one (0) at the bottom, and
  goes down the chain for what is not covered at once. Within a budget, claims rank by expected return (`score`).
- **Goods aboard:** opt in with `cargo_kinds` (bought goods still aboard count towards the target) and
  `profit_cargo_kinds` (only a load whose destination pays more than it cost).

The startup run defines one, `trading` (`scripts/startup/trade_budget.py`): (cargo room of the pool's ships that are
not lent out, and of the command ship) x (the average price per unit they paid in the last 3 h), for trades and
contracts (boost 1.5), feeds asking the default budget first; with no purchase in 3 h it prices the room at the system's average
listed price. This budget is what trading and contracts have set aside for them. Definitions are stored (table
`budget_specs`, `runtime/budget/stored.py`) and restored on a restart, so money held back does not become spendable
again; they stay until removed, also when whoever defined them is gone.

It also defines `fuel` (`scripts/common/fuel_budget.py`): for every ship owned `fuel_per_probe` (100) for a probe,
`fuel_per_freighter` (20,000) for a freighter (hauling's test: a hold of `min_cargo` 200 or more, not the command ship)
and `fuel_per_ship` (1,000) for any other; a ship ordered and not yet owned holds nothing, and at a target of 0 it is
removed. Set every tick by the startup run and, after the gate, by the expand run (each has the settings in its own
config). No
routes and `funding` 10, so it is filled first and no request draws from it. Refuels and FUEL bought into the hold never
ask the budget, so they can spend it.

Third, `ships` (`scripts/startup/ship_fund.py`): the price of the ship the script wants next, routes SHIP only, filled
after `trading` (funding: fuel 10, trading 3, ships 2; a budget set by hand has 1), so it is saved for and nothing else takes it; removed while no
ship is wanted. A ship is wanted only if it earns its price back before the gate is expected to be finished (the
delivery pace of the last hours, `gate_eta.py`), after the gate before the server reset (`reset.py`), and within
`ship_payback_hours` (`payback.py`).

## Cancelling a funding request

`DELETE /budget/claims/{key}` (the keys of `GET /budget`) drops the request and refuses it until a restart. A ship
order then ends; a buyer of goods waits until its operation is stopped. Whoever still wants the thing (the startup
script) may order anew, under a new key.

Goods aboard count at most their ship's hold at the average price: without that cap two dear loads filled the whole
trading budget on paper, no cash was held for the empty ships, and their rounds found 0 credits to spend (live).
