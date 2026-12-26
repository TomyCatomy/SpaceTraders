# Haul: inter-system trading with the freighters

`python -m scripts.haul --hq http://127.0.0.1:8000 --report haul.json [--config haul-config.json]`, a pure client of
HQ (code: `scripts/haul/`). It needs no HQ change.

## Why

Measured on the live run (2026-12-25, agent CLBR2212), for the five 490-unit freighters:

- 140,000-450,000 credits per ship-hour, against 43,000 for the shuttles, so they are the ships worth steering.
- About 60 % of their trade rounds earned under 20,000, using 50-80 % of their transactions.
- Idle gaps over 10 min added up to 2.5-8 h of 11-13 h.
- Their pools trade inside one system (or, `cross_system`, buy only where the ship already is).

Meanwhile about 160 disjoint (market, good) pairs across systems were each worth 300,000-600,000 for 10-15 minutes.

## What it does

- A free freighter with cargo sells it where `revenue - ship_value x seconds - request_cost x requests` is highest.
- An empty one takes the (buy market, sell market) pair with the highest `(profit - request_cost x requests) /
  seconds`, reposition included, up to `max_jumps` (4) away, the hold filled with several goods, tranche by tranche.
- Prices move with our trades (buying 5-10 % per `tradeVolume`, selling 2 %) and recover with a 75 min half-life, all
  fitted from our ledger and price history. Trades made and planned by every ship count, which keeps ships apart.
- Prices up to 6 h old are used, less 1 % of the margin per hour: untraded prices moved 0 % at the median and 5 % at
  the 90th percentile over 5-8 h.
- Each leg is a `sequence` actor: `travel` (through the gates) then `acquire_buy` with a price ceiling, or
  `sell_cargo`. HQ finishes it without the script. Legs ask for the `AHEAD` request priority, as large-hold trade
  actors do (an HQ without that option runs them at normal priority).
- It takes ships with a hold of `min_cargo` (200) or more: removes them from their trade pool (after the round) and
  holds them, so `scripts.expand` and the dispatcher's rules leave them alone.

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

## Running, watching, switching off

- `haul.md` (next to `--report`): hauls, losses, net, net / expected, per ship-hour over 1 h, 6 h and all.
- Judge it after about 2 h: per ship-hour well above 300,000 and net / expected above 0.6 is working; net / expected
  under 0.4 or repeated "traded nothing" notes mean the price model is too optimistic (raise `age_haircut`,
  `min_margin` or lower `price_age`).
- Off: `{"enabled": false}` in `--config` (read every tick): legs under way finish, then the ships are released and
  the script ends. Or stop the process and run it with `--release`.
