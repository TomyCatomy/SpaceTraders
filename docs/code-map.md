# Code map

Per-package descriptions, moved verbatim from CLAUDE.md. Read the section of the package you are about to change before changing it.

## `client/`

- `client/` – API wrappers. `Client.get_client(auth_token, faction, agent_symbol)` is the async factory entry point. It builds one shared `InternalClient` and injects it into the per-domain wrappers exposed as attributes: `agent`, `contracts`, `fleet`, `systems`. If the given token is invalid or missing (`is_valid_auth_token` probes `/my/agent` and treats 401 as invalid), it registers a new agent with a random symbol and sets the returned token.

## `models/`

- `models/` – pydantic models for requests and responses, grouped by domain (`agents/{requests,responses}`, `contracts`, `factions`, `fleet`, `systems`). Checked against the official OpenAPI spec (`https://api.spacetraders.io/v2/documentation/json`); some class names differ from the spec's.

## `scripts/haul/`

- `scripts/common/haul/` – inter-system trading with the big-hold ships of a running HQ (`docs/design/haul.md`): a pure HTTP client. Pure planner (`model`, `impact`, `universe`, `pairs`, `deal`, `plan`, `penalty` and `refit`: the shortfall penalty), then `hq`, `look`, `fleet` (takes freighters out of trade pools and holds them), `dispatch`, `orders` (each leg a `sequence` actor), `settle`, `controller`, `record`, `service` (runs it, never two on one report); `trip` records each haul's plan and actuals, `gap` sums their difference by cause (`python -m scripts.haul.gap haul.json`). `scripts/haul/` is its command line; `scripts/expand/haul.py` runs it beside expand.

## `runtime/`

- `runtime/` – actor runtime: `state/` (persistent `BaseState` trees), `actor/` (`Actor` base, `ActorRunner`, `Call`, `Spawn`), `store.py` (SQLAlchemy `StateStore`: `actors` and `leases` tables), `db.py` (`RuntimeBase`/`CacheBase`: `runtime` and `cache` schemas; on SQLite the cache is `state.cache.db`, attached), `cache_tables/` (cache tables: ships, systems, waypoints, waypoint traits, markets, market goods with prices, shipyards and their ship types with prices, agents, contracts, `price_history`: every priced read, one point per good, `trade_records`: every agent's transactions seen in market and shipyard reads, `constructions`: sites as last seen, for views only), `fetch_cache.py` (`FetchCache` hook, set as `StepContext.cache`), `cache/` (`SqlFetchCache(store.engine)`, the persistent `FetchCache`, with `invalidate_list(key)`; `note_bought` adds a purchased ship to the fleet list and `forget_ship` takes a scrapped one out; ships are served as of now, ended flights IN_ORBIT, `present.py`; `CacheReader` queries such as `cheapest(good)`; write-back `note_*` methods), `writeback.py` (`note_response` / `note_ship` / `note_bought` / ...: steps write what action responses show into the cache, if it takes them, including the credits moved into the `ledger` (`ledger.py`: entries per ship and per top-level actor; `CacheReader.earnings`)), `control/` (`Command`s and `DispatcherControl`, the dispatcher's control API; `operations.py`: `StartOperation` (with `replace`: stops the single-ship operation holding a ship; refuses pool / extraction / multi-ship holders), `AddMembers`, `RemoveMembers`, `MoveMembers`, `StopOperation`, `UpdateOperation`; `automation.py`: the rule commands; `allocation.py`: `hold_ships`, `release_ships`; `extraction.py`: `set_extraction_sale`, `remove_extraction_site`; `buying.py`:
`buy_ships` (`BuyShipsOrder`: buy and hand over, `then` checked before buying)), `events/` (`supervisor.events`: a non-blocking `EventBus` of `RuntimeEvent`s, published after every committed step, control change, start and finish; bounded per-subscriber queues that drop and send `lagged` instead of blocking), `supervisor/`, `leases.py`, `clock.py`, `step_lint/`, `api_usage/` (`ApiUsageRecorder`: a scheduler observer
  counting every sent request per minute, endpoint template, method, priority, source (top-level actor kind) and
  status class into the runtime table `api_usage`, flushed every 60 s and on exit; `ApiUsageReader` and the pure
  views behind HQ `/requests*`).

## `runtime/budget/`

- `runtime/budget/` – the budget, the one owner of the agent's credits (design: `docs/design/budget.md`): `Budget`
  (`StepContext.budget`, None = off; persistent `budget_requests` table, and `budget_specs` for the budgets beside the
  default one, HQ `/budget/budgets`, each may hold an allowance per period (`refill_seconds`) and one-time drops, `refill.py`; `ask` / `spent` / `release` / `release_owner` /
  `sweep` / `room`), the pure ranking (`ranking.py`: contract goods, then ship purchases by expected payback per credit
  (`scoring.py`), then the gate; trade working cash unranked), `BudgetTag` (how BuyGood is told to ask),
  `budget_view` (HQ `GET /budget`, `waiting_on_cash` attention items). Spenders: BuyGood with a tag (contract goods,
  gate), BuyShips (`actors/buy_ships/budget.py`), TradeState (`actors/trade/budget.py`), JumpTo (`actors/jump/funding.py`); never keep a reserve of your own (money held back is a budget no request is routed to).
  Claims are released at the end of their owner's runner, swept by the dispatcher's PLAN, and lapse after 30 min.

## `actors/`

- `actors/` – concrete actors: `fetch/` (`FetchShip`, `FetchShips`, `FetchWaypoints`, `FetchMarket`, `FetchShipyard`, `FetchJumpGate`, `FetchConstruction` (never cached), `FetchAgent`, `FetchContract`, `FetchContracts`: one read each as a `Call`-able sub-actor with a typed `result` and a `max_age`), `navigate/` (`NavigateTo`, one hop; sets the flight mode, buys FUEL as cargo and refuels from it when told), `travel/` (`TravelTo`, multi-hop with refuel
  stops, FUEL carried in the hold, an escape fuel reserve on arrival and DRIFT when CRUISE cannot get there; with
  `allow_burn` (off by default) BURN hops too, the fastest route with more refuel stops; with a `time_value`
  (credits/s) routes are ranked by time at that value plus fuel burned, so BURN only where it pays; a
  `SequenceBase` whose steps are its hops, one `NavigateTo` each; a `dest` in another system needs `allow_jump`
  (default off: NoRouteError) and then runs a `Journey` (`journey.py`: TravelTo our gate, `JumpTo`, TravelTo on; one
  jump only)), `jump/` (`JumpTo`, kind `jump`: one jump from the gate the ship is at, waiting out a cooldown, never
  repeated after a lost response; `JumpLink` / `cached_links` / `gate_view`: links and jump costs from the cache,
  `DEFAULT_ANTIMATTER_PRICE`, `DEFAULT_JUMP_COOLDOWN` (a guess, used only where no jump was observed: the jump response's cooldown is cached per system pair in `jump_cooldowns`, `jump_cooldown(reader, origin, dest)` is the one reader planners call); HQ `/systems/{s}/jump-gate`), `sequence.py` (`SequenceBase`: steps run one after
  the other as sub-actors, with hooks `build_step` / `step_done` / `step_failed` / `before_step`; `SequenceActor`
  (`SequenceState`, kind `sequence`): the plain one over a list of actor templates), `cyclical/` (`CyclicalActor`:
  one cycle of a ship's work, then it ends and its parent starts the next; parts `init` / `reset` / `terminate` /
  `start` (a `ConditionState`) / `task`, each an actor or None (skipped); the `prepare` flag INIT / RESET (default) /
  TERMINATE picks init or reset before the condition and task, or terminate instead of them, once no more work
  will come), `sell/` (`SellCargo`: sell what is aboard, each good at the best known market; the suppliers'
  `terminate` part), `contract_plan/` (`PlanContract`: picks or negotiates a PROCUREMENT
  contract, finds a seller per good (cheapest known, else nearest), decides per good once whether running
  extraction operations carry part of it instead of or besides buying (`sourcing.py`: a pure documented rule, an
  operation is used only if its opportunity cost, its normal profit over the time it would be diverted, is below
  what buying the same units costs, and extraction supplies at most what it yields in twice the buy-only time, the
  rest is bought; job param `extraction` `auto` (default) / `never`; recorded as `ContractPlanState.sourcing`, shown on
  HQ `/operations`), builds one supplier per buying ship, accepts, asks the operations to carry their share (phase
  DIVERT: `diversion_request()`, served by the dispatcher through `claim_diversion` like loans, the operation does
  every delivery itself: `actors/extraction/diversion.py`, a claim on its state that puts a DeliverContract before its
  sale, lapses with its window or when the plan ends; FulfillContract counts what the operations still owe as
  pipeline, `ContractState.diverted`), then `Call`s FulfillContract; operations of other systems count too when cached built gate links join them to the plan's system (`xsys.py`: route there and back, 2-way ANTIMATTER in `jump_cost`, cooldowns in the lead; the transport's DeliverContract jumps with `allow_jump` + `via`, delivers and returns to where it started; buyers and sellers stay in the plan's system; each jump's ANTIMATTER is a JUMP budget claim, `actors/jump/funding.py`); the `contract` job (there is no `mine_contract`
  and no miner/hauler role: mining a contract's good is the extraction operations' work); buyers may leave a
  running haul after their batch (`ContractState.leaving` / `gone`); its `burn` (job param, default true) and `time_value` (default `CONTRACT_TIME_VALUE`, 20
  credits/s, a documented constant) are passed into every supplier part and drop-off, so all of the contract's trips
  may BURN where it pays; with `borrow` (default 3) it asks the Dispatcher, before building suppliers, for up to that
  many pool ships as extra buyers when the bought goods need more holds (`BaseState.ship_request`/`offer_ships`,
  phase BORROW, waits `BORROW_WAIT`); the ships go back to their pools when the plan ends; buyers are paced by the
  contract's payment per unit (`limits.py`: a soft `pace_above` that sizes batches but never stops a buyer, so an
  accepted contract never stalls on price; an explicit `max_unit_price` replaces it as the one, hard, limit); before accepting it records
  `expected_margin` (`margin.py`: payment less goods at known prices and CRUISE fuel) and accepts even at a loss
  (`accepted_at_loss`: no decline endpoint, negotiating is refused while an offer is open; it never waits for a better
  one)), `contract/` (`FulfillContract`: receives an accepted contract and supplier templates; spawns
  capped batches of them so that the batches' reported `pipeline` covers what is still needed, cuts them
  (`cut_supply`) when too much flows, fulfills, then winds the suppliers down with a TERMINATE batch each;
  `stop_contract` gets there early; `impact.py`: limited buyers get per market only the units that market sells
  under their limit, less running batches there; the rest `waiting`, never a failure; a soft limit
  (`SupplierState.soft_limit()`) holds nothing back: every batch the good needs goes, whatever the price), `supply/` (the interfaces: `SupplierState` (a good, a cap `units`,
  a `dropoff`, the reported `pipeline`, the `prepare` flag for its cyclical actors, `price_limit()`), `DropOffState` ("do Y with the
  good on this ship") and `AcquireState`; `BuyGood` (with a price limit: re-reads the price every lot and takes
  turns at a market, `trade_lease`, `turns.py`); `impact.py`: `observed_step` (price step per lot from our ledger),
  `price_now`, `units_under` (units bought before the price passes a limit); `DirectTradeSupplier`: one cyclical actor whose task is
  `SequenceActor([BuyGood, drop-off])`), `multi_step/` (`MultiStepSupplier`: a list of steps of `CyclicalState`
  templates, one per ship; first-step tasks acquire then `OfferState` (stand by at the meeting point), later steps
  wait on a `ReceiveState` condition there; the last step's task ends with the drop-off; the supplier itself does
  every transfer between ready legs and restarts haulers while their givers run), `deliver/` (`DeliverContract`, the contract drop-off, with `allow_jump` / `via` / `back`: a contract in another system, then back to `home`; the
  `deliver` job), `trade/` (`TradeRoute`: the pure planner `plan_trades` picks the best
  good/buy/sell route from cached prices (moved by our ledger trades since each read and by the other trade actors'
  pending plans: `impact.py`, against herding), each leg priced in CRUISE and (with `burn`, default true) BURN, then buys,
  travels (valued at the plan's profit per second) and sells in rounds; DONE with a `reason` when no route
  pays; `history`: each round's plan next to its outcome; the `trade` job; `cross_system` (off by default, live): what is bought where the ship is may
  also be sold up to `max_jumps` (2) jumps away (`systems.py` `trade_reach`), the sell price `jump_margin` (0.1) less,
  ranked per hour with the home routes, each jump priced at its ANTIMATTER and its cooldown as time
  (`plan_trades(jumps=)`, `TradePlan.via`), and the trade is chosen by the best sequence of `lookahead` (5) trades it
  starts (`lookahead.py` beam search over `universe.py`); expand leaves such pools' size alone), `dispatcher/` (`DispatcherActor`, a persistent actor assigning jobs to idle
  ships per policy, and `Dispatcher`, the long-running object implementing `DispatcherControl`, with the manual
  allocation commands over `MultiShipControl` and the pool views; ships taken out of pools are `held` from it; `lending.py`: lends idle pool ships and `lendable()` copies (a trade round with an empty
  hold), never a pool's last running copy, to actors that ask (`ship_request`), recorded in `DispatcherState.loans`
  and in the pool's `lent` (the pool does not end while a ship is on loan); when the borrower ends each ship rejoins
  its pool, which runs a copy on it again, or the pool gives it up (`unlend`)), `jobs/` (`JOBS`
  registry: job kind -> state factory; register new job kinds there, never edit the dispatcher; a factory registered
  with `wants_context=True` also gets a `JobContext` with the cache reader, the idle ships and the running actors;
  `station` with `then` (as `/ships/buy`'s) runs a `Station` actor (`actors/station.py`) that hands the ship over on
  arrival through the dispatcher's handover machinery, never idle),
  `scout/` (`ScoutMarkets` spawns one `ScoutProbe` per probe with `wait="any"` and restarts failed ones with
  backoff; each probe parks at or rotates through its markets and re-reads them once per `refresh` at BACKGROUND
  priority (and the shipyard, where the market is one), so prices reach the cache; a probe never leaves a waypoint
  without reading its market and shipyard unless the cache shows a read under a minute old (`here.py`, a user rule),
  and visits where it is first, then never-read shipyards, then never-read markets; the
  `scout` job's probes are `balanced`: after every market each takes its share of `system_shares` (the system's
  closed tour cut into arcs of about equal work, `split.py`, matched to probes keeping what they scout, `shares.py`),
  computed alike by every probe and by the job for newcomers (a probe with `reread`, exploration's, leaves the
  least promising trades out of rounds that do not fit it: `lean.py`, `value.py`; with refresh tiers, `tiers.py`, a round
  reads only the markets due against their own target, the most overdue first when behind, and `probe_need` counts a
  market read every k-th round as a k-th; the tiers come from the running actor's `refresh_tiers()`, the exploration's
  `market_ages` / `market_age_default`, `explore/tiered.py`), so shares follow probes as they come and go, with no
  handoff; `CacheReader.first_read(system)` and HQ `/systems/{s}/scouting` show first-read progress and shares),
  `explore/` (`Explore`, kind `explore`, one at a time (lease `explore`): probes expand through the jump gates; claims
  (one probe per system) live in its state; per probe it spawns `TravelTo` (`allow_jump`, `via`), `BuyShips` (small
  orders from the cheapest priced yard per destination, `purchases.py` and `source.py`, `then` hold) and a `ScoutLeg` (balanced
  `ScoutProbe` rounds until `first_read` is complete: onward probes leave only then); a new system's probe reads its
  shipyard price first (`yards.py`); params `max_probe_price`, `probes_per_system`,
  `max_probes`, `max_systems`, `max_depth`, `keep_scouting`, `spare_after`: a probe leaves a system only if it did
  without it that long (`need_history.py`, on the state); a new or restarted exploration takes over a FAILED one's systems, gates and probes once, `inherit.py`; the `explore` job; HQ `GET /explore`; claims go by tradeable goods within 2 jumps per jump (`goods.py`, `claim_order`), with unclaimed markets' listings read by a BACKGROUND `explore_listings` child, `goods_round.py`),
  `buy_ships/` (`BuyShips`: buys an order of
  ship types with a "presence" ship at the shipyard (by default the cheapest known yard per type in ANY known system
  the presence ship can reach, jumping there, several jumps via TravelTo `via`; `delivery` (off by default) ranks by
  price + fuel, jumps and ship time at `time_value` to where the ship is first needed (`deliver_to` / `then`), top 3
  in `sources`; a ship bought away from its target goes there by a `station` job first (`deliver.py`); a given
  `shipyard` or `system` keeps the old in-system choice), or with none
  where a ship of ours is already docked there (a `stay` probe), one purchase per step; counts what is still needed from the
  fleet listing, never from counters; the `buy_ships` job grows the fleet to a target; `allow_jump` / job param `jump`:
  the presence ship jumps to a shipyard in another system; `then` (also the `BuyShipsOrder` command and HQ `POST
  /ships/buy`): what each ship bought is for (a job, a hold, a running pool or extraction by role; one for all or a list
  in purchase order), claimed in the purchase commit and handed over by the Dispatcher (`actors/dispatcher/handover.py`,
  recorded in `DispatcherState.handovers`), never idle in between; `known_fleet()` keeps the dispatcher off ships
  the order has not listed yet; the order waits in HAND until each is `handed`; `max_unit_price`), `prospect/` (`ProspectSystems`: reads our jump gate, its construction and connections, and every connected system's waypoints and markets into the cache, no ship needed; `system_prospects` guesses each system's best trade routes from listings at typical known prices, for ranking; HQ `/systems/{s}/prospects`; `opportunities/`: `Prospecting`, read-only views over every known system from real cached prices, reusing `plan_trades` (`plan_routes`), `rank_sites` / `with_earnings` / `nearby_markets`, `known_links` + `multi_jump_links` and `ship_prices`: trade routes intra and inter (net of jumps; per hour over the full cycle buy->sell + return sell->buy, return jump included: `leg_seconds`, `return_seconds`, `cycle_seconds`, `return_cost`, `cycle.py`; `plan_trades` unchanged; with `ship` (a cached ship; `reach.py`, 404 unknown, 422 no cached position) each route also has `reach_seconds` / `reach_cost` (that ship's one-off trip to the buy market, jumps included, priced by `cycle.best_leg`) and `first_cycle_per_hour`, and `rank=first_cycle` orders by it), extraction sites with spot markets and drone sellers, ship price outliers, one ranked list; HQ `/prospects*`), `construction/` (`SupplyConstruction`, the construction drop-off: travel to the site,
  dock, supply what is aboard, capped at what is still required), `build_gate/` (`BuildGate` + `gate` job: reads the
  site each round and buys each missing material at the cheapest known seller with DirectTradeSuppliers whose BuyGood
  re-reads the market every lot and stops above the round's unit price (`stop_above`: `max_unit_price`, else the known
  price x 1.25), within the credits and `max_spend`, at most `units_under(...)` per material less running batches (the rest
  waits); borrows pool ships like contracts; no ship of its own needed via `POST
  /actors`), `stay.py` (`Stay`: hold a ship at a waypoint until cancelled, e.g. a probe at a shipyard; the `stay`
  job), `multi_ship/` (`MultiShipState` pools: an actor template run once on each ship of a changing set
  that meets `ShipPrerequisites`, DONE when every copy has ended and no ship is on loan (`lent`); a copy that ends
  DONE `out_of_work()` (a trade run with no paying route) runs again after `NO_WORK_RERUN` (`reruns`), so such a pool
  ends only when its ships are taken out; `CyclicalMultiShipState` takes only cyclical
  templates, with an optional init actor per ship; `MultiShipControl` adds ships by id or id list, removes them by
  id or by count (returning the freed ids; `allow_finish_task` lets a cyclical copy finish its task first), and
  raises an `AllocationError` on any erroneous request; the base for allocating ships by utility),
  `routing/` holds
  the pure fuel/time formulas and the Dijkstra planner (modes CRUISE, BURN, DRIFT; fastest first, fuel not part of
  the cost, unless a `time_value` makes the cost credits: `CostModel`; DRIFT stays last; BURN formulas checked live); the test FakeServer uses the same formulas and logs `flights`. `survey/`
  (`SurveyWaypoint` + `survey` job): a surveyor ship surveys an asteroid, paced by its cooldown, into the cache's
  `surveys` tables (`CacheReader.best_survey` / `waypoint_yield`, `SqlFetchCache.drop_survey`). `mining/`
  (`MineGood`, the mining acquisition: extract at an asteroid with the best cached survey, survey when it can and none
  has the good, jettison other yields, until `units` gained or the hold is full). `extract/` (`ExtractCargo`, kind `extract_cargo`: extract (MINE, best
  survey by value) or siphon (SIPHON, `fleet.siphon`) at one site until free room is under one yield, jettisoning
  only goods no market buys). `extraction/` (`Extraction`: extraction sites, one actor over every site's extractors,
  and surveyor, and the transports they share (no store ships: a site sells directly or by transports; an idle
  transport waits at an uncovered site; `meanwhile.py`: sell at the market next to the site while no transport is at
  hand; `legacy.py`: states saved with stores); it does every transfer; transports sell with
  `SellCargo(route=True)`, a per-trip sale route priced with our own impact; `rank_sites` / `survey_candidates`; the
  `extraction` and `survey_sites` jobs; transports from params or pool loans; far sites: trips carry FUEL,
  a site's `drift` / `SurveyState.one_way` fly there keeping only the fuel to drift out; `access.py`: how each ship
  reaches a site, for the ranking and HQ `extraction-sites?ships=&drift=`; a transport leaves once the site will fill
  it on arrival (`departure.py`, from each extractor's measured `rates.py`); goods worth less than `min_value_share`
  x the site's best are jettisoned; `ExtractionControl` adds, removes (after their cycle) and moves ships of a
  running extraction by role, like MultiShipControl, with `drift` for far sites (`reach.py`: found per ship and site
  from `access.py` when not given); a site left without extractors winds down (`closing.py`: surveyor
  released, site dropped, no site left: DONE; `remove_extraction_site`, HQ `DELETE /operations/{id}/sites/{w}`); `sizing.py`: `transports_needed`; `earnings.py`: credits per
  hour per extractor per site; `sale.py`: a site's `sale` mode, chosen per extractor cycle:
  `transport` (default), `here` (no transports: the extractors sell their own cargo at the markets within
  `SELL_HERE_DISTANCE` (10, `nearby.py`) that buy its goods, `SellCargo(markets=sell_at)`, checked when set:
  `NoSaleMarket`), `auto` (here, or transports once they net 25% more; never extractors travelling), `best` (manual
  only: extractors carry their cargo away; discouraged); job param / `AddMembers` / `MoveMembers` `sale`,
  switched live by `set_extraction_sale` (HQ `PATCH /operations/{id}/sites/{w}`); HQ `extraction-sites`
  `market_here`); per good (`site.goods`, `backup`; `modes.py`: `available_modes`, `check_available` ->
  `ModeUnavailable` code `mode_unavailable` with a fix per available mode, `resolve`: the cycle's `SaleChoice.sellers`
  / `backups`; `selling.py`: the steps after extracting, per mode: `SellCargo(only=, hold=, reserve=)` here / best,
  a GIVE stand-by for transports, `ExtractCargo(dump=, hold=, overflow=)`; `setsite.py`: the `SetSite` change;
  `actors/holdroom.py`: `excess_units`, what a hold keeps of its kept goods, capacity less one yield) the modes are
  transport, here, best, auto, keep (the extractor's hold, else the backup) and jettison; legacy `keep`
  lists map onto `goods`; `sale.hauls` says whether a site needs transports; `transfers.hold_kept` makes extractors
  hold their kept goods; `diversion.reserve_held`: an extractor delivers a diverted good it holds;
  `diversion.py`: a contract plan's claim on units of a good (`ExtractionState.diversions`), carried to
  the contract by the transports (or the extractors of a sell-here site) before they sell the rest, lapsing with its
  window or its holder. FakeServer: `add_gas_giant`.

- `actors/supply_market/` + `actors/market_drop/` – the `supply_market` operation kind (several may run; roles `command`,
  `buyer`): supply a market with a good, what the contract operation does with a different drop-off. The sharing is by
  hooks: `ContractHooks` (`actors/contract/hooks.py`: read the target, what is still needed, a batch's drop-off, the
  diverted units seen, when it is blocked on a price) on `ContractState`, `PlanHooks` (`actors/contract_plan/hooks.py`:
  the haul to call, the budget tag, the market diverted goods are sold at, `cross_system`) on `ContractPlanState`; the
  contract keeps the defaults. `SupplyPlanState` (kind `supply_plan`, a ContractPlanState whose one delivery term is
  its own `market` / `good` / `units`; `source` `auto` / `buy` / `extract` = extraction mode `auto` / `never` / `only`,
  `max_unit_price`, `max_loss_per_unit`, `max_total_loss`; one system) runs `PlanSupply` (PlanContract's steps without
  the contract's: sources, sourcing rule, borrowing, DIVERT, then the haul); `SupplyHaulState` (kind `supply_haul`, run
  by `FulfillSupply`) is the contract haul counting its own sales: batches' drop-off `SellAtMarketState`
  (`market_drop/`, kind `market_drop`: fly there, sell lot by lot, `lots` = unit price per lot) and, for `extract`,
  extraction's diversion sells there too (`Diversion.market`, `DiversionRequest.market`, `diverted_delivered`). The loss
  cap (`loss.py`): buy limit = the market's last sell price + `max_loss_per_unit` - fuel per unit (BuyGood `stop_above`,
  re-read every lot; batches sized under it by `BuyingRoom`); stops, DONE with a `reason`, when nothing can be bought
  under it or `max_total_loss` is passed by the ledger net (unsold stock excluded). Live params are read from the plan
  by the haul each round. Design notes in the packages' `__init__` docstrings; tests `test_supply_market*.py`,
  `test_market_drop.py`, `test_operations_supply_market.py`, `test_mcp_supply_market.py`.

## `actors/market_rank/` and `hq/ranking/`

Ranked market reads (design: `docs/design/expand.md`, "Ranked market reads"): `actors/market_rank/` is the formula
(`score.py`: age over the target interval, `base.py`: base scores, `base_curve.py`: the target by rank, `assign.py`: queueing and waterline, `stations.py`, `frequent.py`: the boost of markets our ships trade at; live settings
in `runtime/rank_settings.py`), its cache reads
(`inputs.py`; `use.py`, `use_inputs.py` and `hq/ranking/learned.py`: the temporary `smart_reads` order) and stored base scores and probe floors (`store.py`, which is `StepContext.ranked`); `hq/ranking/` (`bases.py`: base
scores every `base_hours`, every 10 min while some marketplace had not been priced then; table
`market_base_priced`) the
minute service, the stations (`stationing.py`) and the waterline history (table `market_ranking`). A pass never waits
for a probe: `outbox.py` posts its queue or station (`Supervisor.post`, taken after the step in flight, which may wait
minutes for a BACKGROUND API slot) and shows later passes the probe with it taken; in memory only; HQ
`GET /scouting/ranking`. The probe's side is `actors/scout/ranked.py` (`ScoutProbeState.queue`, `station`); the
exploration's probe need takes the floor in `actors/explore/needs.py`.

## `actors/timed_reads/`

"Market X fresh by time T" (`docs/design/haul.md`): `board.py` (the wants by owner, in memory, and probe -> errand),
`errands.py` (pure: which probe goes, and when it must leave). `hq/timed_reads.py` is the service (reads where a ship
is, capped a minute; `hq/timed_places.py`, `hq/timed_wake.py`), `hq/routes/wanted.py` the routes;
`actors/scout/errand.py` is the probe's side. `StepContext.errands` is the board.

## `actors/scrap/`

- `actors/scrap/` – `ScrapShip` (`scrap_ship`): sell the hold (where possible), travel to a shipyard (none in the
  system: the nearest through built gates, at most 3 jumps, `search.py`), `POST
  /my/ships/{ship}/scrap`, record the income (ledger kind SCRAP), drop the ship from the cache and the dispatcher's
  scan and holds; HQ `POST /fleet/ships/{ship}/scrap` (`hq/routes/scrap.py`). A lost response is recognised by the
  ship being gone (404). Tests `test_scrap_ship.py`, `test_expand_scrap.py`.

## `actors/operations/`

- `actors/operations/` – the operation read model (design: `docs/design/operations.md`, step 1): `Operation` records in `DispatcherState.operations` (id = top-level actor id; kind, title, members by role, params, origin, one status enum, lifecycle history; kept by the dispatcher's PLAN step, which also backfills from the stored actors; immutable, pruned), `kinds.py` (operation kinds, roles, limits), `describe.py` (status, params per state kind; members come from `BaseState.members()`), `sync.py` (`note`, `adopt`, `refresh`), `views.py`; HQ `GET /operations`, `/operations/{id}`, `/operations/kinds`. Step 6 adds the start door: `OPERATION_KINDS` (`kinds.py`: roles, params models in `params.py` with `x-live`, `needs.py`,
  limits), `POST /operations` (`StartOperation`, `actors/dispatcher/start*.py`: ships by role, `{buy}` entries through the
  handover machinery, an operation with only buy entries is a record plus `DispatcherState.starts` until its first ship
  builds the actor), `PATCH` of live params (`live.py`); trade and scout are pools, `station` with `stay` parks a ship.

## `actors/outcomes/` and `runtime/outcomes/`

- `runtime/outcomes/` – the opportunity log: `OutcomeRow` (`cache_tables/outcomes.py`, table `outcomes`, keyed, idempotent), `note_outcome` / `close_outcome` (duck-typed cache writes; actual = `ledger_net` by `operation_id`, ship and window), `read_outcomes` / `summarize` (`CacheReader.outcomes(now, kind, since, operation_id)`); HQ `GET /opportunities/outcomes`, MCP `outcomes`. Ledger rows carry `operation_id` (`runtime/writeback.py` `operation_of`: the root of the actor whose step runs); `runtime/db.py` `add_missing_columns` adds nullable columns to existing databases.
- `actors/outcomes/` – `OutcomeLogger` (started by the Dispatcher; follows supervisor events, no step changes): opens / refines / closes `op:<id>` rows from `estimate.py` (contract margin, supply loss cap, gate budget, extraction credits per hour); `purchases.py` logs bought ships. Trade rounds log themselves in `actors/trade/history.py` `_log_round`.

## `scripts/trade_report/`

- `scripts/trade_report/` – `python -m scripts.trade_report --run-dir DIR [--hours N]`: offline trade analysis of an HQ's files (read-only: the cache database is copied, the trade log exported from the copy by `python -m hq.trade_export` in a subprocess, plus haul.json and the ledger) into `summary.md`, CSVs and PNGs (matplotlib, extra `report`). The skill `.claude/skills/trade-analysis/` writes the analysis from them.

## `runtime/trades/`

- `runtime/trades/` – the trade log (HQ `GET /trades`, MCP `trades`), derived on each read from the ledger, stored nowhere else: a `Trade` per buy lot of a trade actor or route stop (`ledger.source`, the innermost actor kind, written by `runtime/writeback.py` `source_of`; rows without it: trade pools' and jobs' purchases only), sales matched to the newest open lot (`lots.py`), `abandoned` when the cached hold no longer has the goods (`held.py`), `planned`/`buying`/`selling` from running actors (`live.py`), refuels and jumps split among open trades apart from `net` (`costs.py`). **"Trading performance" means completed trades only** (`totals`).

## `actors/automation/`

- `actors/automation/` – automation (design: `docs/design/operations.md`, "Step 7 as built"): `Rule` (`match`, `do` = one of `join` / `start` / `hold`, `limits`) in `DispatcherPolicy.rules`, and `Target` (ships / per-role counts, optional `buy` with a required `credit_reserve`) in `DispatcherState.targets`. The dispatcher's PLAN (`actors/dispatcher/choose.py`, `fill.py`, `join.py`) fills a target's shortfall from idle ships, then by one purchase, before it tries the rules; a rule's start passes `check_limits` like `POST /operations`; START (`execute.py`) joins or orders. HQ: `/automation`, `/automation/rules*` (CRUD, order, preview), `PATCH /operations/{id}` `target`. There is no whole-policy route: rules are edited one by one.

## `hq/`

- `actors/along/` – trading along a trip (opt-in: `TravelState.trade`, or an operation's `route_trade`, read from the
  root actor by `actors/travel/trading.py`; extraction: its transports only). At each market TravelTo visits anyway it
  `Call`s `RouteStop` (`route_stop`): `legs.py` (stops and room per leg, less FUEL and cargo aboard), `plan.py` (greedy
  deals, ranked two ways, priced with `trade_units`), `stops.py` (a stop must add `min_stop_profit`), `decide.py`
  (quotes of the last 30 min moved by ledger and pending flows), `steps.py`. Each purchase asks a TRADE claim
  (unfunded: fly on). Bought lots live on the trip (`lots`); what the destination does not take goes to SellCargo.
  `min_stop_profit` is `runtime/trade_settings.py` (HQ `GET` / `PUT /settings/trading`, MCP `trading_settings`); the
  startup script starts it at 1 and moves it towards 70% request use (`scripts/startup/stop_threshold.py`).
- `scripts/common/` – what the scripts share: the `min_stop_profit` tuning (`stop_threshold.py`), the HQ HTTP client (`api/`), starting HQ in-process (`serve.py`), the
  decision loop (`controller.py`, `actions.py`, `waker.py`), the durable record (`progress.py`). Scripts never import
  one another.
- `scripts/expand/` – the follow-up of the startup script (`docs/design/expand.md`): waits for the home gate, starts
  one `explore` operation, claims new systems after the first freighter only in the explore mode, which buys no freighter (`claims.py`, `growth/verdict.py`), and reports what the systems hold.
  `tiers/` sets each market's refresh age on the exploration, by shuttle use, haul legs and freighter pair values
  (`tier_settings.py`; `tiers.json` beside the report, which also re-sets the claim rule live);
  `markets/` runs one trade pool a system (jumping in traders; buying them only until the first freighter, `markets/shuttle.py`), `growth/` (`docs/design/growth.md`) gives exploring an hourly `explore` budget (and a second allowance as a drop), buys the bulk freighters at a paced rate, explores instead (topped up from leftover earnings, as while no freighter seller is known) or stops investing, keeps their yards' prices fresh and, after the first freighter, sells shuttles while the request limit is reached (shuttles are bought only before it); `scripts/common/earning/` holds the pool
  sizing, transport sizing, trading budget and reset read both scripts use.
- `hq/` – the headquarters HTTP API (FastAPI): `app.py` (`create_app(services=None, settings=None)`: lifespan and routers), `routes/` (the endpoints, one module per area: health, actors (low-level: `GET /actors`, `/actors/{id}`, `/leases`, `POST /actors` starts a raw actor from a state as JSON; lifecycle is `/operations/{id}`), events, cache (with `/earnings`, `/ledger` (`group=` actor_kind/kind/good/ship/actor_id/hour, repeatable, with `since`, `until`: grouped sums in SQL, `runtime/cache/ledger_groups.py`) and `/price-history`), shipyards (`/shipyards/{waypoint}`, `/ship-types/{type}/prices`), prospects (`/systems/{system}/prospects`, `/systems/{system}/jump-gate`), opportunities (`/prospects`: every kind ranked, `/prospects/trade`, `/prospects/extraction`, `/prospects/ships`; `system`, `kind`, `limit`, `max_age`; `/systems/{s}/trade-rate?speed=&cargo=&fuel_capacity=`: one ship spec's best route per hour, for the startup script), budget (`/budget`, `/budget/budgets`, `/budget/room`, `/budget/unit-price?system=&kinds=`: the average price those actor kinds paid), scouting (`/systems/{s}/scouting`), extraction (`/systems/{s}/waypoints?type=`, `/surveys`, `/systems/{s}/extraction-sites`, `/systems/{s}/survey-candidates`, `/earnings/rates`: net credits per hour per ship), orders (`POST /ships/buy`, `GET /ships/orders`), game (cached data whole: `/fleet/details` full ships, `/ship-types/specs`, `/contracts`, `/systems/{s}/prices`, `/goods/{good}/price-now?market=&step=`), estimates (`/systems/{s}/flight-times?ship=&site=`, `/systems/{s}/scout-plan?refresh=`, `/fleet/ships/{ship}/survey-tour`), dispatcher (`GET /dispatcher`: last scan and its time, refused targets, policy, clock), explore (`GET /explore`), requests (`/requests`, `/requests/endpoints`, `/requests/summary`: API usage
across restarts; `/health`'s `scheduler.recorded`), stalled (`GET /actors/stalled?minutes=`: running actors whose steps
make no progress (never one that waits by design: a state's `parked()` note puts it under `parked` instead) (`runtime/state/progress.py`: `progress_at`, `idle_steps`, `progress_ignores`, `progress_note()`;
`runtime/stalled.py`) and ships no actor holds, with where they are; counts in `/health`'s `stalled`), fleet (`/fleet/ships[/{ship}]`: one state per ship, `idle | working | incoming | held`, derived on read by `ship_state()` in `actors/dispatcher/ship_states.py` from the scan, the handover / loan records and the leases, with the operation and role holding it and its backoff; `POST /fleet/ships/hold|release` refuse working and incoming ships with a `code` and `fix` requests), overview (`GET /overview`: credits, net per hour, ships by state, running operations, `attention` items each with a ready-made `fix` request: `hq/overview.py`, `hq/attention.py`), construction (`/systems/{s}/waypoints/{w}/construction`, from the
  cache)), `deps.py` (dependencies; `CommandResult.error_kind` maps to 404/409/422/503/501), `sse.py` (the `/events` stream), `services.py` (`HQServices`: dispatcher, `CacheReader`, scheduler, clock; `live_services(settings)` wires the real process), `launch.py` (`launched_hq(settings, wiring)`: HQ served inside another program's event loop, the startup script's), `settings.py` (env vars), `schemas.py` (response models), `__main__.py` (uvicorn; `HQServer` ends event streams on the shutdown signal). `GET /events` streams the event bus as Server-Sent Events (snapshot first, `Last-Event-ID` replay from a 1000-event history, heartbeat comments). Operation routes (design step 5; `hq/routes/operation_{lifecycle,ships,sites}.py`): `POST /operations/{id}/pause|resume`, `DELETE /operations/{id}?release=` (stop, ships held), `PATCH` (title, labels), `/operations/{id}/ships` (GET, POST add, `/remove`, `/move`, `DELETE .../{ship}`) and `/sites` (GET, `PATCH|DELETE .../{waypoint}`) over the commands in `runtime/control/operations.py` (`actors/dispatcher/operation_ops.py`, `moves.py`) and the members protocol, never by kind; every `fix` request names them. The routes of the old pool, extraction, policy and job model are gone (design, "Step 9 as built"). HQ calls the `Dispatcher`; nothing in `runtime/` or `actors/` imports `hq`. Tests (`tests/test_hq_*.py`, helpers in `tests/support/hq.py`) pass their own services factory (FakeServer, in-memory store) and call the app over `httpx.ASGITransport` (which buffers whole responses, so the `/events` tests drive the ASGI app directly with `EventStream`).


## `scripts/supervise/`

- `scripts/supervise/` – `python -m scripts.supervise`: the whole run (`docs/design/supervise.md`): registers, keeps `python -m hq` up, runs `scripts.startup --hq` to the gate, the handover, then `scripts.expand --hq` until the reset; restarts with backoff, resumes from `supervise.json`. Shares only `scripts/common/`; runs the others as subprocesses. Tests `test_supervise.py`.

## `scripts/startup/`

- `scripts/startup/` – the startup script (docstring in its `__init__`; `docs/architecture.md` "Startup script"):
  registers an agent (token to a 0600 file, never printed) and runs it as a pure client of HQ's HTTP API (`scripts/common/serve.py` starts HQ
  in the same process through `hq/launch.py`; `register.py`'s use of `client/` is the only other import allowed, `tests/test_startup_imports.py`)
  through fixed phases BOOT -> PROBES -> PLAN -> TRADE -> FLEET -> EXTRACTION -> GATE -> DONE, the moment the home gate is complete, `finish.py` (PLAN: `plan/` + `phases/plan.py` read the gate's construction site and the supply chain, find each material's maker
  market and its inputs (`extract` for raw goods no market makes, else `buy`) into `Progress.plan`, waiting `plan_wait`
  for makers; no schedule yet; the trade pool's and the transports' sizes are measured, `sizing.py`, `haul.py`;
  TRADE: `trade_ships`
  cargo ships bought one at a time into one trade pool; from there the command ship picks contracts or trading in
  the pool by measured net per hour, `choice.py`; from FLEET on, until `surveys_done`, it first makes one survey tour
  of the `command_surveys` most promising sites (`survey_sites` with `limit`, rule ahead of its contract rule, out of
  the pool only when empty, `observe_survey.py`, milestone `command_surveyed`); extraction takes its transport from
  the pool and BuildGate
  borrows its buyers from it); a controller (a front end of HQ, not an actor; woken by HQ's `GET /events`, `scripts/common/waker.py`, `scripts/common/api/events.py`) observes (`look.py`: each tick a snapshot of plain data asked of HQ's API, `snapshot.py`, reads in `scripts/common/api/`; dispatcher state from `GET /observation`; the ledger, price history, running actors, extraction sites, flight times, survey tour, trade rates and the trading budget come from HQ too; it keeps the `fuel` budget, `common/fuel_budget.py`, per ship owned; `scripts.expand` takes it over), sets the automation rules
  (`rules.py`: AddRule / DeleteRule / OrderRules, a rule equal to a stored one keeps it) and sends operation commands
  (`StartOperation` with buy entries, `AddMembers` incl. `buy`, `RemoveMembers`, `StopOperation`; `StartActor` only for
  reads, fleet purchases and the ship-less gate); every threshold is a
  `StartupConfig` field (`config.py`, justified by live numbers, `--config` JSON overrides); decisions, milestones
  and credits go to a JSON report (also its resume record) and a markdown summary. Tests: `tests/test_startup_*.py`
  (FakeServer world in `tests/support/startup.py`, `POST /register` in the fake; kill-and-resume).
  Frozen-market detector (observe only): `observe_freeze.py` (stale untraded markets in `price_history`, `Observation.freeze`), `freeze_note.py` (the `frozen` Decision on entering/leaving, `Progress.frozen`/`freeze_since`), thresholds `freeze_reads`/`freeze_min_minutes`/`freeze_share` in `freeze_config.py` (guesses); FakeServer `freeze()`/`unfreeze()` stop the price drift.

## Test harness

Tests share a harness in `tests/harness/` (`FakeServer`, a package of one mixin per area under `fake_server/`; waypoints
of several systems (a waypoint's system comes from its symbol), jump gates with construction (`add_gate`), jumps
(`jumps.py`: one ANTIMATTER and a cooldown each; `jumps` logs them); crash injection, `assert_crash_safe`), imported as `harness.*`. Helpers shared by test files live in `tests/support/<topic>.py` (imported as `support.<topic>`); test files never import each other. Every actor gets a crash-replay test, and `tests/test_step_lint.py` checks its steps.

## Request flow (spans several files)


Domain wrappers (`client/agent.py`, etc.) call `InternalClient` (`client/httpx_wrapping/internal_client.py`) with a pydantic `response_type`. `InternalClient`:
- Validates every response against the `Data` envelope (`models/data.py`: `{data, meta}`), then validates `data` into `response_type`. `raise_for_status()` is called first, so errors surface as `httpx.HTTPStatusError`.
- `get_paginated_list` uses `Meta.total` from page 1, then fetches pages 2..N via a `page` query param. It builds a dynamic `RootModel` list type per call and supports `max_count`.
- `post_data` wraps the body in `Data(data=...)`, while `post` sends the model as is. Bodies are serialized with `exclude_none=True`.
- `InternalClient.to(base_url, ...)` sends through `Connection` (`httpx_wrapping/connection.py`), which replaces the connection pool on a `PoolTimeout` (httpcore never frees a proxy tunnel whose TLS handshake failed) and sends the request again.

Rate limiting: `client/scheduler/` defines `ApiScheduler`, a process-wide priority queue with a per-second token bucket plus the server's 30-request burst pool. `InternalClient` routes requests through it when constructed with one (`Client.get_client(..., scheduler=...)`). The API limit is per IP, so share one scheduler per process. Every response's `X-RateLimit-*` headers (and a 429's `error.data`) sync the per-second estimate; the burst pool is not reported, so a new scheduler starts with an empty pool (`initial_pool`) and one request in flight until the first response (measured semantics: `docs/architecture.md`). Request priority comes from the `request_priority` ContextVar, set per actor by the runner (with `request_source`, the top-level actor's kind; `Actor.priority_for` raises large-hold trades to `AHEAD`, the explore controller's priority). With `background_share` (HQ: `HQ_BACKGROUND_SHARE`, 0.5) BACKGROUND requests get that share of the slots while INCOME ones also wait, MOVEMENT goes ahead of INCOME, and a request waiting over 60 s gets every 4th slot (`request_queue.py`). `scheduler.add_observer(fn)` reports each sent attempt as a `RequestRecord` (endpoint template, status, latency, queue wait); `live_services` wires `runtime/api_usage/` in, and client/ never imports it.
