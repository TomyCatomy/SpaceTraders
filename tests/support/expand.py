"""Helpers of the expand script tests: a home system with a built gate, neighbours behind it, and a parked probe."""
from pathlib import Path

from harness.fake_server import FakeServer
from runtime.store import StateStore
from scripts.expand import ExpandConfig, ExpandHooks, ExpandOptions
from support.explore import H, chain, market
from support.idle import next_event_or_idle
from support.startup import FAKE_URL, InProcessHQ

TOKEN = "agent-token"


def world(**kwargs) -> FakeServer:
    """`support.explore.chain` (H - A - B - C, U unbuilt), the headquarters in H, probe P1 at H's gate."""
    server = chain(**kwargs)
    server.headquarters = market(H)
    return server


def options(tmp: Path, **kwargs) -> ExpandOptions:
    token = tmp / "agent.token"
    token.write_text(TOKEN + "\n")
    # Short re-read age: every FakeClock sleeper moves the shared time, so long waits between rounds age each other's
    # prices past what trading accepts.
    config = ExpandConfig(**{"settle_seconds": 900.0, "reread_age": 1080.0, **kwargs})
    return ExpandOptions(report=tmp / "expand.json", db=tmp / "unused.db", token_file=token, config=config)


def hooks(server: FakeServer, store: StateStore) -> ExpandHooks:
    return ExpandHooks(transport=server.transport(), base_url=FAKE_URL, clock=server.clock, store=store,
                       rate_limited=False, next_event=next_event_or_idle, hq_transport=InProcessHQ)
