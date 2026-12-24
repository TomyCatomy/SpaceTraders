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

## What it decides

One `explore` operation. Its first probe is an earlier run's, else an idle one at home, else one taken from home
scouting while another stays, else bought. Then, each tick, its `max_systems` (live) is set from measured values:

- **expansion budget** = what HQ says a ship purchase could hold now (`/budget/room`; below);
- **cost of a system** = the cheapest cached probe price + jumps per system (from the ledger and the claimed systems,
  at least 1) x the average ANTIMATTER price paid (5,000 before the first jump);
- **affordable** = (budget - what is committed to claims under way - saved for a trader) / cost;
- no further system that would not pay back (a probe, the jumps and a trader) before the server reset, at the best
  known route's rate. There is no pause on earning and no working-cash reserve: the other budgets hold that money;
- `max_systems` = what is under way + affordable.

There is no fixed cap on systems or depth, unless `--config '{"max_systems": N}'` sets one on systems: the limit is
then never above N (a higher one in HQ is lowered; claimed systems are kept). Probe purchases and jumps ask the budget. It is done when there is room for more claims and nothing has
been left to claim for 15 min. An exploration stopped by hand is not started again.

## Trading in every system (`markets/`)

Once the gate is complete, each tick, for the home system and every claimed one:

- the best route for one trader from cached prices (`trade-rate`; the exploration's probes keep them fresh), and what
  each further ship would add (`markets/depth.py`): routes sharing no purchase or sale (market, good), each only for
  the rounds its own price impact leaves paying within `recovery_seconds`, dealt to ships like measured rounds and
  multiplied by what the pool's recent rounds made of their plans (a slowly moving factor);
- a trade pool there (labels `expand:trade:SYSTEM`; a pool the startup run left is adopted). Its size
  (`markets/resize.py`) grows at once to the ships that each pay well by the prices (plus one per `size_interval` while
  the completed rounds all pay well), and shrinks one ship at a time only after `shrink_seconds` of having more than
  both the prices and the rounds keep. A system with no paying route for an hour empties its pool (never home's);
- spare haulers in the system join a pool that is short, all at once; surplus ones leave after their round;
- idle haulers (not held, not leased, hold empty; `markets/idle.py`) jump to every system short of ships, several in
  one tick, the best paying places first (`station`), counting those already on their way. One goes only if, over
  `move_stay_hours` less the jumps' time, it earns `move_margin` times their price more than it would where it is
  (where its own pool wants it), and was not jumped within `min_dwell`;
- without an idle one, a ship is bought (`buy_ships` with delivery picks the yard where price plus the way there is
  lowest) only for a system with none, or one its completed rounds ask more for, and only if the rate over the hours
  left before the reset exceeds the cost and the expansion budget covers it. Price estimates alone buy nothing.

The running extraction's transports (mining and siphon sites; `markets/transports.py`, rule in
`common/earning/transports.py`): a spare hauler of its system joins while the dumped units it would carry are worth more
than it would make trading, one leaves (released to the pool) while the pool is short and pays more; before that is
measured, an idle one is lent if the extraction's own sizing asks. None is bought, held ships are never touched.

Taking over from the startup run: its ship fund budget is replaced by the expansion budget
(below), the trading budget is kept at a load
of every pool's ships, its feeds of the gate's makers are wound down (their haulers then trade), its rules and
extraction run on.

## Request use

Once the gate is complete, every 10 min HQ's `min_stop_profit` is moved to keep request use near 70% of the limit
(`scripts/common/stop_threshold.py`, shared with the startup script), from the value HQ holds.

## The command ship (`command.py`)

Once the gate is complete: contracts or trading, by the startup run's rule (`scripts/common/command/`): contracts until
the contract runs that finished in the last 5 h net a loss, held 30 min after a change (`contract_window`,
`contract_dwell`). The first look adopts what runs (in a trade pool: trading; a contract plan or rule: contracts).
Contracts keep one contract rule on (`expand-contract` if none) and take the ship out of the pool once empty; trading
deletes the rule and joins the system's pool once the contract ended. The pool's sizing does not count the ship.
A held ship or a disabled rule is left alone; `--config` `command_choice: false` turns it off.

## The expansion budget (`budget.py`)

The "expansion" budget, filled after the fuel and trading budgets, pays ship purchases and jumps (routes SHIP and
JUMP; what it does not cover is asked of the default budget's unheld money). Its target: the claims under way, a probe
and its jumps for each further system in reach that would pay back (at least one until explored, never past
`max_systems`), a first probe a start would buy, and the trader or jumps `markets/` saves for. A jump short of money
waits at its gate and asks again (`actors/jump/funding.py`). Every tick after the gate sets or removes the budget and
removes the `ships` fund it replaces (the startup run's included); a finished run removes it.

## Not built

- Trade across jumps (`cross_system` is not switched on), contracts and extraction in other systems.
- At home: buying siphon drones is not carried over from the startup script.
- Exploring is still paced by money, not by what a system is expected to earn.
