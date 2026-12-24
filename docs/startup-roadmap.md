# Startup script roadmap and data-driven directions

The v2 plan (`docs/design/startup-v2.md`) is built; the open items below are what the next live run has to settle.
Source: the CLBR1512TR and CLBR1512BG runs (2026-12-15/16); journal in `docs/live-runs/`.

## What went wrong and what is already fixed

| # | Problem | Cost | Status |
|---|---|---|---|
| 1 | TR: an accepted EQUIPMENT contract drained cash to 1.5k; everything stalled for hours | the TR run | fixed: budget system |
| 2 | BG: extraction never started; the chosen sites were out of fuel range | hours without mining income | fixed: only reachable sites (30c800c) |
| 3 | Gate bought late (GATE phase, 400k+) and in a burst with 4 buyers: FAB_MATS 1,391 -> 5,206, SCARCE/RESTRICTED, then stuck above the cap | ~1.5M at inflated prices, gate unfinished | partly: trickle buying from FLEET + staged caps (6ca218f) |
| 4 | Gate deadlocked on a stale price | ~4 h idle | fixed (6c408be) |
| 5 | Too few probes, then one scout operation per probe: the gate's market went unread for over an hour | decisions on stale data | fixed (9832d14, d6ad7a8, 9882ed6) |
| 6 | No surveys: survey rule aimed at an asteroid base; surveyors could not reach far asteroids | random yields, no QUARTZ_SAND | mostly fixed (70c3d89); the rule does not remember refused targets |
| 7 | Mining sites chosen by sale value, not by what the gate's makers need | inputs never mined | built, untested live: the plan's inputs rank the sites (`startup-v2.md` step 8) |
| 8 | Loans stuck while paused, stop leaving ships held, buy-into-extraction handover, counters at 0 | manual nudges | fixed |
| 9 | Feeding the gate's maker by buying inputs: IRON costs 70+/unit more at H60 than F52 pays; loss caps stopped it in minutes; ~160 units of IRON+QUARTZ_SAND all day; FAB_MATS never moved | ~40k lost, no signal | partly: loss caps count unsold stock (e3517fa); feeding is built, untested live: `phases/feed.py`, paced `supply_market` operations (step 9) |
| 10 | Supply runs on ships with foreign cargo (80 DIAMONDS) failed at once | QUARTZ_SAND run delivered 0 | fixed (7b469a4, gate buyers e3517fa) |
| 11 | Mining sites far from fuel (219 vs 80 tank) started in self-selling mode: B19 failed (NoRoute) | site dead for hours | fixed: refused up front (e3517fa); sites need store + transport |
| 12 | New mining sites started without store/transport: output never sold | B17/B19 earned 0 | manual fix; startup should start sites with both (open) |
| 13 | Contract left 7 of 74 units to extraction, waited 36 min, got 0 | contracts ~10/h -> ~1/h with an outage | open: claim guard queued |
| 14 | Taking the trade pool's last own ships (for mining) made the startup refill rule buy a LIGHT_HAULER (~328k) | cash 661k -> 333k | open: refill should know where ships went and weigh need |
| 15 | Container went away 19:36-21:02; the run stopped (watchdog lives in the container) | ~1.5 h lost | environment limit; resumes cleanly |
| 16 | FABRICS contract bought 43 units at ~8,300 each (357k; cheapest now 4,930) right after the 328k refill buy | cash 661k -> 48k in 12 min | open: contract buying at any price + no cash plan across spenders |
| 17 | The game's market simulation was frozen by a known server bug (discussed on the SpaceTraders Discord) for ~14 h+ (from ~09:00 UTC 12-16 until ~12-18 evening): prices moved only by our own trades. When it unfroze, prices bounced back: FAB_MATS 5,206 -> 1,711, trade margins reopened (JEWELRY/ELECTRONICS/SHIP_PLATING +20-40%) | everything measured while frozen is tainted: trade ~0, thin routes, the F52 feeding test, 'supply does not recover'; also the hauler's +164k is mostly the unfreeze | external; future: detect frozen markets (no change across many reads at markets we did not trade) before drawing conclusions; re-measure rates only on unfrozen data |

Central lesson: the gate's cost is set by how hard we lean on one manufacturer. The gate is a supply-chain problem,
not a purchase: FAB_MATS comes from one market (F52), that market needs its inputs (IRON, QUARTZ_SAND per the
supply chain), and our own buying exhausts it faster than it restocks.

## Directions (relatively high priority first)

1. **Trickle supplying with trickle buying.** Every gate material bought in small amounts is matched by small,
   steady deliveries of its maker's inputs (from our mining via site `keep`, or bought where cheap), so the maker's
   supply stays up while we buy. Never feed in bursts: our own deliveries crash the input price (SILICON_CRYSTALS
   at F52 went 41 -> 9 in one hour of feeding).
2. **Plan the gate at BOOT.** Read the gate's materials, then `/supply-chain` for each material's maker and inputs,
   and for raw ores the market that refines them (IRON_ORE -> IRON at H60).
3. **Pace gate buying by the maker's supply level**, not only by a price multiple: buy while supply is MODERATE or
   better, pause at LIMITED/SCARCE. Also in the GATE phase, where the staged cap (2.2x resting) still allows a burst.
4. **Choose extraction sites by gate inputs**: survey early (drifting surveyor), `prefer_goods` = inputs,
   per-good modes (keep inputs, sell the rest, jettison junk), store ships at those sites.
   Built: a site more than `site_flight_max` (1 h) of flight from its fuel station (or `site_relocation_max` from the ship) is never chosen.
5. **Survey rule remembers permanent refusals.**

## Data to collect to decide the numbers (data-driven)

- How fast a market's supply level recovers after we stop buying (price_history per good: time from SCARCE to
  MODERATE), per market type. F52 FAB_MATS stayed at 5,206 SCARCE/RESTRICTED for 3+ hours without our buying.
- How many input units per hour move a maker from RESTRICTED to a better activity, and the lag until its export
  price falls (the F52 feeding test from 14:45, IRON and QUARTZ_SAND only after 15:45).
- Price impact per lot for buying and selling (the 5%/lot model vs measured).
- Yield shares per asteroid with and without `prefer_goods` surveys.
- Cost per gate material unit by approach: burst, trickle, trickle + supply.

## To raise once the real run's gate is built

The planner's finish estimates for the gate looked high on the first real run (84 to 142 hours early on; a wide
spread that early is expected). Compare them with the actual build time and bring it up with the user.

## Next live run: what to watch (startup v2, built 2026-12-22, never run live)

Nothing below has met the real game. Every number named is a **guess** (all are `StartupConfig` fields, `--config` JSON
sets them) until this run's `Progress.data` and decisions replace it. Read the report JSON (`data`, `decisions`,
`milestones`) and the markdown summary ("Gate makers" table); HQ's `GET /budget`, `/ledger` and `/price-history` give what the
report does not (our own buys and sales per maker).

1. **PLAN found the right makers.** The decision `gate plan: ...` should name F52 for FAB_MATS (last run's maker) with
   IRON[buy] and QUARTZ_SAND[extract], and an input maker for IRON (H60). `no maker known for [...]` means PLAN gave up after
   `plan_wait` (30 min); then check that probes had read the markets. `replan:FLEET` / `replan:EXTRACTION` decisions say what
   changed. A maker that is not the real exporter, or a missing IRON maker, breaks everything after it.
2. **The supply brake.** Decisions `gate stage ...; paused [...]` show when buying waits. Does supply ever leave LIMITED/SCARCE
   while we wait, and how long does it take (the data log's `supply` per maker over time is the recovery curve the roadmap
   lacks)? Does a pause ever last until the schedule lifts it (`behind`)? A gate that sits paused for hours with no feeding is the
   deadlock of #4 again: check the maker's supply was read recently (the watch probe must be there: `startup-watch-*` rules).
3. **The x^1.7 schedule against reality.** `gate_hours` 24 and `gate_behind_slack` 10 % are untried. Compare units missing with
   `units * (1 - t^3)` over time: if buying only starts when we are "behind" (a burst late in the run), prices will jump the way
   they did in #3; if the gate stays on schedule for 20 h and then takes 4 more, the target was too ambitious for the maker's
   recovery. Also whether GATE (entered right after FLEET; `mining_started` says when mining caught up) is reached early or late.
4. **Feeding does not burst.** Decisions `feed N GOOD (source) to MARKET`; N is capped at `feed_units_max` (40) and an operation
   is not restarted within `feed_retry` (30 min). Watch the maker's input price in the data log: SILICON_CRYSTALS fell 41 -> 9
   in one hour of feeding last time. Watch `buy` feeds' loss: `feed_loss_per_unit` 200 (20 blocked ELECTRONICS and MICROPROCESSORS on the test server, about 36 and 150 a unit under water) and `feed_total_loss` 30,000 per feed are guesses
   (IRON cost 70+ more at H60 than F52 pays last run). A feed that ends at once with a `reason` shows the cap is too tight (or
   the good is not obtainable); one that never ends shows it is not selling. Raw inputs are bought while nothing mines them and `auto` while the maker is short of them: check what the
   buying costs or earns and whether the maker's supply of the input recovers.
5. **Does feeding move the maker?** The `feed_test` decisions (one 2 h pause, `feed_test_seconds`) compare the material's
   price recovery unfed and fed, with sample counts (one run is one sample). The older question: input units per hour against the maker's `activity`/`supply` and
   its export price. The data log (`supply`, `activity`, `price`) next to the feed decisions is the measurement; read it only on
   rows with `frozen` false.
6. **Mining sites and kept goods.** The chosen site's `prefer_goods`/`goods` (decision `start extraction ...`): is it the site
   yielding QUARTZ_SAND / IRON_ORE, reachable, with a store and a transport? Do the kept goods pile up in the store (nothing
   delivers them) or reach the feeds? Does the surveyor find surveys with the wanted goods at all?
7. **Probes.** Feeds are commanded by `feed_haulers` (2) bought shuttles (`fleet` class `feeder`): check they were bought once, stay busy, and feeds that wait on them
   too often or probes are not freed. The maker watch probes (2) must sit at the makers: if scouts have taken them, prices go stale.
8. **Cash.** Nothing here has a cash plan beyond the existing budget claims (#16 is only partly addressed): watch credits
   against feeds, hauler refills, contracts and the gate's allowance, and the `refill:` decisions after the pool gives ships up.
9. **Frozen markets.** The `frozen` Decision (and the tainted note in the command-ship choice) is new. If it fires, discard the
   data-log rows from that window; if it fires on a healthy world, `freeze_reads` / `freeze_min_minutes` / `freeze_share` are too
   tight. A false positive hides the trade rate, a miss poisons the numbers above.
10. **Restart safety.** Kill and resume once mid-GATE: the plan and the data log are in the report (nothing rebuilt), feeds are found
    running by their `supply_plan` states (not started twice), the milestones `replan:*` are not repeated. A feed has only decision
    tests, no crash-replay test.

Not built and so not testable yet: the allowance's units-per-hour limit (buying is paced by the brake, the stage caps and the
trickle's credit allowance only), `trade_ships` 3 -> 5, and the after-the-gate hook is off (`next_hooks`).

## Next version

Open items, not built yet.

1. **Feed idle check is too tight.** `checks/finding.py` `feed_buy_seconds` allows 30 min, but a normal IRON_ORE round
   takes about 32 min: false alarms. Scale it to the flight time.
2. **Feeding economics.** Nothing weighs whether a feed raises the maker's output (H49's IRON output stayed SCARCE with
   IRON_ORE HIGH); the effect on the gate's price is unmeasured.
3. **Planner.** Its estimates swing widely and seemed high (raise with the user once the gate is built). Acting on its
   choices is not approved.
4. **MCP `set_budget`** cannot set the cargo fields.
5. **The run lives in the container.** Its token and progress exist only there, and only an hourly check restarts it.
6. **Quick test run** misses the under-10%-of-original target.
7. **Mining** had never run because of the flight cap (fixed in f36de75): verify the first ore live. Ships bought but
   idle for an hour should raise a check finding (7 idle ships went unnoticed for over 7 h).
8. **Cash** can run near zero between loads: confirm the fuel budget is enough. The budget also
   holds 50,000 back from growth: with little income the trade pool's first ship can wait for it.
9. **Jumps bypass the budget.** `actors/jump` buys ANTIMATTER (about 5,000) without a funding request, so it can spend
   money held by any budget, the fuel budget included. It is the only non-fuel purchase that does so.

Reported by another session, **not investigated**:

10. A quickly refused ship order was recorded with origin `adopted` and `started_at` null.
11. The attention text of a failed operation contains the whole `HTTPStatusError` string, MDN link included.
12. A refused ship order ends DONE with 0 bought; the reason is only in `skipped`.
13. HQ cannot be told to make a trade run a particular route.
14. `FleetShip` lacks the route and departure time.
15. A web UI exists, unmerged, on branch `claude/zealous-brahmagupta-fujotb` (not tried with `--serve-hq`).
16. **Operation budgets and sub budgets.** Operation budgets: a budget belonging to one operation (job), its claims
    routed to it, living as long as the operation does. Sub budgets: budgets nested inside another budget, sharing its
    target and money.
17. **Feeds should keep pace with buying.** Inputs delivered to a maker are not weighed against what we buy out of it
    (H49, 23 December 17:00-23:00: about 210 IRON an hour bought, 105 IRON_ORE delivered; IRON went from 167 to 398 and
    the IRON feed to F46 then lost too much to run). **Run the design by the user before implementing.**
