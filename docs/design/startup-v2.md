# Startup script v2: a plan (no implementation)

Status: proposal for review, 2026-12-20. Sources: `docs/startup-roadmap.md` (review of the CLBR1512TR/BG runs),
`docs/code-map.md` (`scripts/startup/`), `docs/design/operations.md` (step 8 as built), `docs/design/budget.md`,
and a read of `scripts/startup/` (phases, policy, config, buying, crew, sites, gate_caps). Nothing here was run;
numbers from the last run (agent CLBR1512BG, home X1-QN15) are quoted from the task brief and the roadmap.
**Guess** marks what the code and docs do not support.

## 0. What the last run says, in one paragraph

The gate took 3.4 days and about 1.4M for 584 FAB_MATS because we leaned on one maker (F52) with burst buying
(1,391 -> 5,206, SCARCE) and never fed it from our own extraction; cash had no single owner (a 43-unit FABRICS
contract at ~8.3k/unit and a 328k hauler refill together drained 661k -> 48k); extraction started late, without
store/transport, at sites picked by sale value; the market was frozen by a server bug for ~2 days, which tainted the
trade, feeding and "supply does not recover" measurements. The v2 script is therefore a **planned, paced, budgeted**
run: plan the gate first, buy it slowly alongside the maker's inputs, let one budget rank every spender.

## 1. Built vs missing (what the plan may rely on)

| Area | Built (file) | Missing |
|---|---|---|
| Supply chain | `models/systems/supply_chain.py` (`inputs(good)`, `outputs(good)`), `FetchSupplyChain` (`actors/fetch`), `CacheReader.supply_chain()`, HQ `GET /supply-chain` | BOOT never reads it; nothing maps gate material -> maker market |
| Gate buying | `BuildGate` (kind `gate`, `GateParams`: `max_unit_price` per good, live `max_spend`/`borrow`), trickle + stages (`phases/trickle.py`, `gate_caps.py`), resting price (`observe_gate.py`) | pacing by the maker's supply level (`activity`/`supply` from the market read); inputs feeding |
| Feeding a maker | `supply_market` kind (`SupplyMarketParams`: `market`, `good`, `units`, `source` auto/buy/extract, `max_loss_per_unit`, live caps); extraction diversion sells at a market | no script rule starts it; no schedule of units/hour; extraction sites cannot yet be told "keep for the maker" by the script |
| Extraction | `ExtractionParams.sites[]` accepts `prefer_goods`, `goods` (per-good mode: keep/sell/jettison), `store`, `drift`, `min_value` (`actors/extraction/site.py`, `job.py`); `rank_sites` (`sites.py`) | `crew.start_command` forwards only `waypoint`, `mode`, `drift` (drops the rest); `rank_sites` ranks by value per unit, not by gate input need; sites started without store/transport |
| Surveys | `survey_sites` rule, `prefer_goods` in `SiteSpec`/`SetSite` | rule `startup-survey` follows milestones only (`SURVEYS_DONE`, `EXTRACTION_STARTED`); refused survey targets come from `DispatcherState.refused` (`Observation.refused_surveys`) |
| Budget | `runtime/budget` (`ClaimKind` CONTRACT > SHIP (by `ship_score`) > GATE; TRADE working cash; `Budget.ask/spent/release`) | the startup script's own purchases (`buying.purchase_wait`, `refill`, probes, fleet) use local reserves, not claims; contracts have no unit-price guard (`contract_rule` has no params; `ContractParams.max_unit_price` exists) |
| Refill | `phases/refill.py` (counts members incl. lent ships) | does not know where ships went on purpose: taking pool ships into extraction triggered a ~328k LIGHT_HAULER buy (roadmap #14) |
| Frozen markets | nothing (grep finds no freeze logic) | detector over `price_history` |
| Probes | parked `stay` rules per yard, `scout` rule, `scouting.py`, `topup.py` | a probe held at the gate's maker market |
| After the gate | `explore` kind (probes through gates, buys probes on arrival), `GateParams`, jump actors | no phase after EARN/DONE |

## 2. Phases proposed

Phases stay forward-only and decisions stay pure functions (`phases/`), as now. New: PLAN. Changed: GATE is no
longer a burst, EXTRACTION starts with a site plan, EARN keeps a floor of feeding.

| Phase | Enter when | Exit when |
|---|---|---|
| BOOT | agent registered (cached agent) | waypoints + shipyards read **and** supply chain read **and** construction site read (static reads, no ship needed) |
| PROBES | BOOT exit | one probe parked at each yard we buy from + scouts for the system (as now); a probe heading to the maker market is part of the target (section 7) |
| PLAN (new) | PROBES exit, or the first priced read of every gate material's maker (probes make `tradeGoods` visible only where a ship is) | `GatePlan` stored in `Progress` with a schedule and **replanned** at TRADE exit and EXTRACTION entry; exit at once if a plan can be made (else after `plan_wait`, **guess** 30 min, go on with the plan "unknown makers": buy under the v1 stage caps) |
| TRADE | PLAN exit | `trade_ships` cargo ships in the pool (as now); the first early-trade decision (section 6) is taken here |
| FLEET | TRADE exit | extraction fleet bought: miners, surveyor, siphon, stores **and** transports as bought ships (no pool ships taken) |
| EXTRACTION | FLEET exit | one extraction operation running whose sites came from the plan (section 4), or skipped by the existing timeouts |
| GATE | extraction started and the trickle has delivered more than `gate_min_share` of the schedule, or the schedule is behind by `gate_behind` | gate complete. No burst: the stage caps and the supply-level pacing stay on; only the allowance share rises |
| EARN | gate complete | credits >= `target_credits` |
| DONE | EARN exit | (hook: NEXT, section 9) |

The trickle (BuildGate alongside growth) runs from FLEET as now, but is started only after PLAN exists.

## 3. (1) Plan the gate at BOOT/PLAN

**Reads** (all cache-served, no ship): `FetchConstructionState` (materials, required/fulfilled; exists, used in
`phases/trickle.py`), `FetchSupplyChain` (global), market of each candidate maker (needs a probe there for prices),
`price_history` per gate good (HQ `/price-history`; the resting window `gate_resting_window` already uses it).

**What the plan holds** (`GatePlan`, new pydantic model in `scripts/startup/plan/`, stored in `Progress` so a resume
keeps it; mark: new files stay <=150 lines, one concern each):
- per material: units still needed, `maker` (the system market that exports it: from the markets' `exports`), `inputs`
  = `supply_chain.inputs(material)`, per input: `source` in {`extract` (QUARTZ_SAND, other raw goods from mining/siphon),
  `buy` (anything a market sells)}; the resting price, the cap (`gate_caps`), and the maker's current supply level.
- an **input feasibility** flag per input. **What is feasible, from the code/docs**: mining produces ores and sand
  (the roadmap says QUARTZ_SAND only from mining); IRON_ORE -> IRON needs a refining market and **we cannot refine**
  ourselves (no refining actor exists; "IRON ore refining is not possible"), so IRON is `buy` (cheaply where the
  maker's neighbours sell it; roadmap: H60 sells IRON 70+/unit above F52's price, the loss caps stopped it) or
  `extract` only if the system has IRON itself in an asteroid (check the survey yield list, **guess**: unlikely).
- a **schedule**: units/hour per material = remaining / (`gate_days_target` x 24) bounded by what the supply level
  allows (section 5); output: a table "material, maker, inputs, units per hour, input units per hour, expected cost".
- the plan's **expected cost range** is recorded as a Decision; if the cheapest maker plan costs more than
  `target_credits` x `plan_cost_ratio` (**guess** 2.0), the plan says so and the script still proceeds (no ability
  to choose another system before the gate).

**Files**: new `scripts/startup/plan/{model,build,schedule}.py`; `phases/early.py:boot` also fetches the supply chain and
construction (extend `observe.py` with `supply_chain`, `gate_materials`); new `phases/plan.py` + `Phase.PLAN` in
`progress.py` (resumed runs without the field default to "plan built from state", same as milestones today).
**Verification**: unit tests on `build` with a FakeServer world that has a gate, a maker market with inputs and
`add_chain` (extend `tests/harness`/`support/startup.py`); kill-and-resume test (`tests/test_startup_resume.py` style)
asserting the plan is not rebuilt differently; a replay of the last run's markets (stored `price_history`) must give
the same maker for FAB_MATS (F52) and the inputs IRON + QUARTZ_SAND.

## 4. (2) Trickle buying paced by supply, coupled with trickle supplying

**Buying rule** (replaces "stage 0 premium x resting" as the only brake): each BuildGate lot is allowed only while
the maker's `supply` is at or above `gate_min_supply` (**guess**: MODERATE; the roadmap names "pause at LIMITED/SCARCE")
**and** price <= stage cap. `GateParams` has only `max_unit_price` per good (live), so the controller does the pacing
by `UpdateOperation(max_unit_price={good: 0})` (0 = never bought, as `gate_caps.caps` already does for goods with no
resting price) when supply is low and restores the cap when it recovers. No BuildGate change needed for a first step;
a later step (**guess**) adds `min_supply` to `GateParams` if the controller's 1-tick lag (`tick_seconds` 60 s) is too slow.
Rate: at most `plan units/hour` via the allowance (`gate_caps.spend_cap`).

**Supplying**: for each plan input with a maker, start a `supply_market` operation (`source="extract"` when the
extraction keeps that good, else `"buy"` with `max_loss_per_unit` from the plan and `max_total_loss`), a few units per
window (`units` = hourly schedule x `feed_window`), never a burst: roadmap measured SILICON_CRYSTALS at F52 41 -> 9 in
one hour of feeding. The supply operation's `command` ship: with `extract` it "stays idle" (kinds.py), so a
pool or spare ship holds it (**the lent-ship accounting must count it**, see section 5). The controller restarts it when it
ends DONE, as the gate is restarted after `gate_retry`.
**Files**: new `scripts/startup/phases/feed.py` (decisions), `scripts/startup/plan/schedule.py` (rates), `gate_caps.py`
(supply-level gate), `observe_gate.py` (read maker supply from the cached market), `config.py` (`gate_min_supply`,
`feed_window`, `feed_share`). **Verification**: FakeServer maker with `drift=` and supply levels (the fake already
drifts prices; add supply levels if absent): assert no lot is bought while supply is LIMITED, and the paid price stays
under 2x resting in a replayed burst scenario (the 4-buyer case); a metric "cost per material unit" in the report (section 11).

## 5. (3) Extraction sites by gate inputs and fuel reach, store + transport, early surveys

- **Site choice**: rank = (needs of the plan's `extract` inputs the site is known to yield) > fuel reach > sale value.
  `rank_sites` (`actors/extraction/rank.py`) is value-per-unit based; add a `wanted_goods` argument that boosts a site
  whose survey/yield list contains them (the data exists: `site_goods`, surveys). Reach stays the hard filter
  (`SiteView.choices`; the 219-vs-80-fuel failure is already refused up front, `e3517fa`).
- **Start only with store + transport**: `extraction_crew` returns None unless every chosen site has a `store` and the
  operation has >= 1 transport; fleet purchase order puts stores/transports before the second miner. No pool ships taken
  (`pool_share` -> 0 by default; the refill then has nothing to misread, section 7).
- **Send the site params**: `crew.start_command` builds `sites` with only waypoint/mode/drift; forward `prefer_goods`
  (plan inputs), `goods` (`{input: KEEP}`, junk jettisoned), `drift`. **Goods kept for the maker are delivered by the
  `supply_market` op above** (diversion, `actors/extraction/diversion.py`), not by direct hand-off (CLAUDE.md "no direct handoffs").
- **Early surveys with drifting surveyors**: FLEET buys the surveyor first; the `survey_sites` rule is given
  `drift: true` (exists) and `prefer_goods` (**check**: `survey_sites` job params in `actors/jobs/registry.py`; if it lacks
  `prefer_goods`, add it); the site is chosen before the miners are bought so surveys are ready when they arrive.
  Remember refused targets in `Progress.refused_sites` (exists for extraction starts; extend to survey refusals).
**Files**: `scripts/startup/{crew,sites,policy}.py`, `actors/extraction/rank.py` (small), `config.py`.
**Verification**: crew test asserting the start command carries `prefer_goods`/`goods`/store/transport; a FakeServer world
with two asteroids (one yields QUARTZ_SAND) asserting the plan picks it even if the other sells higher; far-site test
(fuel 219 vs tank 80) stays refused.

## 6. (4) Cash planning: one budget owner

The budget exists and ranks CONTRACT > SHIP > GATE with TRADE working cash. What is left is **making the startup
script a budget citizen**:
- Ship purchases the script starts (`BuyShips` via `buying.purchase`, `refill`, `topup`) go through SHIP claims
  (scored by measured rate / price). No reserves: BuildGate is bounded by `max_spend`, trading and contracts have
  the `trading` budget (docs/design/budget.md).
- **Contract guard**: `contract_rule` passes `max_unit_price` = k x the good's resting price from price history
  (`k` = `contract_price_ratio`, **guess** 2.0), else the rule skips buying and lets extraction/market supply it. The
  43 FABRICS at ~8.3k vs 4.9k cheapest would have been refused. A single contract claim may use at most
  `contract_cash_share` (**guess** 50 %) of the cash (a budget `ask` parameter; if the budget cannot cap a claim, add
  `max_share` to `ClaimKind`/`ask` -- small, in `runtime/budget`).
- **Refill bug**: `refill` computes the shortfall from members (running + lent). The bug: ships the script itself took
  from the pool for extraction. Fix in two places: (a) default no pool ships for extraction (section 5), (b) when it does
  take one, record `progress.pool_target_cut` and compare members against `trade_ships - cut`; refill additionally
  refuses a ship price above `refill_price_ratio` x the ship's score payback (SHIP claim does this: a 328k hauler with
  no measured rate gets the default 3,000/h -> score 0.009, below cheaper claims). **Verification**: replay test of
  "pool of 5, take 1 for extraction, loan 2": no purchase.
**Files**: `buying.py`, `phases/refill.py`, `phases/topup.py`, `policy.py` (contract rule params), `runtime/budget` (cap).

## 7. (5) Frozen-market detection

New `scripts/startup/observe_freeze.py` (pure, over cached `price_history` rows, no extra API calls):
a market is *stale-frozen* if, over its last `freeze_reads` reads (**guess** 8, i.e. ~4 h at `scout_refresh` 30 min),
every tradeGood price **and** supply level is identical **and** we had no ship there and bought/sold nothing (ledger).
The world is *frozen* when at least `freeze_share` (**guess** 80 %) of the system's markets we did not trade are
stale-frozen. Effects while frozen: (a) `choice.py` and `income.py` rates stop updating (the last unfrozen values are
kept; the report notes "rates from before the freeze"); (b) the pacing in section 4 takes no decision from supply
recovery (it keeps the last cap, buys nothing new above resting); (c) feeding continues only at the planned trickle;
(d) a Decision `frozen: true/false` and a `progress.freeze_since` for the journal; (e) the measured recovery data is
tagged `tainted` (section 11). On unfreeze, one replan (section 3). **Verification**: FakeServer with a `freeze()` switch
(**build**: the fake drifts prices with time; add a flag that stops it); assert detection within `freeze_reads`
and no false positive while one market is traded.

## 8. (6) Early trade/hauler economics and the command ship

Evidence: contracts ~85 % of income before the unfreeze; a LIGHT_HAULER (328k) earned 164k in ~30 min **only after
unfreeze**; trade ~0 while frozen. So: (a) the command ship does contracts until the completed contract runs of a 5 h rolling
window lose money (decision 4; built in step 4: `contract_window.py`, `choice.py`); the frozen flag is logged next to it;
(b) the first cargo ships stay shuttles (110k, best cargo per credit, `cargo.py`); a LIGHT_HAULER is bought only when the
SHIP claim's score (measured rate/price) of trade ships beats other claims -- no manual rule (this is the budget's job,
section 6); (c) `trade_ships` starts at 3 (**guess**; was 5) until a trade rate has been measured on unfrozen data, then
refills up to 5. **Files**: `config.py`, `choice.py`, `observe_freeze.py` hook. **Verification**: `test_startup_choice.py`
cases with a frozen flag.

## 9. (7) Probes and scouting; (8) run-state hygiene

- A **gate-maker probe**: a `station` rule with `stay` and `unique` at the maker market from the plan (like the yard
  rules in `policy.py`), bought in PROBES; prices are visible only while a ship is there (CLAUDE.md gotcha), so this is
  how the supply level and price for pacing are read continuously. The scout rule keeps the other markets.
- **Flapping rules**: `startup-survey` is wanted only while `phase >= FLEET`, extraction not started and
  `short`; every restart re-evaluates `obs.surveys < min_surveys` as the cache fills/expires, so it flips. Fix: make the
  rule a function of **milestones only** (`SURVEYS_DONE`, set once when `min_surveys` valid surveys were seen, never
  unset) and keep it until `EXTRACTION_STARTED`; `rules.rule_commands` already keeps an equal stored rule. Add a test
  that two ticks with the cache emptied between give no AddRule/DeleteRule.
- **Idempotent resume**: every new decision is derived from state or a milestone (no counters), as the doc says;
  `GatePlan` in `Progress`; supply operations found by label `startup:feed:<good>` (`labels.py`), not started twice.
- **Watchdog notes**: the container going away is an environment limit; the script writes a `heartbeat` (time, phase,
  credits) into the report each tick so an external watchdog can restart it; document the restart command in the
  summary file. No code in the container can help while it is down.
**Files**: `policy.py`, `progress.py`, `phases/labels.py`, `summary.py`.

## 10. (9) After the gate: hooks only

**Superseded:** there is no EARN phase and no hooks any more. The run is DONE (and exits) the moment the home gate is
complete (`finish.py`); what follows is `scripts/expand` (`expand.md`). The EARN rows above are history.

`Phase.DONE` becomes `NEXT` (not built): the script leaves **hooks**, no behavior: (a) a `Progress.next_stage` record of
the jump-gate connections (read via fetch actors); (b) the ships to jump with are the probes (`explore` kind: probes
expand through gates, buying more on arrival; exists); (c) ships bought in the new system need a shipyard there, so the
hook is a Decision naming known shipyards in connected systems; (d) arbitrage: the trade pool is cross_system-capable
(**check**: `allow_jump`/`cross_system` flags, CLAUDE.md gotcha) but each jump costs ~5,000 (ANTIMATTER) + cooldown, so it
needs a net-rate gate in `choice.py`. Config flags default off. **Files**: `phases/late.py`, `config.py` only.

## 11. Implementation steps (each <= 1 Sonnet sub-agent, independently mergeable, in order)

| # | Step | Depends on | Files (main) | Test |
|---|---|---|---|---|
| 1 | Policy hygiene: survey rule milestone-driven; survey refusals remembered | none | `policy.py`, `progress.py`, `rules.py` tests | `test_startup_rules.py` |
| 2 | Forward site params in `crew.start_command` (`prefer_goods`, `goods`, store/transport must exist) | none | `crew.py`, `phases/extraction.py` | `test_startup_extraction*.py` |
| 3 | Frozen-market detector + `frozen` Decision; FakeServer `freeze()` | none | `observe_freeze.py`, `tests/harness/fake_server` | new `test_startup_freeze.py` |
| 4 | Contract guard (`max_unit_price` from price history; claim share cap in the budget) | none | `policy.py`, `runtime/budget` | `test_budget*.py`, `test_startup_rules.py` |
| 5 | Refill fix: pool target cut, SHIP claim for refill/topup/fleet purchases | 4 (budget share) optional | `buying.py`, `phases/refill.py`, `topup.py` | `test_startup_refill.py` replay |
| 6 | BOOT reads + `GatePlan` model/build (no schedule yet) + `Phase.PLAN` | none | `plan/`, `observe.py`, `phases/early.py`, `progress.py` | plan unit tests + resume |
| 7 | Schedule + maker-supply pacing of BuildGate caps | 6, 3 | `plan/schedule.py`, `gate_caps.py`, `phases/trickle.py`, `observe_gate.py` | `test_startup_trickle*.py` burst scenario |
| 8 | Site ranking by plan inputs; early survey with `prefer_goods`; drift surveyor | 2, 6 | `rank.py`, `sites.py`, `policy.py` | far-site + QUARTZ_SAND world |
| 9 | Feeding: `supply_market` per input, `startup:feed:*` labels, restart on DONE | 6, 7, 8 | `phases/feed.py`, `labels.py` | crash-replay + no-burst assert |
| 10 | Maker probe `stay` rule; probes target includes it | 6 | `buying.py`, `policy.py`, `scouting.py` | `test_startup_probes*.py` |
| 11 | Early trade tuning: frozen-aware `choice.py`, `trade_ships` 3 -> 5 | 3 | `choice.py`, `config.py` | `test_startup_choice.py` |
| 12 | Data logging (below) in the report | 3 | `progress.py`, `summary.py`, `observe_*.py` | report golden file |
| 13 | NEXT-stage hooks (Decision only) | 6 | `phases/late.py`, `config.py` | decision test |

Order rationale: 1-5 are small fixes of confirmed failures and can ship before any new behavior; 6-10 are the

### As built (status 2026-12-22)

Steps 1-9 and 10, 12, 13 are built; 11 only in part. Where the code deviates from the plan above:

- **6 (PLAN)**: the reads are in PLAN, not BOOT, so BOOT's exit is unchanged. `plan/` (`model`, `build`, `schedule`, `feed`),
  `phases/plan.py`, `observe_plan.py`. Replanned once on entering FLEET and once on entering EXTRACTION (`replan`; `merge_plans`
  keeps `built_at`, each material's starting units and any known maker).
- **7 (pacing)**: the price cap per unit of a gate material is one formula (user, 2026-12-24; it replaced the stage
  multiples of the resting price, the maker-supply pause and the surplus multiples): `(1.5 + 3 x^3) x base price`
  (`gate_cap_start`, `gate_cap_rise`), x the units of all the gate's materials delivered / required, the base price the
  first one read at its seller (BuildGate's `base_prices`, kept in `Progress.gate_base_prices`; the resting price until
  one is read). `gate_caps.caps`; `phases/trickle.py` applies a changed cap to the running gate at once.
  `gate_max_unit_price` still overrides it. The schedule (`plan/schedule.py`) no longer brakes buying.
- **8 (sites)**: site choice only: `SiteRank.found`, `usable_choice(..., inputs)`, `plan.wanted_goods` (the plan's `extract`
  inputs plus the raw goods of bought inputs, e.g. IRON_ORE); the chosen mining site's `prefer_goods` are those it yields and its
  `goods` mode for them is KEEP. The survey rule is unchanged (it already tours every candidate, drifting).
- **Extraction in the background** (user, 2026-12-22): EXTRACTION never blocks and nothing is skipped; `extraction_wait`
  is gone. The siphon starts alone, the mining site is added by member commands once surveyed (`phases/mining.py`,
  milestone `mining_started`). `surveyors` 3, each touring its own share (`survey_sites` `share`); a mined feed waits
  until a running site yields its good (`Observation.mined`).
- **Buying supplements mining** (user, 2026-12-22): a raw input is bought while no site yields it, and bought beside
  the mining (`source: auto`) while the market fed is still short of it (`plan.feed_source`).
- **Several mining sites** (user, 2026-12-22): the extraction runs up to `mine_sites` (2) mining sites so every raw
  good the plan wants is mined (`phases/mining.py` `further_site`); 4 miners, shared between the sites.
- **Flight cap** (user, 2026-12-22): a mining, siphon or survey site is used only if each ship that would work it
  flies there from the site's nearest fuel station (DRIFT included) within `site_flight_max` (1 h), and can get
  there from where it is within `site_relocation_max` (8100 s, one relocation; user, 2026-12-23); else it is
  skipped. Set-up sites stay. A
  surveyor that strayed out of range still surveys within the miners' range.
- **Surplus buying** (user, 2026-12-22: idle credits go into the gate): from `gate_surplus` credits
  the gate spends without the trickle's allowance, down to that floor (the cap is the formula above). Feeding runs 4 shuttles, scarcest input first, none for a well supplied one. The gate
  may borrow `gate_surplus_buyers` (4) pool ships.
- **Measured fleet sizes** (user, 2026-12-24; replaces `trade_ships` as the pool's size from FLEET on and the
  `needed_ships` rule once sales are measured): the rule is in `scripts/startup/__init__.py` (`sizing.py`, `haul.py`).
  `haul_price_impact` (0.5) is a guess. Sale markets need no rule of their own: transports sell on a sale route, which
  already spreads by price, distance and our own impact.
- **Feed losses** (2026-12-24): a feed may lose `feed_premium_share` (0.25) of what its gate material costs above
  resting per input unit, at least `feed_loss_per_unit`; one that could buy nothing is not started (`priced:` line).
  Whether a material is worth feeding is judged at its current price.
- **Measured planner, log only** (user, 2026-12-22): `checks/` flags what is not doing its job, `rates/` measures price
  steps, recovery, trader income and feeding cost, `planner/` simulates settings; `shadow.py` logs both as `check:*` and
  `planner` decisions. Nothing acts on them. Next, after comparing: the planner sets caps and buyers, then moves ships.
  Unmeasured: whether feeding speeds recovery (needs an unfed stretch).
  `experiment.py` makes one: once, with a surplus, no new feeds for the maker of the material with the most left until
  `feed_test_seconds` (2 h; 0: off) after its feeds ended; then a `feed_test` decision compares recovery unfed and fed.
- **9 (feeding)**: `phases/feed.py` (EXTRACTION and GATE): one `supply_market` per (maker, input) plus IRON_ORE to IRON's maker; a
  window's units at the schedule rate (cap `feed_units_max`), restarted `feed_retry` after the last start; `buy` capped by
  `feed_loss_per_unit` / `feed_total_loss`; command ship = one of `feed_haulers` (2) light shuttles bought for feeding (the job needs a hold), kept out of the other roles. Labels `startup:feed:<good>`.
- **10 (probes)**: a parked probe at each gate maker's market (`obs.watch`, `watch_markets`, `watch_max` 2, `startup-watch-*` rules).
- **11 (early trade)**: only a note: `choice.py` marks a trade rate measured while frozen as tainted. `trade_ships` stays 5.
- **12 (data)**: `Progress.data` (`datalog.py`), a row per maker good every `data_every` s, and a summary table.
- **13 (NEXT)**: `next_hooks` (off by default): EARN records the gate's connections and the shipyards beyond in `Progress.next_stage`.
- **Decided: no GATE-entry rule.** GATE starts at once after FLEET (extraction runs in the background); the supply brake and the
  schedule pace the buying (user, 2026-12-22). Revisit with the first run's data.
- **Not built**: a crash-replay test of the feed (decision tests only), the units-per-hour allowance limit, `trade_ships` 3 -> 5,
  our own buys/sales per maker in the data log (the HQ ledger has them).

What to watch in the next live run: `docs/startup-roadmap.md`, "Next live run".

new planning chain; 11-13 after data. Steps 1-4 are independent and can run in parallel.

## 12. Data to log in the next run (from the roadmap; every row carries `frozen`/`tainted`)

- price_history per gate material and each maker input, with `supply`/`activity` and our buys/sales: time from SCARCE
  to MODERATE after we stop (per market type); feeding test: input units/hour vs maker export price lag.
- price impact per lot for buy and sell (the 5 %/lot model vs measured): `(price_before, lot, price_after)`.
- yield share per asteroid with and without `prefer_goods` surveys; per-site hours to first sale; store fill.
- cost per gate unit by approach (burst/trickle/trickle+supply); the plan schedule vs delivered per hour.
- cash timeline by claim (budget `GET /budget`), contract unit price vs resting, trade rate per pool ship and per ship type.
- freeze metrics: share of stale markets per tick, `freeze_since`.

## 13. Risks

- The plan's inputs may be unobtainable (IRON not mineable, only `buy` at a loss); the schedule then caps gate speed
  at what feeding allows -- the gate gets slower but cheaper (the roadmap's own conclusion). Accept, record.
- Pacing by supply level may stall the gate (the 4 h deadlock of roadmap #4 was a stale price); `plan_wait`, a max-age
  on the supply read and the maker probe (section 9) mitigate; add a "stalled" Decision after `gate_stall` hours.
- Supply levels we need are only visible with a ship at the maker; a probe parked there is the dependency (step 10).
- Budget claims for startup purchases touch `runtime/budget` (shared with HQ); keep changes additive, `budget=None` tests intact.
- Frozen-detection thresholds are guesses; a false positive suppresses trade rates. Log both, make `freeze_*` config.
- Everything measured before the unfreeze is tainted; defaults here that came from it (`trade_ships`, the 1.15 premium) must be re-set from step 12's data.
- A new phase (PLAN) changes stored `Progress`; resume of an old store must treat it as already past.

## 14. Decisions for the user (with a recommendation)

1. **Pacing floor**: pause gate buying at supply LIMITED (buy at MODERATE or better) or at SCARCE only? Recommend LIMITED: slower, but never repeats the 3.7x price jump.
2. **Gate speed target**: accept a longer gate (e.g. 5-6 days) if it costs under ~800k, or keep ~3 days at ~1.4M? Recommend the cheaper, since cash is the scarce resource early and the market's unfreeze already hurts less.
3. **Feed IRON by buying**: allow buying IRON at a loss up to a cap, or only feed what we mine (QUARTZ_SAND) and accept a slower maker? Recommend capped buying (`max_loss_per_unit` small, `max_total_loss` low) after step 9 data; start extract-only.
4. **Contract guard**: refuse contract goods above 2x resting (guess) even if that leaves a contract unfulfilled (reputation/penalty unknown to us)? Recommend yes, with cash share cap 50 %.
5. **Pool ships for extraction**: stop taking pool ships (buy stores/transports; ~110k each) or keep sharing? Recommend stop sharing; the refill bug disappears and ship claims decide purchases.
6. **Scope of the first merge**: ship steps 1-5 (fixes) first and live-test them before the planning chain 6-10? Recommend yes.

## Decisions (user, 2026-12-20) - these override the recommendations above

1. Gate buying pauses at supply LIMITED (`gate_min_supply` = LIMITED).
2. Target: gate complete in **under 24 hours**, as soon as possible (the gate is what holds back inter-system
   expansion). Speed beats cost: paced buying must still hit a deadline schedule; supply pacing is a brake on
   price, never a reason to miss the 24 h target (when behind schedule, buy at the cap).
3. Feed IRON by capped buying (profitable at unfrozen prices) from the start. In addition, mine IRON_ORE and sell
   it where IRON is made from it (H60 imports IRON_ORE, exports IRON) to keep IRON cheap in that market. Part of
   step 9 (feeding) and step 8 (site choice: iron-ore-rich sites count for the plan).
4. Contracts run until they lose money over a **5-hour rolling window, counting only completed contract runs**
   (revenue and expenses of unfinished runs are ignored). This replaces the 2x-resting-price guard and the 50%
   cash-share cap of step 4: no price guard; the rule is the rolling profit test.
5. Stores and transports for extraction are bought, not taken from the pool (simplistic is fine for now).
6. Order: ship steps 1-5 first and live-test them, then decide on the planning chain.
