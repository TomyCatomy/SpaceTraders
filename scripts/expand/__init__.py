"""
The expand script, the startup script's follow-up: once the home system's jump gate is complete, start the `explore`
operation and manage how far it goes, while the agent keeps earning.

    python -m scripts.expand --db startup-AGENT.db --token-file tokens/AGENT.token [--serve-hq 8000]
    python -m scripts.expand --hq http://127.0.0.1:8000          # an HQ that already runs

A pure client of HQ's HTTP API (`scripts/common/`). Each tick (`look.py`) reads the gate, the credits, the expansion
budget, the ledger and the exploration; `money.py` turns them into how many more systems may be claimed, with no
fixed cap unless one is configured; `budget.py` keeps the expansion budget; `decide.py` takes the actions;
`command.py` picks contracts or trading for the command ship; `report.py` writes what was found (`survey.py`) and
what it is good for.
Design: docs/design/expand.md.
"""
from scripts.expand.app import ExpandHooks, ExpandOptions, run_expand
from scripts.expand.config import ExpandConfig
from scripts.expand.controller import ExpandController
from scripts.expand.progress import ExpandPhase, ExpandProgress

__all__ = ["ExpandConfig", "ExpandController", "ExpandHooks", "ExpandOptions", "ExpandPhase", "ExpandProgress",
           "run_expand"]
