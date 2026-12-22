"""Crash scenarios, one at a time, against the uninterrupted run's outcome."""
from dataclasses import dataclass
from typing import Callable

from harness.crash_actor import Mode, run_actor, stored_claims
from harness.fake_server import FakeServer
from harness.snapshot import RecordingTransport, Snapshot
from harness.transport import Crash
from runtime.budget import Budget
from runtime.fetch_cache import FetchCache
from runtime.state import BaseState, Status
from runtime.store import StateStore


@dataclass
class Replay:
    """One crash scenario at a time, against the uninterrupted run's outcome."""
    make_world: Callable[[], FakeServer]
    make_state: Callable[[], BaseState]
    cache: Callable[[StateStore], FetchCache] | None
    expected: dict  # the game state the uninterrupted run left
    expected_actors: int  # how many actors it stored
    working_cash: int | None = None  # a budget is wired in: it must hold no claim at the end
    compare: Callable[[dict], dict] = lambda snapshot: snapshot  # the part of the game state that must match
    extra_actors: int = 0  # how many more actors than the reference a resumed run may store

    async def check_all(self, points: list[tuple[Mode, int]], snapshots: bool) -> None:
        """With `snapshots`, one more uninterrupted run records what a kill at each point leaves and each is resumed.
        Otherwise the actor is run again up to every point: needed with parallel actors (crash.py), and for a server
        with hooks, which cannot be copied (their state is out of sight)."""
        taken = await self.record(points) if snapshots else {}
        for mode, crash_at in points:
            if snapshots:
                await self.resume(f"crash {mode} request {crash_at}", *taken[mode, crash_at])
            else:
                await self.check(mode, crash_at)

    async def record(self, points: list[tuple[Mode, int]]) -> dict[tuple[Mode, int], tuple[Snapshot, str]]:
        world, store, state = self.make_world(), StateStore.in_memory(), self.make_state()
        recording = RecordingTransport(world, store, points)
        await run_actor(world, store, state=state, cache=self.cache, working_cash=self.working_cash,
                        transport=recording)
        assert set(recording.taken) == set(points), "the second uninterrupted run made fewer requests than the first"
        return {point: (snapshot, state.actor_id) for point, snapshot in recording.taken.items()}

    async def check(self, mode: Mode, crash_at: int) -> None:
        world, store, state = self.make_world(), StateStore.in_memory(), self.make_state()
        try:
            await run_actor(world, store, state=state, crash_at=crash_at, mode=mode, cache=self.cache,
                            working_cash=self.working_cash)
        except Crash:
            pass
        else:
            raise AssertionError(f"expected a crash at request {crash_at} ({mode})")
        await self.verify(f"crash {mode} request {crash_at}", world, store, state.actor_id)

    async def resume(self, where: str, snapshot: Snapshot, actor_id: str) -> None:
        await self.verify(where, *snapshot.restore(), actor_id)

    async def verify(self, where: str, world: FakeServer, store: StateStore, actor_id: str) -> None:
        assert store.leases() == stored_claims(store), f"{where}: stored leases disagree with stored states"
        resumed, _ = await run_actor(world, store, actor_id=actor_id, cache=self.cache, working_cash=self.working_cash)
        self.check_outcome(where, world, store, resumed)

    def check_outcome(self, where: str, world: FakeServer, store: StateStore, resumed: BaseState) -> None:
        assert resumed.status is Status.DONE, f"{where}: resumed run ended {resumed.status}: {resumed.last_error}"
        assert self.compare(world.snapshot()) == self.expected, f"{where}: outcome differs from the uninterrupted run"
        assert 0 <= len(store.load()) - self.expected_actors <= self.extra_actors, \
            f"{where}: spawned a different number of actors"
        assert store.leases() == {}, f"{where}: leases left behind"
        if self.working_cash is not None:
            assert Budget(store.engine, world.clock).claims() == [], f"{where}: budget claims left behind"
