# Investment rules after the gate

Built in `scripts/expand/growth/` (numbers: `scripts/expand/growth_settings.py`, memory: `ExpandProgress.growth`).
Freighters are always on: the old `trade`, `haul` and `freighters` settings are gone (an old `--config` that has them
still loads).

## Three modes, looked at every tick

| Mode | When | What is invested |
|---|---|---|
| buy | otherwise | freighters; exploring keeps its hourly allowance (`explore_while_buying`) |
| explore | profit per freighter ship-hour of the last 4 h is 40% or more below the best 4 h window | exploring only; back to buying once it recovers to within 40% |
| halt | 20% or more of the freighters are idle, or their requests wait over 2 min on average, or another freighter would not pay back before the reset | nothing: no freighter, no probe, no new system claimed |

- **Profit per freighter ship-hour**: completed hauls' profit (`haul.json`) finished in the window, over the ship-hours
  of the freighters owned (sampled each tick; a gap over 10 min, a script that did not run, counts 10 min). Nothing is
  judged before 4 h of measured data; the peak is kept across restarts.
- **Idle**: no leg under way (the ship is leased to no actor) for 30 min. A new ship, and every ship after a gap in
  watching, counts as busy from then.
- **Requests**: `GET /requests/summary` over 30 min, `by_source["sequence"]` (haul legs are the top-level `sequence`
  actors), average wait in HQ's scheduler.
- **Payback**: `0.8 x rate x (hours to the reset - delivery)` must cover the cheapest known freighter plus its jumps.
  The rate is the measured one, once an hour of data and a finished haul exist; until then only the purchase itself is
  judged, by the route estimate of the system it is bought for, and nothing is halted.

## Buying (`buy.py`, `pace.py`, `rank.py`)

Per hour at most `max(3, 5% of freighters owned)` ships, spread evenly (3 an hour: one every 20 min), as far as money
allows (saved in the piggy bank). A system at least 4 jumps from every system ordered for in the last interval (and in
the same batch) need not wait: several go in one `POST /ships/buy` order (`count`, one `station` delivery each). Each is
for the system where one more ship earns most by its routes, ships there or on their way counted. An order that ends
without a purchase (ledger `SHIP_PURCHASE`) is forgotten after `retry_seconds`.

`yards.py` reads the freighter price again every 15 min at yards where one of our ships is, and parks an idle probe (a
`expand-yard-WAYPOINT` rule, at most 5) at the others; `POST /ships/buy` then picks the cheapest yard counting the way.

## Exploring's allowance (`allowance.py`)

Probes bought and exploring probes' jumps of the last hour may come to `max(2,000,000, 5% of the credits)`. It is set
as the exploration's `max_spend` (the most it may have spent in all; `actors/explore/purchases.py`). In halt it is what
has been spent, so no probe is ordered, and `claims.py` pauses new claims. In explore mode the claim backlog rule
(read systems waiting for a ship) does not pause claims: new systems are what is wanted.

## Shuttles and contracts (`cut.py`)

Until then the startup run's contracts and the trade pools go on. Once 2 h of freighter data exist and the freighters'
completed haul profit of the last 2 h is above the shuttles' completed trade rounds of the same time (the command
ship's and contract payments are not counted), for good: the contract rules are deleted, the `contract` and `trade`
operations and the `expand:to:` jumps stopped, every shuttle (hold under `min_cargo`, not the command ship, not an
extractor) scrapped once free, and the `trading` budget removed. `command.py` then adds no contract rule and the
trading step no longer runs. This covers the startup run's `startup-contract` and any
`expand-contract` rule. The command ship is left idle where it is (its pool is stopped), which the decision log and the
report say. No shuttle is bought (`buy_traders` false).
