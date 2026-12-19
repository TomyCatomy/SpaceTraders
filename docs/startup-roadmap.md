# Startup script roadmap and data-driven directions

Not yet built: the startup script is changed only after a gate has been built and the plan below talked through.
Source: the CLBR1512TR and CLBR1512BG runs (2026-12-15/16); journal in `docs/live-runs/`.

## What went wrong and what is already fixed

| # | Problem | Cost | Status |
|---|---|---|---|
| 1 | TR: an accepted EQUIPMENT contract drained cash to 1.5k; everything stalled for hours | the TR run | fixed: contract buyers keep the trade reserve; budget system |
| 2 | BG: extraction never started; the chosen sites were out of fuel range | hours without mining income | fixed: only reachable sites (30c800c) |
| 3 | Gate bought late (GATE phase, 400k+) and in a burst with 4 buyers: FAB_MATS 1,391 -> 5,206, SCARCE/RESTRICTED, then stuck above the cap | ~1.5M at inflated prices, gate unfinished | partly: trickle buying from FLEET + staged caps (6ca218f) |
| 4 | Gate deadlocked on a stale price | ~4 h idle | fixed (6c408be) |
| 5 | Too few probes, then one scout operation per probe: the gate's market went unread for over an hour | decisions on stale data | fixed (9832d14, d6ad7a8, 9882ed6) |
| 6 | No surveys: survey rule aimed at an asteroid base; surveyors could not reach far asteroids | random yields, no QUARTZ_SAND | mostly fixed (70c3d89); the rule does not remember refused targets |
| 7 | Mining sites chosen by sale value, not by what the gate's makers need | inputs never mined | open |
| 8 | Loans stuck while paused, stop leaving ships held, buy-into-extraction handover, counters at 0 | manual nudges | fixed |
| 9 | Feeding the gate's maker by buying inputs: IRON costs 70+/unit more at H60 than F52 pays; loss caps stopped it in minutes; ~160 units of IRON+QUARTZ_SAND all day; FAB_MATS never moved | ~40k lost, no signal | partly: loss caps count unsold stock (e3517fa); feeding must come from own mining (open) |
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
5. **Survey rule remembers permanent refusals.**

## Data to collect to decide the numbers (data-driven)

- How fast a market's supply level recovers after we stop buying (price_history per good: time from SCARCE to
  MODERATE), per market type. F52 FAB_MATS stayed at 5,206 SCARCE/RESTRICTED for 3+ hours without our buying.
- How many input units per hour move a maker from RESTRICTED to a better activity, and the lag until its export
  price falls (the F52 feeding test from 14:45, IRON and QUARTZ_SAND only after 15:45).
- Price impact per lot for buying and selling (the 5%/lot model vs measured).
- Yield shares per asteroid with and without `prefer_goods` surveys.
- Cost per gate material unit by approach: burst, trickle, trickle + supply.
