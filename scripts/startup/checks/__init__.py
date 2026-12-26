"""Effect checks: is each thing doing what it exists for? REPORT ONLY: findings, never a command.

`check(obs, progress, reader, cfg, state)` reads the facts (observe.py) and judges them (feeds.py, gate.py,
extraction.py; pure). `state` is a plain JSON-ready dict the caller persists: since when each thing has had no effect.
A finding repeats on every call while it holds; `key` identifies it.
"""
from scripts.startup.checks.entry import check
from scripts.startup.checks.finding import CheckThresholds, Finding

__all__ = ["CheckThresholds", "Finding", "check"]
