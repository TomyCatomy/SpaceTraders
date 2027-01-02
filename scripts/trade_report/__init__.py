"""
The trade analysis: raw data, a short summary and charts for a time window, from a running or stopped HQ's files.

    python -m scripts.trade_report --run-dir <dir of the HQ database and haul.json> [--hours 24] [--out DIR]

Read-only: the cache database is copied with SQLite's backup (opened `mode=ro`) and only the copy is read. The trade
log is HQ's own, exported from the copy by `python -m hq.trade_export` in a subprocess (scripts import nothing of the
runtime). `.claude/skills/trade-analysis/` writes the analysis from the output.

Submodules: `sources` (copy and load), `model` (window, rows), `stats` (aggregates), `credits` (the ledger split),
`summary` (markdown), `charts` (PNGs), `report` (writes the output directory).
"""
