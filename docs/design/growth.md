# Investment rules after the gate

Built in `scripts/expand/growth/` (numbers: `scripts/expand/growth_settings.py`, memory: `ExpandProgress.growth`).
Freighters are always on: the old `trade`, `haul` and `freighters` settings are gone (an old `--config` that has them
still loads).

## The rules, in order of money

Each hour the money goes, in this order (numbers: `growth_settings.py`):

1. **Exploring, 100,000 an hour** (`growth/explore_budget.py`): the `explore` budget, target `explore_budget`, refilled
   every `explore_refill` (3600 s). Only probe purchases (`ship:SHIP_PROBE:`) and the jumps of ships without a hold
   (`jump:probe:`, the exploring ones) are routed to it. Each period it is topped up back to 100,000: nothing piles up.
   It is filled after the fuel and trading budgets and ahead of the savings. The exploration's `max_spend` (the most it
   may have spent in all) is set to what it has spent plus what the budget has left. Jumps are never held back (they
   borrow from any budget); they use up the allowance, so less is left for probes.
2. **Shuttles, until the first freighter** (`markets/shuttle.py`, `markets/acquire.py`): one `trader_type` is bought
   when no small trader is idle (none without a sale for 30 min, no spare hauler), another would not be either (a system
   with none, or whose completed rounds ask for one more, with a route that repays it), the requests of the last hour
   are under 90% of the limit, and none was bought in the last hour. `buy_traders: false` turns it off.
3. **Exploring, another 100,000** (`growth/drop.py`): once rule 2 has nothing left to do (a shuttle was bought this hour,
   or its conditions do not hold, or a freighter exists) and the money is there, a one-time drop on the `explore` budget,
   at most one an hour. It only tops the unspent drop up to 100,000: what exploring cannot use does not pile up and hold
   the freighter back. A drop stays until spent.
   **The top-up** (`growth/topup.py`, `explore_topup`, on): while no shipyard is known to sell `freighter_type` (no
   price seen, no known yard lists it), or the mode is explore (below; also with a seller known), once every
   `explore_refill` exploring also gets a drop of
   `min(earned, leftover)`, on top of the 100,000 an hour and the 100,000 drop:
   - `earned` = net of the trades completed (`GET /trades`) and contracts done since the last top-up (at most one
     period back), less the FUEL bought, the jumps and the ships bought in it (exploring's probes and jumps among
     them), plus what exploring spent of earlier top-ups (already paid for by earlier earnings). Never the change of
     the credits: goods bought and not yet sold are no loss (`growth/earned.py`).
   - `leftover` = credits less what every budget beside `expansion` (the one taking all cash left) wants to hold.
   - An hour earning nothing gives nothing; a loss is not carried into the next hour.
   - The window's end is saved before the drop is sent, so a restart never counts earnings twice (a crash in
     between loses that top-up). Unspent top-ups stay in the drop; rule 3 counts only its own money in it.
   - While it applies, unspent top-ups add up (no cap beside the two bounds above).
   - Halted: no top-up. Once a seller is known and the mode is not explore (back to buy, or a seller appears while
     buying), what is unspent is taken back (the budget is removed and defined again, so its hourly allowance is full
     once more), and exploring is as above, leaving the cash for the freighter. What was spent of it is still not
     charged against the next top-up. A mode going to and fro still gets one top-up a period at most.
4. **A freighter**, when there is money for it (`growth/buy.py`, below).

**After the first freighter** (seen in the fleet, or its purchase in the ledger; remembered as `growth.freighter_at`)
rule 2 is gone and this takes its place (`growth/shed.py`): when the requests of the last hour are above 90% of the
limit, 2 shuttles are sold, and then none for an hour. "Sell" is scrapping: a shuttle leaves its trade pool once its
trade is done, sells what it holds and is scrapped (`growth/sell.py`; held ones are left alone, the command ship,
freighters and extractors never go). Trading shuttles go first. A shuttle doing contracts goes only when no other is
left, and the contract task (its rules and operations, `growth/contracts.py`) ends with it; if the command ship does the
contracts, they end at the next time the rule fires with no shuttle left. The command ship is never scrapped.

The request share is `GET /requests/summary` over 60 min (`request_window`): requests per minute against the sustained
limit of 2 a second (the burst pool can push it above 100%).

### The budget entity

A budget (`PUT /budget/budgets/{name}`, `runtime/budget/refill.py`) has `refill_seconds` (0, the default: the target is
there again at once, as before). With a period, `balance` is what is left of this period's target. `POST
/budget/budgets/{name}/drops` (`amount`, `id`) gives one-time cash on top (`drop`), even above the target; the same
`id` again adds nothing. A payment (`spent`) uses the balance first, then the drop (without a period, the drop).
`balance`, `refilled_at`, `drop`, `dropped_at` are stored with the budget, survive a restart and a redefinition, and are
listed by `GET /budget/budgets`.

## Three modes, looked at every tick

| Mode | When | What is invested |
|---|---|---|
| buy | otherwise | the four rules above; after the first freighter no new system is claimed |
| explore | profit per freighter ship-hour of the last 4 h is 15% or more below the best 4 h window | rules 1 to 3 and the top-up, no freighter, new systems claimed; back to buying once it recovers to within 15% |
| halt | 20% or more of the freighters are idle, or their requests wait over 2 min on average, or another freighter would not pay back before the reset | nothing: no freighter, no probe (`max_spend` held at what is spent), no drop, no new system claimed |

- **Profit per freighter ship-hour**: completed hauls' profit (`haul.json`) finished in the window, over the ship-hours
  of the freighters owned (sampled each tick; a gap over 10 min, a script that did not run, counts 10 min). Nothing is
  judged before 4 h of measured data; the peak is kept across restarts.
- **Idle**: no leg under way (the ship is leased to no actor) for 30 min. A new ship, and every ship after a gap in
  watching, counts as busy from then.
- **Requests**: `GET /requests/summary` over 30 min, `by_source["sequence"]` (haul legs are the top-level `sequence`
  actors), average wait in HQ's scheduler.
- **Payback**: `0.8 x rate x (hours to the reset - delivery)` must cover the cheapest known freighter plus its jumps
  (none when the next one would not be delivered, below).
  The rate is the measured one, once an hour of data and a finished haul exist; until then only the purchase itself is
  judged, by the route estimate of the system it is bought for, and nothing is halted.

## Buying (`buy.py`, `pace.py`, `rank.py`)

**Delivery or not** (`spread.py`): a new freighter is delivered away only where more than `spread_count` (2) freighters
are already within `spread_jumps` (2) jumps, over built gates, of the yard it is bought at. Counted: the freighters
owned, at where they are or are heading (a delivery trip's end, a haul leg's market), those ordered and not bought yet,
and those chosen earlier in the same order. The yard is the cheapest seller with a known price (one with our ship docked
first), which is what HQ picks with nothing to deliver to; no known yard: delivered. Otherwise the order has no
`deliver_to` or `then`: the ship is left idle at the seller (the probe kept there is not moved) and hauling takes it from
there. Its cost and payback have no jumps, its `planned` system is the yard's (so the next one there waits its turn), and
until there is a measured rate it is judged at the best value any ranked system offers. One order is of one kind: a
batch ends where the next ship would be of the other, which is bought by the next order.

Per hour at most `max(3, 5% of freighters owned)` ships, spread evenly (3 an hour: one every 20 min), as far as money
allows (saved in the piggy bank). A system at least 4 jumps from every system ordered for in the last interval (and in
the same batch) need not wait: several go in one `POST /ships/buy` order (`count`, one `station` delivery each). A delivered
one is for the system where one more ship earns most by its routes, ships there or on their way counted. An order that ends
without buying (`GET /ships/orders`; else the ledger's `SHIP_PURCHASE` after `retry_seconds`) is forgotten: it counts
against neither the pace nor the savings, and why is logged once. The order may source from any yard connected by built
gates (`max_jumps`; the default is 3), and the cost and payback of a delivered one take the jumps from the seller.

`yards.py` reads the freighter price again every 15 min at yards where one of our ships is. `stationing.py` keeps a
probe at every known seller (no cap): the nearest free one or one taken out of the exploration, sent with the `station`
operation (`stay`), else one bought for it. `POST /ships/buy` then picks the cheapest yard counting the way.

