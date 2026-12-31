# Haul: inter-system trading with the freighters

A pure client of HQ (code: `scripts/common/haul/`); it needs no HQ change. `scripts.expand` runs it beside itself
(`expand.md`); on its own: `python -m scripts.haul --hq http://127.0.0.1:8000 --report haul.json
[--config haul-config.json]`. Only one hauls on a report at a time (`service.py`): a lock, and a standing by while
someone else writes it.

## Why

Measured on the live run (2026-12-25, agent CLBR2212), for the five 490-unit freighters:

- 140,000-450,000 credits per ship-hour, against 43,000 for the shuttles, so they are the ships worth steering.
- About 60 % of their trade rounds earned under 20,000, using 50-80 % of their transactions.
- Idle gaps over 10 min added up to 2.5-8 h of 11-13 h.
- Their pools trade inside one system (or, `cross_system`, buy only where the ship already is).

Meanwhile about 160 disjoint (market, good) pairs across systems were each worth 300,000-600,000 for 10-15 minutes.

## What it does

- A free freighter with cargo sells it where `revenue - ship_value x seconds - request_cost x requests` is highest,
  counting only the units that fetch at least the floor of "Selling: the floor".
- An empty one takes the (buy market, sell market) pair with the highest `(profit - request_cost x requests) /
  seconds`, reposition included, up to `max_jumps` (4) away, the hold filled with several goods, tranche by tranche.
- Prices move with our trades (buying 6-9 % per `tradeVolume`, selling 2.5 %; "The price steps" below) and recover
  with a 75 min half-life, fitted from our ledger and price history. Trades made and planned by every ship count.
- **Claims** (`claims.py`): one ship per (system, good, side) until `claim_hold` (1 h) after its trade. The price
  model alone did not keep ships apart (below). A purchase never uses a claimed good; a sale of cargo aboard counts
  30 % less where another ship has the claim.
- Prices up to 6 h old are used, less 0.3 % of the margin per hour (`age_haircut`): untraded prices moved 0 % at the median and 5 % at
  the 90th percentile over 5-8 h.
- Each order is a `sequence` actor, which HQ finishes without the script. A purchase: `travel` (through the gates),
  then `acquire_buy` with a price ceiling (`stop_above`: the last planned transaction's price x 1.07, checked on a
  fresh read before every transaction). A sale: `travel` and `fetch_market`, then one order a transaction. Orders ask for the `AHEAD` request priority, as large-hold trade
  actors do (an HQ without that option runs them at normal priority).
- It takes ships with a hold of `min_cargo` (200) or more: removes them from their trade pool (after the round) and
  holds them, so `scripts.expand` and the dispatcher's rules leave them alone.

## Options

Each is a key of `--config` (read every tick). Defaults: `chain` 3, `chain_min_profit` 50,000, `max_stops` 4,
`widen_jumps` 6, `age_haircut` 0.003, `timed_reads` false.

- **`chain`** (`chain.py`; 3, 1 = off) judges a purchase by the `chain` trades it starts: the best `chain_beam` first legs
  (and the 4 most profitable) are each continued with the best unused trade from where the last one ends (bought within
  `chain_reach` jumps), priced at the time the ship gets there. First legs whose chain expects under `chain_min_profit`
  (50,000) together are dropped; the rest are ranked by the chain's profit (less requests) a second, a chain that runs
  short counting `chain_gap` s per missing leg. `min_profit` no longer applies; a leg must still expect more than 0.
  Only the first leg is started: the next is planned afresh. A decision takes 0.2-0.6 s of CPU on 500k price rows.
- **`max_stops`** (`route.py`; 4, measured best; 2 = off): further markets of the buy and sell systems, a good's two
  ends at a time, while the leg's score rises. A sale market that does not trade what is left is then no failed try.
- **`widen_jumps`** (6; 0 = off): where no leg within `max_jumps` scores `widen_score`, look this far. The chain rule and its
  minimum hold for these legs too.

Replayed on the recorded prices (five freighters, fleet M/h; EARLY = 3 h windows within 01-14 h UTC, LATE within
11-16.3 h, when fat spreads near the ships were gone; differences under about 8 % are noise):

| 2026-12-26 | EARLY | LATE |
|---|---|---|
| the defaults then (no `chain`, `max_stops` 2, no widening, `age_haircut` 0.01) | 3.26 | 0.58 |
| `chain` 5, 50k | 2.98 | 0.54 |
| `chain` 5, a losing first leg allowed | 2.98 | 0.60 |
| no chain, `min_profit` 1 (the minimum per trip dropped) | 3.05 | 0.68 |
| `age_haircut` 0.003 and `min_profit` 20000 (old code takes these) | not run | 0.67 |
| `max_stops` 4, `widen_jumps` 6, `age_haircut` 0.003, `min_profit` 20000 | 3.27 | 1.31 |

So the chain rule is no better than one trip at a time (its 50k floor almost never binds: chains expect hundreds of
thousands), and nothing here helps while good spreads are plentiful. The last row's gain is in the drained market.

The sim values the real haulers' own trades within 2.5 % of the ledger (164 hauls), but knows nothing of failures,
request queueing or other agents. A planner that knew the prices it would find on arrival made only 4.5 M/h (EARLY),
so about 6 M/h is beyond five freighters. Rejected in replay: a buy-quote age limit, a unit-price cap, a haircut per
jump, ranking by `profit - rate x seconds`, two-leg lookahead, several sale transactions per price read (also unsafe
in a collapse), more candidate pairs, more than 4 stops.

## Selling: the floor

Code: `floor.py` (pure), `cost.py`, `sale.py`. An order is one transaction (`sell_cargo` posted with its plan, a
`limit` of one transaction, `planned: true` and `min_price`), followed by `fetch_market`.

- **The cap:** no unit is sold under `1 - max_loss` (0.10) of what it cost (the average of that good's purchases),
  whatever was given up or failed before. `sell_cargo` enforces it too: with `min_price` it reads the market before
  each transaction and keeps what is priced under it (an HQ from before this ignores the field; the script's own
  check, after a fresh read and before each order, still holds).
- Nothing is sold before the price is read on arrival, and each further transaction waits for the read after the last
  one. While a sale is under way the script ticks every `sale_tick_seconds` (5 s).
- Above the cap a unit is sold if the price is at least `min(gross, max(sale_alt_share x net, min(net, paid)))`: `net`
  is the most another market nets a unit (jumps, ship time and requests off), `gross` the best price known elsewhere.
  So it moves on for a clearly better market, sells below cost only where no other market nets more, and never refuses
  (within the cap) a price nobody else is known to beat.
- Below the floor the market is given up (`refused`, one of `tries`) and the rest stays aboard, the haul still open.
  After `sale_tries` (2), or with no other market left to try, only the cap is left.
- Choosing the market: every market in reach by money recovered less distance, time and requests, counting our own
  price moves and only the transactions above the cap. The market the goods were bought at is neither preferred nor
  excluded. The planned market is left only for one recovering `planned_share` (0.9) of it or more (not on the last
  try). Prices older than `price_age` are used only when there are no others.
- **No market pays the cap:** the goods stay aboard ("holding ..." in the report). The choice is made again every tick
  from the prices the script has anyway, so waiting costs no game request; a market that turned out under the cap on
  arrival is not tried again for `failure_pause`. With `min_cargo` or more room left the freighter meanwhile takes
  another purchase in that room (never of a good aboard) and sells what was held wherever a later sale passes its
  floor. A fuller ship waits.
- **Leftover cargo does not hold a trip open** (`carry.py`). The trip's haul ends with what it realised, and each
  unsold good goes on as a carried lot (`carried` in `haul.json`) with the cost of its units, when nothing in reach
  pays enough (and the ship buys again, or the trip sold something), or when a market is given up and all aboard are
  remainders of goods partly sold while another good of the trip is sold out. A lot's sales are booked to it alone
  (and the jumps of a sale of carried goods only, with no trip under way). It becomes a haul marked `leftover`
  (`expected` 0) once none of its good is aboard; until then it counts as no completed performance. So the finished
  hauls plus the lots and open hauls add up to the ledger. `scripts.trade_report` lists both under "Leftover cargo".
- **Unknown cost** (bought by a trade pool before the script took the ship, or a lost record): the average of the
  ship's last purchases of the good in the ledger. A good it never bought (transferred in) has no cap: it goes by the
  rule above with no cost, so for what the best market in reach nets.

Why (live, 2026-12-26 00:40-13:20, 183 hauls, net 17.6M, 38 losses of -6.1M):

- RELIC_TECH: quoted 47,623, 11,827 on arrival, then 1. 18 units sold for 213k, 36 for 36 credits (-1.72M).
- Six hauls ended where they began (-838k): the sale's ranking charged 400 credits a second of travel and ignored what
  the goods cost, so a modest load was dumped on its exporter.

Replayed through this code: the six round trips are prevented (about +950k by cached quotes, four turned profitable);
RELIC is refused at its first transaction and goes back to its exporter (about +700k, still a loss); no profitable haul
loses a sale. (That replay had no cap and barred the buy market; since then a VIRAL_AGENTS load was dumped back there
after its price collapsed, a 1.2M loss, which is what the cap is for.) Not helped: 2 ANTIMATTER loads (-2.0M, fixed before), 18 sales above the floor (-1.34M) and 11 purchases
that bought nothing after the price passed the ceiling (-205k, jumps only).

Open: most of the rest is a quote that was wrong on arrival (AI_MAINFRAMES 44k quoted, 24k then 16k; -545k) or a thin
margin eaten by jumps. Typical moves match the model (sales: median 2 %, p90 5 % a `tradeVolume`), the tail does not.

## The price steps (refit 2026-12-27)

The planner was too pessimistic: over 3 h (75 trips) it expected to buy 5.9 % above the last seen price and paid 1.3 %
under it; sales were expected 4.0 % and came 2.9 % under it. The refit separates the steps from the quote's age.

**Steps.** From consecutive transactions (under 2 min apart) of one ship, market and good in the ledger, 22nd to
27th, the price move as a share of `units / tradeVolume` (moves clipped at 30 %). Fit: before 2026-12-27 05:30.
Test: after it.

| per `tradeVolume` | was | fit: mean / median | test: mean / median | now |
|---|---|---|---|---|
| buy, tradeVolume <= 20 | 0.12 | 0.093 / 0.097 | 0.109 / 0.111 (3 pairs) | 0.09 |
| buy, <= 60 | 0.09 | 0.076 / 0.079 | 0.060 / 0.056 (85) | 0.075 |
| buy, above | 0.07 | 0.059 / 0.064 | 0.047 / 0.048 (212) | 0.06 |
| sell | 0.04 | 0.027 / 0.019 | 0.027 / 0.023 (374) | 0.025 |

Out of sample, the mean absolute error of one transaction's move fell from 2.2 % to 1.7 % (buys; bias +1.9 % to
+1.0 %) and from 1.65 % to 1.04 % (sales; bias +1.0 % to -0.2 %). Over the 94 hauls planned in the test window,
predicted against paid for the units actually traded (the price model replayed with the quote the plan used):

| | was | now |
|---|---|---|
| purchase cost, total over (154 goods) | +6.5 % | +5.7 % |
| ... of it the steps (from the actual first price) | +2.2 % | +1.3 % |
| sale revenue, total (68 goods) | -1.7 % | -0.4 % |
| sale less purchase per haul: mean absolute error (43 hauls) | 72,700 | 57,500 |

No purchase in the window would have passed the new, lower price ceiling.

**The quote's age, not fitted.** The rest of the purchase error is in the first transaction's price: the quote the
plan used was 2.6 % (median; 4 % by value) above what the first lot then cost, and more the older it was (nothing under
5 min, 2 % at 5-60 min, 5-8 % beyond). The model expects no such fall. It is not our own recovery as modelled: a
longer or shorter `half_life` changes little (longer is worse), so `half_life` stays. Untouched prices had a median
drift of 0 on the 22nd to 26th and -1.5 to -3 % over 1-2 h on the 27th: one day, too little to fit. Also, only
purchases that happened are counted: a price that had risen past the ceiling bought nothing, which biases this down.
`age_haircut` (0.003) would gain 0.3 % at 0 on this window: left alone.

**Open.** The buy step depends more on the market's supply than on the `tradeVolume`: LIMITED about 10 %, MODERATE 7 %,
HIGH 4 %, ABUNDANT 3 %. The planner's quotes do not carry supply. The newest day's steps were also below the fit.

**Effect on choices** (the planner on the live map with 8 freighters, now and on the prices of 2-12 h before): the top
leg stayed the same for 6-7 of 8 ships; it expects 9-45 % more and often a fuller hold. Single legs expecting 50,000
or more rose from 2,407 to 2,628 (now) and 55 to 65 (4 h before). Chains of the best 60 first legs reaching
`chain_min_profit` stayed at 480 of 480 while spreads were plentiful and rose from 249 to 296 and 148 to 187 where
they were thin. Ceilings are lower too (they rest on the planned last tranche), so a market that moves more than the
step stops a purchase earlier.

## Backtest

Five freighters replayed over the recorded price history. Decisions use only reads at or before their time; buys and
sales are valued at the first price read after the ship would arrive, with our own price moves applied on top.

| window 2026-12-25 13:30-23:30 | net | per ship-hour |
|---|---|---|
| what the freighters did (completed trades, less jump costs) | 7.1M | 141k |
| this planner | 28.9M | 577k |
| pessimistic: recovery 4 h, sell impact doubled, buy impact up, unread prices -5 % / -10 %, 30 % slower | 7.1M | 142k |

- Other windows: 11:00-23:30, 38.5M simulated against 16.7M actual; 24th 18:00 to 25th 04:00, 26.5M simulated.
- Jumps are where the value is: `max_jumps` 1 gave 1.4M, 2 gave 10.1M, 4 gave 28.9M.
- A two-leg lookahead did not help; ignoring price impact lost 13 %.

What the simulation cannot show: 25-35 % of fills had no later read (valued at the earlier one), markets other agents
trade may move more, and it has no queueing for requests, budget waits or failures. Treat 4x as an upper bound and the
pessimistic row (no gain, no loss) as the floor; the live report is the test.

## First live hauls, and the claims (2026-12-26)

The first 12 hauls netted 1.6M, 0.57 of plan; the five LAB_INSTRUMENTS ones made -92k to +30k against 1.2M planned.

- Three freighters sold into X1-SU32-A11C within 7 minutes (230 units, tradeVolume 49): 5,606 to 3,250, where the model
  (2 % a tradeVolume, trades counted per market) expected a few percent. Three bought at X1-HC65's two exporters.
- LAB_INSTRUMENTS purchases moved 10-20 % per 40-60 units, against an assumed 5.5-7 %.
- One buy quote was 1.7 h old and 22 % low: the ceiling held (60 of 300 units, then none), the jumps were still paid.

Replayed with the price response seen live (sell 8 %, buy 9-15 % per tradeVolume, half-life 2 h), five freighters
made 2.8M in 10 h without the claims and the larger steps and 7.9M with them (15 h window: 6.0M, 12.2M). In the mild
price model they cost about 28 % (28.1M to 20.3M). The table above is from the earlier, mild model: read its
absolute numbers as optimistic. Stale quotes remain unprotected beyond the ceiling.

ANTIMATTER is cargo like any good. It was first skipped as jump fuel, so two loads bought to trade (1.9M) were never
sold.

## Running, watching, switching off

- `haul.md` (next to `--report`): hauls, losses, net, net / expected, per ship-hour over 1 h, 6 h and all.
- Judge it after about 2 h: per ship-hour well above 300,000 and net / expected above 0.6 is working; net / expected
  under 0.4 or repeated "traded nothing" notes mean the price model is too optimistic (raise `age_haircut`,
  `min_margin` or lower `price_age`).
- Off: `{"enabled": false}` in `--config` (read every tick): legs under way finish, then the ships are released and
  the script ends. Or stop the process and run it with `--release`.

## Expected against actual

Each haul in `haul.json` records what was assumed and what happened (`trip.py`; recording only, no request added).

- `plan` (the purchase leg, what `expected` rests on) and `sale_plans` (one per sale market headed for): per good the
  planned `units`, unit prices `buy` and `sell` (age and our price moves in; a leg's average), the quote as last read
  (`buy_read`, `sell_read`) and its age in seconds when chosen (`buy_age`, `sell_age`); `jumps`, `jump_cost`,
  `seconds`. `fuel_cost` is always 0: the planner does not model fuel.
- `traded`: from the ledger rows of all the haul's orders: units and money per good `bought` and `sold`, `jumps`,
  `jump_spend`, `fuel_spend` (FUEL bought, into the tank or the hold).

`python -m scripts.haul.gap haul.json [--each]` sums actual less expected by cause: buy price, sell price, units
(bought or sold other than planned, at the planned prices), jumps, fuel, and goods the plan did not have. Hauls from
before the record (no `plan` or `traded`) are left out.

## Old buy prices

Live (2026-12-27 06:00-14:00, 281 trips), actual / expected by the age of the buy price when planned: under 15 min
1.06, 15 min-1 h 1.03, 1-2 h 0.88, 2-4 h 0.79; the sale price's age mattered little. The buy price is over the ceiling
before the ship arrives and nothing is bought. Trips over 400k on a price over 1 h old made 0.69 of expected.

- **Discount** (`age.py`). A lot's margin counts for less by the age of its buy price **on arrival**: nothing up to
  `buy_age_grace` (30 min), then `buy_age_loss` (12 %) an hour, `buy_age_loss_max` (20 %) at most. Scores, chains and
  `min_profit` use the discounted value (`Leg.value`); `expected` stays undiscounted, with `discounted` beside it in
  the haul and its plan (and each good's `market` and `arrive_age`, to refit from). `buy_age_loss_max: 0` turns it off.
- **Check** (`check.py`, `readable.py`; buy and sale markets since 2026-12-31). The best purchase leg expecting over
  `check_profit` (200k) with a price, **bought or sold at**, over `check_age` (10 min) old is not started at once: those
  markets are asked for (`PUT /scouting/wanted/haul-check`, required), and the ship plans again when they are read, so
  a leg that no longer pays gives way to another (or to none). Only a market a ship is at, or a probe of its system can
  reach within the wait (CRUISE at speed 9), is asked for; the others keep their old price and the log says so
  (`no ship can read ... in time`). It waits `check_wait` (420 s) at most, 30 s where no probe is sent and no ship
  there has read it, and not at all where HQ takes no asks; then it flies the best leg on what it knows. Works with
  `timed_reads` off. `check_reads: false` turns it off.

  Why: the buy-only check (over 400k, price over 1 h old) let through, on 2026-12-31, trips on prices 15-40 minutes old
  that others had moved in between: 664k expected made 185k (the sale market sold into), 408k made 23k (the buy market
  bought out). Replayed over that run's 27 hauls (10:35-15:07; fresh price taken from the recorded reads and trades):
  9 would have asked (about 2 an hour), 3 of them would have shown under half the expected profit; mean wait about
  2 min a trip. Probe positions were only known at the end of the run, and a market with no probe in flying reach
  (`X1-UA38-A1`, over 30 min away) stays unread.

## The shortfall penalty (2026-12-27)

Trips made 0.82 of expected (436 trips, 10:37-21:00 UTC), from the price step refit on: before it the too steep buy
steps had hidden about 10 % of units not bought. All of the shortfall was on the 34 % of trips where another agent
traded the good at the buy or sale market between our price read and our trade (0.53 of expected; the others 1.00);
the planned margin of units not bought is 18 % of expected, the sale price 6 %, and the buy price is 6 % better than
planned. What was known when choosing hardly says who will get there first (recent trades of others, our own past
there, supply and goods added nothing out of sample), but the leg's duration, size and buy price age do:
`penalty.py` is a line in them, `refit.py` fits it every tick on the newest `penalty_window` finished trips
(at least `penalty_min_trips`, since `penalty_since`), weighted by expected profit, slopes not negative and bounded,
the share within 0 and `penalty_max`. It lowers the expectation reported (`discounted`, "net / corrected" in the
report); `expected` stays the planner's raw figure, which the next fit needs. Out of sample (fit before 16:09, 191
trips after): actual / expected 0.80 raw, 0.86 with the age discount alone, 0.94 corrected.

`penalty_rank` (off) also chooses legs by it, in place of the age discount. Replaying 191 purchase decisions it
changed 19 % of them for no estimated gain (-1 % per ship-hour, -3 % per request), so it is off: a model of the loss
says little about which other leg would have done better. `penalty: false` turns everything off.

## Timed reads of the likely next markets

A price the planner ranks on was, live, a median 26-41 min old for the chosen market (p90 146 min), and about 90 min for
the markets of the best next legs. So with `timed_reads` on, for each leg under way `wanted.py` asks HQ to have those markets freshly read
when the next decisions fall: the sale when the purchase ends, the next purchase when the sale does. The markets are
the planner's own best `timed_legs` next legs, ranked with prices up to `timed_price_age` old, no age haircut and no
profit minimum. The whole set is replaced every tick (`PUT /scouting/wanted/haul`).

HQ (`actors/timed_reads/`, `hq/timed_reads.py`) reads each one `HQ_TIMED_READ_LEAD` (60 s) before the moment, at
AHEAD priority, wherever one of our ships is, unless it was read within 240 s of the moment already. Where none is, a
probe of that system is sent: it leaves only as early as it must (at most 240 s to spare), runs at MOVEMENT priority,
skips reads on the way, holds until the read is made and goes on with its rounds. A market no probe can reach in time
is left alone, unless its price is too old to use as it is (`required`): then a probe goes anyway.

At most `HQ_TIMED_READS_PER_MINUTE` (10, of about 120 requests) timed reads and `HQ_TIMED_MAX_ERRANDS` (20) probes on
errands. For five freighters expect about 2 timed reads a minute and a few movement requests more. `GET
/scouting/wanted` shows what is wanted, whether it is fresh, and the probe sent.

Off by default; on: `{"timed_reads": true}` in the script's `--config`. HQ's side is off with `HQ_TIMED_READS_PER_MINUTE=0`. An HQ without the
route is asked again every 10 minutes and otherwise ignored.

## The haul budget

Code: `budget.py`. The freighters' purchases used to reserve nothing: the expansion budget, which takes all the cash
left, counted it as its own. Now the script keeps a budget `haul` in HQ and every `acquire_buy` of its orders carries a
budget tag, so its claim (`trade:haul:{buyer}`, kind TRADE) is routed there.

- **Size**, every tick: `min(ships x max_cost, cash_share x credits)`, `ships` being those the script holds or has on a
  leg. `budget_per_ship` and `budget_share` override the two factors; `{"budget": false}` turns it off. It protects
  money, it does not cap the planner (`max_cost`, `cash_share` still do).
- **Order.** Cash fills the targets by `funding`: fuel 10, trading 3, ship fund 2, **haul 1**, expansion 0. So shuttles
  and contracts, the fuel and the next ship are funded first; expansion gets what is left. `priority` 3 (trading is 2):
  trading's `TRADE` route takes any key, so a haul claim must try its own budget first. Shuttle claims do not match
  `trade:haul:` and never enter it.
- **No new waiting.** What the budget does not cover, the claim asks of trading (after trading's own claims), the
  default budget and expansion. It can still wait where every budget is spoken for (the `fuel` money is not available
  to it any more); the report and the log then say "waiting for money" with HQ's reason.
- Fuel and jumps: refuels never ask the budget; a jump may draw from every budget that has routes.
- Removed when the script has no ships left (`enabled: false`, after the last leg) or with `--release`. A script that
  is only stopped leaves it, as it leaves its ships held. If HQ does not take the budget, orders carry no tag.
- HQ needs no change or restart.
