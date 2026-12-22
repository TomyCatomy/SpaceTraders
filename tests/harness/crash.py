"""
Crash injection and the generic crash-replay check.

`Crash` derives from BaseException so the runner's step-error handling does not catch it: it behaves like the
process being killed. Two modes:
- "before": the request never reaches the server;
- "after": the server applies the request, but the response is lost (also what a network timeout looks like).
"""
from dataclasses import dataclass
from typing import Callable

from harness.crash_actor import Mode, make_api, run_actor, stored_claims
from harness.fake_server import FakeServer
from harness.replay import Replay
from harness.sampling import scenarios
from harness.transport import Crash, CrashingTransport, ReferenceTransport
from runtime.fetch_cache import FetchCache
from runtime.state import BaseState, Status
from runtime.store import StateStore

__all__ = ["Crash", "CrashingTransport", "Mode", "ReplayReport", "assert_crash_safe", "make_api", "run_actor",
           "stored_claims"]


@dataclass
class ReplayReport:
    reference_calls: int
    scenarios: int
    unchanged: frozenset[int] = frozenset()  # requests that left the server as it was

    @property
    def expected_scenarios(self) -> int:
        """How many scenarios the check runs for this many requests (all of them, or the sample)."""
        return len(scenarios(self.reference_calls, self.unchanged))


async def assert_crash_safe(make_world: Callable[[], FakeServer],
                            make_state: Callable[[], BaseState],
                            cache: Callable[[StateStore], FetchCache] | None = None,
                            working_cash: int | None = None,
                            compare: Callable[[dict], dict] | None = None,
                            extra_actors: int = 0) -> ReplayReport:
    """
    Run the actor once without crashes to get the reference outcome. Then, for every request index and both crash
    modes (once for a read that changed nothing, sampling.py `scenarios`), crash there, resume from the store, and
    require the same outcome as the reference run: the same game state and the same number of stored actors (so a
    resumed parent never spawns duplicates). The stored leases must match the stored states right after the crash,
    and be gone at the end. With `cache`, every run uses a cache on its own store (passed to `run_actor`). With
    `working_cash` every run has a budget, and no claim may be left at the end. With `compare`, both game states are
    passed through it before they are compared (to leave out a part that legitimately depends on timing, such as what
    an extractor mined after the work was done), and `extra_actors` lets a resumed run store that many more actors
    than the reference (one more such cycle).
    """
    compare = compare or (lambda snapshot: snapshot)
    world = make_world()
    reference_store, reference = StateStore.in_memory(), ReferenceTransport(world)
    final, reference_calls = await run_actor(world, reference_store, state=make_state(), cache=cache,
                                             working_cash=working_cash, transport=reference)
    assert final.status is Status.DONE, f"reference run did not finish: {final.last_error}"
    replay = Replay(make_world, make_state, cache, compare(world.snapshot()), len(reference_store.load()),
                     working_cash, compare, extra_actors)
    points = scenarios(reference_calls, frozenset(reference.unchanged))
    # Spawned actors run on for a moment after one of them dies, so what a crash leaves then depends on more than the
    # request it hit: only a run of one actor (and its sub-actors) is resumed from snapshots.
    await replay.check_all(points, snapshots=reference.visible and len(reference_store.load()) == 1)
    return ReplayReport(reference_calls, len(points), frozenset(reference.unchanged))
