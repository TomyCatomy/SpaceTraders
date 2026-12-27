---
name: trade-analysis
description: Analyse the fleet's trading performance for a time window (last 24 h by default). Use when the user asks how trading is going, for a trade report or analysis, profit over time, shuttles vs freighters, hauls expected vs actual, losses, or why credits went up or down.
---

# Trade analysis

A script collects the numbers and draws the charts. Your part is the analysis: do not recompute what it prints.

## 1. Run it

From the repository root (`pip install -e ".[report]"` once if matplotlib is missing):

    python -m scripts.trade_report --run-dir <run directory> --out <scratchpad>/trade-report --hours 24

- `<run directory>` holds `agent.cache.db` (or `state.cache.db`) and `haul.json`. Find it from the running HQ
  (its command line or `HQ_DB`, e.g. `ps -ef | grep -E "hq|expand"`); ask the user if it is not clear.
  `--db` and `--haul` name the files directly.
- Window: `--hours N`, or `--since` / `--until` in UTC. `--bucket H` changes the time step.
- Read-only: it copies the cache database and reads the copy. Write nothing into the run directory, restart or signal
  nothing, and never read a token file.
- To compare two periods, run it once per period into two directories.

## 2. Look at everything

Read `summary.md` in full, then open **every** PNG with Read. If a chart and the table disagree, or a chart is
unreadable, say so. `trades.csv`, `ledger.csv` and `buckets.csv` are there for follow-up questions: query them
rather than reading them whole.

## 3. Write the analysis

How the user likes it:

- **Conclusion first**: one or two sentences with the headline number.
- Short, plain language. Tables for numbers, few words around them. No jargon that needs explaining.
- **"Trading performance" means completed trades only**; finished freighter haul trips count too. Unsold cargo,
  open lots and credit cash flow are not performance: mention them apart, labelled.
- Keep shuttles, freighter pool trades and freighter haul trips apart, and never add a haul twice.
- **Always mention losses**: how many, how much, the worst few.
- **Never state an unverified cause as fact.** The script shows what happened, not why. Either check a cause (ledger
  rows, price history, haul records, logs) and say how you checked, or call it a guess, or leave it out.
- **Say what was not measured** (the summary's last section, plus anything you skipped).
- Credits change: split it into trade, contracts, jumps, fuel, ship purchases and scrap. A falling balance with a
  good trading result is normal when ships were bought: say which it was.
- Watch the traps: the first and last bucket may be partial or at an edge; "active ships" means ships that completed
  something, not ships assigned; the haul cause split covers only hauls with a recorded plan.

## 4. Send the chart

Send the chart that carries the conclusion (usually `profit.png`; add `credits.png` or `hauls.png` if the answer
rests on them) to the user with **SendUserFile**. If that tool is not available, give the absolute path. Then give
the analysis in the reply.
