# Expand: exploring after the gate

`python -m scripts.expand` is the startup script's follow-up (the startup run ends the moment the home
gate is complete).
Like it, it is a pure client of HQ's HTTP API; what both need is in `scripts/common/`, and neither imports the other
(`tests/test_startup_imports.py`).

## Running it

- `--db startup-AGENT.db --token-file tokens/AGENT.token [--serve-hq 8000]`: starts HQ on the startup run's database
  (stop the startup script first: one process per database), which resumes its contracts, pools and extraction, so
  earning goes on. After everything is explored it keeps running (`--exit-when-explored` stops it).
- `--hq http://127.0.0.1:8000`: drives an HQ that already runs. It keeps running too (it goes on trading).
- HQ must run this code: an older one cannot move the claim limit or finish a delivery to a new pool.
- The same command again resumes: the record is `--report` (`expand.json`, with `expand.md` next to it) and the
  exploration itself is in HQ's database.
- A fresh run needs no `--config` and no other process: it buys the freighters and hauls with them itself.

## What it decides

One `explore` operation. Its first probe is an earlier run's, else an idle one at home, else one taken from home
scouting while another stays, else bought (once the expansion budget covers it).

**Claims follow the investment mode** (`claims.py`, `pause_claims`): until the first freighter every system is claimed.
From then on systems are claimed only in the explore mode (`growth.md`): profit per freighter ship-hour of the last 4 h
is `drop_share` (15%) or more below the best 4 h window. The same verdict stops the freighter purchases, so the script
either explores or buys freighters, never both (in the explore mode exploring also gets the leftover-earnings top-up,
`growth.md`); before a whole window is measured nothing is claimed. No claims in the
last `claim_min_hours` (12) before the reset or while the investment is halted. A pause holds `max_systems` at what is
claimed.
Otherwise **there is no cap**: it is set to a number nothing reaches (1,000,000; an exploration with another limit is
lifted). `max_depth` is 1,000. A running exploration whose `max_depth`, `max_probes`, `max_probe_price`,
`probe_time_value` or `reread_age` differ from the config is changed the same way. One probe order holds at most `max_probes` (5). No money formula or payback rule limits the claims: probes and jumps
ask the budget, and get what the budgets ahead of the expansion budget leave. What still limits it is explore's own:
built gates only, probe prices (at most 60,000, or `max_probe_price`, and under 3 times the cheapest known) and the
probes it wants per system. An old `--config` with `max_systems` loads and is ignored. It is done when nothing has
been left to claim for 15 min. An exploration stopped by hand is not started again.

**Claim order** (`claim_order`, explore's, default `goods`): unclaimed systems are claimed by tradeable goods per jump,
not markets per jump. A system's goods: each export of one of its markets with an importer within 2 jumps, and each
import with an exporter, each worth the good's typical spread (median importer's sell price less median exporter's
purchase price, from cached prices) times the smaller median trade volume, times 0.6 a jump (`actors/explore/goods.py`).
No competition term. The listings of the unclaimed neighbours' markets are read without a ship, one request each and
only if not cached, by a child of the exploration at BACKGROUND priority, `goods_reads_per_minute` (6). A system with a
market not listed yet counts its markets at the listed systems' average a market; with nothing listed or priced, the
order is by markets. Back to the old order, live: `PATCH /operations/{id}` `{"params": {"claim_order": "markets"}}`
(also stops the listing reads), or the config's `claim_order: "markets"` for the script to set and keep.
Fitted on earlier runs' data; rank correlation with a system's profit was 0.53-0.60 against 0.46-0.58 for markets.

**A failed exploration is taken over** (`actors/explore/inherit.py`): the running or next one (after a restart too)
takes the claimed systems, gates and probes of every FAILED exploration not taken over yet, cancels the legs, trips
and purchases left running for them (and its own purchases under way) and reads the probes where they are. A probe
another actor holds by then is left to it; one stopped by hand (CANCELLED) is not taken over.

## Refresh tiers (`tiers/`, `tier_settings.py`)

Each market has an age its prices may reach, instead of 60 min for all of them:

| Tier | A market is in it when | Target |
|---|---|---|
| fast | a shuttle can trade it (a pair inside its system making 2,000 on 40 units) and the system has a shuttle or is among the best ones waiting for a ship (idle traders + `claim_spare` + 10); or a haul leg uses it; or a freighter pair through it makes 150,000; or it was never priced (always read) | 50 min |
| middle | its best freighter pair makes 60,000 (haul's `min_profit`) | 2 h |
| slow | every other | 4 h (haul reads prices up to 6 h old) |

The freighter pair value is from last known prices of any age (`freight.py`, a simplified copy of haul's: one 490 hold,
export or exchange to import or exchange within 4 jumps, a price step per `tradeVolume`, less the jumps), so a newly
read system promotes its old partner markets at once. A market moves to a faster tier at once, to a slower one only
after 15 min in it. With under 3 h to the reset (the server's status) only the fast tier is read, under 1 h nothing.

The script reads HQ's cache only (60 systems a tick after the first, which reads them all; no tiers until then),
works the tiers out every 5 min in a thread (about 0.2 s for 2,800 markets) and sets them on the exploration
(`market_ages`: the markets not at the default; `market_age_default`; live params, not kept in the operation record).
The probes then read, each round (50 min apart), only the markets that would otherwise miss their target, the most
overdue against it first when those do not fit, and sleep a round while none is due; a market not due is not re-read on
leaving it either. A system gets probes for its markets weighted by how often each is read.

**Settings** (`TierSettings`): the config's `tiers` object, and over it `tiers.json` next to `--report`, read again every
tick (a bad file is ignored, the last good one kept). The same file may set the claim rule's `pause_claims`,
`claim_min_hours`, and `claim_backlog_rate`, `claim_spare` (which
systems wait for a ship, for the tiers) and `idle_seconds` over the config, so they change without a
restart. `{"enabled": false}` clears HQ's tiers: every market at `reread_age` again, as before; `{"pause_claims":
false}`: claim without limit again. A stopped script leaves the last tiers on the exploration; `PATCH /operations/{id}`
`{"params": {"market_ages": {}, "market_age_default": 0}}` clears them.

## Ranked market reads (`actors/market_rank/`, `hq/ranking/`)

On a real run HQ ranks the probes' reads, and the lasting probes read what the ranking gives them instead of rotating
through their shares (`HQ_RANKED_READS=0` turns it off: rotation and the tiers above, as before).

    base   = what one transaction of each good could earn with the best other side within 6 jumps (credits)
             (worked out every 12 h; every 10 min while some marketplace had not been priced then, or is new since)
    weight = (40 / 180) ^ (2 x (1 - rank)), rank that of the base score among the markets something is earned at
    target = 40 min / weight x (1 + jumps to the nearest trading ship / 5) / (the same at the median jumps)
             / frequented, at least 40 min
    score  = minutes since the last priced read / target; queued only once due (1 or more)
    frequented = 1 + 0.25 x min(1, visits / 3)

So at the typical distance the best market is read every 40 min (`best_interval`), the median one every 180 min
(`median_interval`), the worst (and one nothing is earned at) every 810 min, on one exponential curve (top 5%: 47,
top 10%: 54, the 70th percentile: 99). Both intervals are weights (`HQ_RANKING`, or live, below); only they and the
rank set the target, not the capacity. **No market is ranked more often than `best_interval`**: not nearer or much
used ones, not a stationed probe's, not a queued entry (dropped once anyone read the market, also checked by the probe
just before it reads), and a ranked probe's read before leaving is only of a never-read market. Spare capacity is left
unused; short of it every interval stretches by about the waterline. Freighters' timed reads and errand reads are
outside all this. A never-read market is due at once, scores `never_age` / 40 = 250 and so comes first; one read once
that trades nothing but FUEL is never scored (ANTIMATTER and
HYDROCARBON count like any good); near the reset the tiers' stop applies. There is no starvation rule.

Once a minute the highest scoring reads not queued go on the probes' queues (`ScoutProbeState.queue`), up to `360`
entries over all queues. Each entry is a "get there and read" for one probe and counts as one read against that budget,
the one being flown to included; its requests run at BACKGROUND like every ranked read.

- **Which probe:** the one of the market's system that would be there soonest after its own queue (a stationed probe
  takes its market only). A probe can hold several, or none.
- **Order:** the market it is at or flying to stays first; then each time the most `score / (1 + flight / 10 min)`
  from the one before (re-ordered when the queue gets an entry). Age grows, so no entry stays last for ever.
- **Dropped:** an entry whose market was read by anyone since it was queued, or that the probe may no longer read (a
  station took it, a re-cut of an allow-list), or that a freighter wants. A paused probe's entries do not count.
- An empty queue: the probe sleeps where it is. A failed read is not queued for that probe again for 30 min (or until
  it reads another).

The **waterline** is the highest score among the due reads a probe could serve that are left unqueued
(`GET /scouting/ranking`, the `ranking` log with the longest queue): 0 while every due read is queued, 1.5 when reads
are left that are half a target late. `eligible` and `unserved` count due reads only.

A queued entry holds budget while it waits its turn, so the more reads pile onto few probes, the fewer probes fly at
once (`queue_factor` raises the budget).

A replay of live data (4,900 earning markets, 832 probes, 45 reads a minute at most) read the top 1% every 41 min,
the median every 190 min and the bottom 5% every 810 min (medians), with 36 reads a minute. With no probe stationed
the top 5% were read every 44 min instead of 41.

**Frequented markets** are read up to 1.25x as often, never under `best_interval` (`actors/market_rank/frequent.py`).
`visits` are those of ships with a trading hold in the last 6 h, from the ledger's purchases and sales (fuel never
counts); one ship's transactions at a market less than 10 min apart are one visit. No score is ever lowered. Base
scores and stations do not change. `best_interval`, `median_interval`, `frequent_boost` (0: off), `frequent_hours`,
`frequent_visits`, `frequent_gap` and `stations_pending` can also be set while HQ runs:
`PUT /scouting/ranking/settings` (kept across restarts, over `HQ_RANKING`; `{}` clears them). The settings of the
weights before the intervals (`weight_floor`, `weight_mid`, `weight_mid_rank`, `never_weight`, `min_age`) are ignored.

**Smart read order (`smart_reads`, off by default; a temporary toggle, to be removed once proven).**
`PUT /scouting/ranking/settings {"smart_reads": true}` turns it on, `{}` off (the route replaces what was set live).
The score of a read market is then the hours unread x `sqrt(p x r)`: `p` the chance we trade there in 24 h (logistic,
`actors/market_rank/use.py`, fitted on one run), `r` its price changes an hour; both worked out hourly. There is no
target, due time or budget: the queue stays full and the probes read with all the requests left over, in that order
(never-read markets first, none again within 5 min). The distance discount and the frequented boost do not apply.

Backtest (one run's data, the same hauls against simulated read times; 70% of the probe reads): modelled profit
shortfall from older buy prices was 4.8% of expected profit on the last day against 4.1% for today's shares at 100%
in the same simulation (7.0% for today's shares at 70%), and 7.1% against 11.3% on the day before (314 hauls, and the
model was fitted on it). So about the same margins with 30% fewer reads, not shown to be exactly equal.

**Base scores** are worked out every 12 h and stored. The top 5% of read markets by base score (`station_fraction`)
each get a probe of their own; one already stationed counts 1.25x, so a newcomer must beat it by that. A stationed
probe reads only its market, when the ranking queues it (once due, so it is idle most of the time). The exploration needs, per system, one probe a station and one
more for the rest (`needs.py`), and moves spare probes there or buys them under its own rules (price limit, orders,
`max_spend`); at most `stations_pending` (100) stations wait for a probe at a time, which spaces the purchases
(`stations_pending` can also be set while HQ runs, as below). A probe is stationed only
while another is left to read the system's other markets.

Freighters' wanted reads (`actors/timed_reads/`) are outside the ranking and its count, at AHEAD (the read) and
MOVEMENT (the probe's trip) priority; ranked reads are BACKGROUND.

## Trading in every system (`markets/`)

Once the gate is complete, each tick, for the home system and every claimed one:

- the best route for one trader from cached prices (`trade-rate`; the exploration's probes keep them fresh), and what
  each further ship would add (`markets/depth.py`): routes sharing no purchase or sale (market, good), each only for
  the rounds its own price impact leaves paying within `recovery_seconds`, dealt to ships like measured rounds and
  multiplied by what the pool's recent rounds made of their plans (a slowly moving factor);
  HQ takes 20-50 s of CPU to list one system's routes, so a tick reads `route_reads` (3) systems, keeps what they
  pay for `route_age`, and estimates a system not read yet from its quote (`markets/values.py`);
- a trade pool there (labels `expand:trade:SYSTEM`; a pool the startup run left is adopted). Its size
  (`markets/resize.py`) grows at once to the ships that each pay well by the prices (plus one per `size_interval` while
  the completed rounds all pay well), and shrinks one ship at a time only after `shrink_seconds` of having more than
  both the prices and the rounds keep. A system with no paying route for an hour empties its pool (never home's);
- spare haulers in the system join a pool that is short, all at once; surplus ones leave after their round;
- a member with an empty hold and no sale for `idle_seconds` (30 min) is released (`markets/stale.py`, `release_idle`)
  so it can be moved, and its system gets no ship in its place for `idle_block_seconds` (1 h), except that it is
  never left with no trader at all (idle ships with nowhere to jump would only stand);
- idle haulers (not held, not leased, hold empty; `markets/idle.py`) jump to every system short of ships, several in
  one tick, the best paying places first (`station`), counting those already on their way. One goes only if, over
  `move_stay_hours` less the jumps' time, it earns `move_margin` times their price more than it would where it is
  (where its own pool wants it), and was not jumped within `min_dwell`. Only a cargo ship being bought or handed over
  makes the others wait (`markets/busy.py`): probe orders do not;
- until the first freighter (`buy_traders`, `markets/shuttle.py`: rule 2 of `growth.md`), without an idle one a `trader_type` ship is bought (`buy_ships` with
  delivery picks the yard where price plus the way there is lowest) only for a system with none, or one its completed
  rounds ask more for, only if it repays in time (the rule under "The budgets") and the piggy bank and the expansion
  budget cover it. Price estimates alone buy nothing.

The pools get none of the ships hauling takes (below): it and they never compete for one.

**Extraction ends after the gate** (`scrap_extractors`, default true; `scrap.py`): the home extraction is stopped, its
transports are left to trading (each first sells what it holds, `sell_cargo`), and the mining and siphon drones and
surveyor ships (never the command ship, shuttles or probes; held ships are left) are scrapped through HQ's
`POST /fleet/ships/{ship}/scrap` (`actors/scrap/`: sell the hold, fly to the nearest shipyard, jumping if its system
has none, scrap). The script buys no extraction ships. The transport rule below applies only with `scrap_extractors` false.

The running extraction's transports (mining and siphon sites; `markets/transports.py`, rule in
`common/earning/transports.py`): a spare hauler of its system joins while the dumped units it would carry are worth more
than it would make trading, one leaves (released to the pool) while the pool is short and pays more; before that is
measured, an idle one is lent if the extraction's own sizing asks. None is bought, held ships are never touched.

Taking over from the startup run: its ship fund budget becomes the piggy bank
(below), the trading budget is kept at a load
of every pool's ships, its feeds of the gate's makers are wound down (their haulers then trade), its rules run
on (its extraction too, with `scrap_extractors` false).

## Freighters (`growth/`) and hauling (`haul.py`)

Small traders are bought only until the first freighter, and after it sold while the request limit is reached (the
request limit, 120/min, is what binds: shuttles spent most of it, and live a 490-hold freighter made 140,000-450,000
an hour against a shuttle's 43,000). Freighters are always bought and hauled with. The order in which exploring,
shuttles and freighters get money, and the selling: `growth.md`. Freighter money is saved in the piggy bank, which
fills after exploring's allowance and before the expansion budget.

- **Hauling** (`haul.md`) runs as a task of the same process, on the same HQ, its record in `haul.json` next to
  `--report`, with no cap on the ships it takes; `haul_config` overrides `HaulConfig` fields.
- Never two haulers (`common/haul/service.py`): a lock next to `haul.json`, and a `haul.json` someone else writes,
  make the run's own one stand by; it takes over once the other stops.

## Probes per system

A read system gets the fewest probes that re-read its markets worth it within a round (5/6 of `reread_age`, so 50 min): markets that
trade nothing but FUEL (ANTIMATTER
and HYDROCARBON count as ordinary goods) are read once and then left out, so a system trading nothing
else gets none; one where nothing can be traded inside it gets one. The explore actor moves spare probes to systems
short of them or on to unclaimed ones (when the jumps cost no more than a new probe), parks the rest, and buys what no
spare probe can serve: one order per system at a time, orders in different systems beside each other, each at most
`max_probes` (all within `max_spend`, `max_probe_price` and the explore budget).

**Spare** (`actors/explore/need_history.py`). A system's need flips within minutes with the refresh tiers and the
stations the ranking asks for, so a probe is taken from it only beyond the most it needed in the last `spare_after`
seconds (live explore param; default 7200, 0: the need now). Shortfalls and purchases go by the need now, so a short
system gets a new probe rather than one its neighbour is likely to want back. A bought probe no longer extra is not
bought again: once its system has done without it for `spare_after`, it serves the next shortfall. The history is on
the explore state (at most a few entries a system) and survives restarts; after its start (also the first run of this
rule), or a gap of `spare_after` without a decision, nothing is spare until it reaches back that far. A new probe
leaving the yard system for another goes by the need there now, one bought for that system by the history.

At home (`scripts/expand/probes.py`) the watches of the finished gate's makers end and the probes
home scouting does not need join the exploration.

- `reread_age` (60 min, live; `ExpandConfig.reread_age`) is the age a market's prices may reach, matching what trading
  accepts. A lasting leg starts a round every 5/6 of it and waits in between; legs with another interval (stored before
  a change) are restarted.
- When a probe's share still takes longer than `reread_age` (probes not bought yet, slow request queues: the last
  round's pace is measured), its lasting leg reads the likeliest trades every round and leaves out the rest: markets
  whose goods pair with no other market of the system first, then those that showed no margin, then unpriced pairs,
  then by margin times trade volume. A left-out market is still read once it is 4 x `reread_age` old, one a round. It
  never reads more often than full rounds would (`actors/scout/lean.py`).
- A system is sized from its waypoints, also while its first read runs. The probes it needs map it first; a probe
  beyond that goes on at once (to a short or unclaimed system), and only probes a system can spare count as free, so
  new ones are bought for the next systems meanwhile.
- Exploration legs scouting one system split its markets: their probes are seen as the sub-actors they are.

## Request use

Once the gate is complete, every 10 min HQ's `min_stop_profit` is moved to keep request use near 70% of the limit
(`scripts/common/stop_threshold.py`, shared with the startup script), from the value HQ holds.

## The command ship (`command.py`)

Off by default (`command_choice`): the script then adds no contract rule and moves the command ship nowhere. With
`--config` `command_choice: true`, once the gate is complete: contracts or trading, by the startup run's rule (`scripts/common/command/`): contracts until
the contract runs that finished in the last 5 h net a loss, held 30 min after a change (`contract_window`,
`contract_dwell`). The first look adopts what runs (in a trade pool: trading; a contract plan or rule: contracts).
Contracts keep one contract rule on (`expand-contract` if none) and take the ship out of the pool once empty; trading
deletes the rule and joins the system's pool once the contract ended. The pool's sizing does not count the ship.
A held ship or a disabled rule is left alone.

## The budgets (`budget.py`)

Funding order: fuel (10), trading (3), the piggy bank (2), budgets set by hand (1 unless given), expansion (0).
Jumps need no budget of their own: a jump draws from any budget with routes (`budget.md`).

- **Piggy bank** ("ships", the startup run's ship fund taken over): the price, plus 5%, of the next freighter, and
  of the trade ship (or the haulers' jumps) `markets/` wants now. Only those purchases (claims `ship:TYPE:..`) and jumps
  of ships with a hold (`jump:hauler:..`, not while only a freighter is saved for) draw from it; it is removed while
  nothing is wanted.
- **Expansion**: target all the credits, so it takes whatever is left. It pays ships and jumps (probes included), and
  what trading and contracts need beyond their own budget, ahead of exploring.

A trade ship is bought (and saved for) only if the price plus delivery jumps is earned back within
`ln(x + 2)^2` hours, x the systems with a trade ship (a pool with ships, or an idle hauler; 0.48 h at x = 0, 1.2 h
at 1, 2.6 h at 3), and before the reset, and only if jumping an unneeded idle hauler there is not cheaper. Probes are
not concerned.

Every tick after the gate sets both; a finished run removes them.

## Not built

- Trade across jumps (`cross_system` is not switched on), contracts and extraction in other systems.
- At home: buying siphon drones is not carried over from the startup script.
- Exploring is not ranked by what a system is expected to earn.
- Systems with many markets are claimed first: a free probe takes the most markets per jump (only the
  neighbours of mapped systems can be compared).
- Probes come from the cheapest source for where they are wanted: price there, jumps, and `probe_time_value` (30) credits a second of
  the way (the buying probe's flight to its yard included), at any price; each probe a yard is already asked for raises its price by `price_step` (2.5%). A yard with no
  known probe price is no source: the first probe in a system reads its shipyard before anything else. A yard that
  sells short blocks only itself, for an hour. A system that sells cheaper and sooner than an order under way elsewhere
  buys its own probe instead of waiting.
- Trading along trips (`route_trade`) is off: it spends requests. The script turns it off in stored rules and running
  operations too (`route_trade.py`).
