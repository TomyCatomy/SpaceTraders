"""`--serve-hq`: the startup run serves HQ's HTTP API on its own runtime, and stops it with the run."""
from unittest.mock import patch

import httpx
import pytest
from support.hq import _inline
from support.startup import hooks, options, world

from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.serve import parse_bind


def test_parse_bind_takes_local_hosts_only():
    assert parse_bind("8000") == ("127.0.0.1", 8000)
    assert parse_bind("localhost:9") == ("localhost", 9)
    with pytest.raises(ValueError, match="not a local address"):
        parse_bind("0.0.0.0:8000")


async def test_a_run_serves_hq_over_its_own_runtime(tmp_path):
    seen: dict = {}

    async def serving(url: str) -> None:
        async with httpx.AsyncClient(base_url=url) as http:
            seen["health"] = (await http.get("/health")).json()
            seen["overview"] = (await http.get("/overview")).json()
            seen["operations"] = (await http.get("/operations")).status_code
        seen["url"] = url

    run = options(tmp_path, target_credits=600_000)
    run.serve_hq = ("127.0.0.1", 0)
    hook = hooks(world(), StateStore.in_memory())
    hook.hq_serving = serving
    with patch("fastapi.routing.run_in_threadpool", _inline):  # the in-memory test store is one shared connection
        progress = await run_startup(run, hook)

    assert progress.phase is Phase.DONE and seen["url"].startswith("http://127.0.0.1:")
    assert seen["health"]["status"] == "ok" and seen["operations"] == 200
    assert seen["overview"]["credits"] > 0 and "ships_by_state" in seen["overview"]
    with pytest.raises(httpx.ConnectError):  # shut down with the run
        async with httpx.AsyncClient() as http:
            await http.get(seen["url"] + "/health")
