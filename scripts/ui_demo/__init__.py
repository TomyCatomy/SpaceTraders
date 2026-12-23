"""
A demo of HQ for developing and screenshotting the web UI, without a token or network:

    python -m scripts.ui_demo [--port 8011]

It runs the real HQ app (`hq.app.create_app`), Supervisor, Dispatcher, cache, scheduler, usage recorder and Budget
against the tests' FakeServer (put on `sys.path` here) over a temporary database, on the real clock. The agent is
HALCYON with a mid-game fleet in X1-KV42 (and two ships in X1-ZQ7); `world/` builds the game, `history/` seeds the
past (ledger, prices, API usage, finished operations) and `scenario/` starts the operations through the dispatcher.
`state.db` is never touched.
"""
import sys
from pathlib import Path

_TESTS = str(Path(__file__).resolve().parents[2] / "tests")
if _TESTS not in sys.path:
    sys.path.append(_TESTS)

from scripts.ui_demo.services import demo_services  # noqa: E402 - needs tests/ on the path

__all__ = ["demo_services"]
