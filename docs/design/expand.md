# Expand: exploring after the gate

`python -m scripts.expand` is the startup script's follow-up (the startup run ends the moment the home
gate is complete).
Like it, it is a pure client of HQ's HTTP API; what both need is in `scripts/common/`, and neither imports the other
(`tests/test_startup_imports.py`).

## Running it

- `--db startup-AGENT.db --token-file tokens/AGENT.token [--serve-hq 8000]`: starts HQ on the startup run's database
  (stop the startup script first: one process per database), which resumes its contracts, pools and extraction, so
  earning goes on. After everything is explored it keeps running (`--exit-when-explored` stops it).
- `--hq http://127.0.0.1:8000`: drives an HQ that already runs and exits when everything is explored.
- The same command again resumes: the record is `--report` (`expand.json`, with `expand.md` next to it) and the
  exploration itself is in HQ's database.

## What it decides

One `explore` operation. Its first probe is an earlier run's, else an idle one at home, else one taken from home
scouting while another stays, else bought. Then, each tick, its `max_systems` (live) is set from measured values:

- **reserve** = what earning paid for goods and fuel in the last 30 min, or what the budget's claims hold, if more;
- **cost of a system** = the cheapest cached probe price + jumps per system (from the ledger and the claimed systems,
  at least 1) x the average ANTIMATTER price paid (5,000 before the first jump);
- **affordable** = (credits - reserve - what is committed to claims under way) / cost;
- no further system while the ledger of the last hour shows no positive earning (`require_earning`);
- `max_systems` = what is under way + affordable.

There is no fixed cap on systems or depth. Probe purchases still pass the budget (they rank behind contract goods);
jumps do not, which is why their price is in the cost. It is done when there is room for more claims and nothing has
been left to claim for 15 min. An exploration stopped by hand is not started again.

## Not built

The report says what the systems can be used for. Nothing yet starts trading (`cross_system`), extraction or contracts
there, and exploring is paced by money, not by what a system is expected to earn.
