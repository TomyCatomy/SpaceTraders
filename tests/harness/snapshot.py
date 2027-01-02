"""
What a process killed at one request leaves behind: the game, the database, and (because the tests share one Python
process) the few things actors remember per process. The crash-replay check takes these during one uninterrupted run
and resumes each, instead of running the same requests again up to every crash point.
"""
import pickle
from dataclasses import dataclass

import httpx

import actors.contract.state as contract_state
import actors.trade.state as trade_state
from harness.fake_server import FakeServer
from harness.sampling import Mode
from harness.transport import CrashingTransport
from runtime.db import memory_engine
from runtime.store import StateStore

_SCHEMAS = ("main", "cache")


@dataclass
class Snapshot:
    server: bytes
    database: list[bytes]
    memory: tuple

    def restore(self) -> tuple[FakeServer, StateStore]:
        engine = memory_engine()
        with engine.connect() as connection:
            for schema, pages in zip(_SCHEMAS, self.database, strict=True):
                connection.connection.driver_connection.deserialize(pages, name=schema)
        idle, infeasible = pickle.loads(self.memory)
        _replace(trade_state._IDLE, idle)
        _replace(contract_state._INFEASIBLE, infeasible)
        return pickle.loads(self.server), StateStore(engine)


def _replace(target, values) -> None:
    target.clear()
    target.update(values)


def take(server: FakeServer, store: StateStore) -> Snapshot:
    with store.engine.connect() as connection:
        raw = connection.connection.driver_connection
        assert not raw.in_transaction, "a transaction is open: the snapshot would not be the committed state"
        database = [raw.serialize(name=schema) for schema in _SCHEMAS]
    memory = pickle.dumps((trade_state._IDLE, contract_state._INFEASIBLE))
    return Snapshot(pickle.dumps(server), database, memory)


class RecordingTransport(CrashingTransport):
    """An uninterrupted run that takes a snapshot at each of `points`: before the request reaches the server, or after
    the server applied it and before the answer is seen."""

    def __init__(self, server: FakeServer, store: StateStore, points: list[tuple[Mode, int]]):
        super().__init__(server)
        self.store, self.points = store, set(points)
        self.taken: dict[tuple[Mode, int], Snapshot] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        index = self.count
        self._take("before", index)
        response = await super().handle_async_request(request)
        self._take("after", index)
        return response

    def _take(self, mode: Mode, index: int) -> None:
        if (mode, index) in self.points:
            self.taken[mode, index] = take(self.server, self.store)
