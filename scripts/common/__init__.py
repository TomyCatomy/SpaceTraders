"""
What the scripts (`scripts/startup`, `scripts/expand`) share: the client of HQ's HTTP API (`api/`), starting HQ in the
script's own process (`serve.py`), the decision loop (`controller.py`, `actions.py`, `waker.py`), the durable record
(`progress.py`), and small helpers (`runtime.py`, `tokens.py`, `cli.py`). Nothing here imports a script, and only
`serve.py` imports HQ (`tests/test_startup_imports.py`).
"""
