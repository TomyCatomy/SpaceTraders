# Budget: one owner of the agent's credits

Status: built (this note is the design and what was built). Code: `runtime/budget/`.

## Problem

Every spender checked its own floor: ship orders against `contract_reserve`, trade rounds against `credit_reserve`
plus lean rounds, contract buyers against a `credit_floor`, the gate against its `credit_reserve`, explore and
targets against theirs. Whoever spent first won; nothing ranked value, and two spenders could count the same
credits. The live failure: an expensive accepted contract drained the cash to 1.5k with no income, trading found no
route above its reserve, and the contract never completed.

## The budget

`Budget` (`runtime/budget/book.py`, on `StepContext.budget`; None means "no budget": spenders keep only their own
`keep` floors) owns a table `budget_claims` (runtime schema, so it survives a restart). A spender never spends
before it asks:

    grant = budget.ask(key, kind, credits, need, want, minimum, keep, score, reason)

- `key` names the claim; asking again with the same key refreshes it and tops the reservation up to `want`
  (never doubles it), so a step replayed after a crash holds the same credits.
- `need` is what the claim still wants in all (ranks it and blocks the claims below); `want` is the reservation
  the spender wants now (0: only register the claim); `minimum` the least worth having (elastic buyers take a
  part, ship purchases all or nothing); `keep` the credits its spender wants left after spending.
- `credits` is the spender's fresh reading; the budget never calls the API.
- The `Grant` says the reservation (`amount`) and, when short, why (`waiting`, naming the claims ahead).
- `spent(key, amount)` after the purchase (the credits left the account, so the reservation shrinks);
  `release(key)` when done.

## Ranking (`runtime/budget/ranking.py`, pure)

1. CONTRACT: the remaining goods of accepted contracts. Payment is near certain (contracts are always accepted,
   never declined), so they come first.
2. SHIP: ship purchases, by `score` = expected net credits per hour per credit of price, higher first, then older.
3. GATE: jump gate materials (a long-term investment), after the ships.
4. TRADE: a trade round's working cash is not ranked; see below.

A claim may reserve `free - ahead - floor` where `free` = credits less what the OTHER claims reserved, `ahead` =
what the claims ranked before it still need beyond their reservations (strict priority: a ship waits for a
contract's goods even if the cash does not pay for them yet), and `floor` = 0 for a CONTRACT whose whole need the
cash pays (a contract is never left half bought), else `max(keep, working_cash)`. `working_cash` is the cash
trading compounds from (a budget setting: HQ `HQ_WORKING_CASH`, default 0; the startup script sets its
`trade_reserve`, 40k).

Trade working cash keeps the lean-round behaviour, which is what removes the deadlock: a trade claim is behind
every ranked claim, but only those the cash can pay in full: if `free` covers `ahead` trading gets the rest,
otherwise ALL of `free` (waiting would not fund the contract, trading will). The trade actor plans with that cash
(`TradeState.cash`; lean rounds then scale the reserve and `min_profit` to it as before, actors/trade/lean.py),
reserves the plan's cost for the round, and gives it back as it buys and when the round sells or is dropped. A
contract short of cash buys only above `working_cash`, trading refills it, and the buyer's next ask (every
`CREDITS_WAIT`, 60 s) buys more. No claim is ever permanently starved by a hopeless claim ahead of trading.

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
| BuyShips (targets, explore, startup orders, `POST /ships/buy`) | `ship:<actor>` | asks at the credits read of each yard visit, `keep` = its `credit_reserve`; a refusal skips the type with the budget's reason; the credits are re-read after each purchase |
| TradeState | `trade:<actor>` | cash and reservation as above |

## HQ

`GET /budget`: `credits`, `reserved`, `free`, `working_cash` and `claims` in rank order (`rank`, `key`, `kind`,
`owner`, `need`, `reserved`, `keep`, `score`, `reason`, `waiting`); 503 `budget_unavailable` when no budget is
wired. `GET /overview` `attention` gets `waiting_on_cash` items (with a fix request to `GET /budget`) for claims
held back for cash.

## Startup script

The budget's `working_cash` is `trade_reserve` (40k), also the trade pool's `credit_reserve`; `contract_reserve`
(40k) is the `keep` of ship claims; `gate_reserve` the gate's `keep`. The contract rule has no `credit_floor` any
more: contract goods are the first claim. Config fields keep their meaning.

## Open points

- A waiting ship order ends (skipped) instead of waiting; its claim goes with it, so it blocks nothing; the target
  or script asks again. A persistent "wanted" claim for ships would let HQ show purchases waiting across retries.
- Scores of ship claims are fleet-wide when no operation kind is known; a role-aware rate would rank an extra
  probe against an extra miner better.
- The gate's own round sizing (`credits - credit_reserve - committed`) still runs before its buyers ask.

## Budgets beside the default one

`Budget.define(BudgetSpec)` adds one (`runtime/budget/specs.py`); without any, the default budget works as above.

- **Target:** the credits it should hold. Cash fills the targets in `funding` order; the default budget has the rest.
- **Routes:** which requests go to it (claim kind, key prefix), and how: `boost` of the score, `main_first` (ask the
  default budget first), `jumps` (go ahead of its queue when coming from elsewhere), `compounds` (a claim ahead that
  cannot be paid in full does not block).
- **Priority:** a request that fits several budgets tries them highest first, the default one (0) at the bottom, and
  goes down the chain for what is not covered at once. Within a budget, claims rank by expected return (`score`).
- **Goods aboard:** opt in with `cargo_kinds` (bought goods still aboard count towards the target) and
  `profit_cargo_kinds` (only a load whose destination pays more than it cost).

The startup run defines one, `trading` (`scripts/startup/trade_budget.py`): (cargo room of the pool's ships that are
not lent out, and of the command ship) x (the average price per unit they paid in the last 3 h), for trades and
contracts (boost 1.5), feeds asking the default budget first; with no purchase in 3 h it prices the room at the system's average
listed price. The run keeps no other reserve: this budget is what trading and contracts have. Budgets live in
memory: whoever defines them does so again after a restart. HQ has no routes for them yet.

## Cancelling a funding request

`DELETE /budget/claims/{key}` (the keys of `GET /budget`) drops the request and refuses it until a restart. A ship
order then ends; a buyer of goods waits until its operation is stopped. Whoever still wants the thing (the startup
script) may order anew, under a new key.

Goods aboard count at most their ship's hold at the average price: without that cap two dear loads filled the whole
trading budget on paper, no cash was held for the empty ships, and their rounds found 0 credits to spend (live).
