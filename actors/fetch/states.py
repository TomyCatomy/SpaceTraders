"""The fetch states: one per read, each with a typed `result` and a `max_age`."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Literal

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Ship
from models.systems.jump_gate import Construction, JumpGate
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from models.systems.supply_chain import SupplyChain
from models.systems.waypoint import Waypoint
from runtime.state import BaseState


class FetchPhase(StrEnum):
    FETCH = "FETCH"


class FetchState(BaseState):
    """Base of every fetch state. Subclasses declare `kind`, their request fields and a typed `result`."""
    phase: FetchPhase = FetchPhase.FETCH

    max_age: timedelta | None = None  # None: ask the server; else accept a cached answer at most this old
    result: Any = None  # set when done; subclasses narrow the type
    fetched_at: datetime | None = None  # when `result` was read from the API (clock time), cached or not
    from_cache: bool = False
    # A read's answer is no progress of its own (runtime/state/progress.py): its reader's state shows what it learnt.
    progress_ignores: ClassVar[frozenset[str]] = frozenset({"result", "fetched_at", "from_cache", "total", "complete"})

    def _took_cached(self) -> None:
        """Called once `result` was set from a cache hit; list fetches complete their bookkeeping here."""


class FetchListState(FetchState):
    """
    Base of list fetches (every page of a paginated query). The cache answers a list fetch only from a complete
    snapshot of the same query (runtime/fetch_cache.py), so a cached answer is always every item there is.
    """
    max_count: int | None = None  # stop after this many items (None: all of them)
    total: int | None = None  # how many items the query has (`meta.total`; the snapshot's size when cached)
    complete: bool = False  # `result` holds every item of the query (it was not cut short by max_count)

    def _took_cached(self) -> None:
        # The cache returns the whole snapshot; asking for more than exist simply gets all of them.
        self.total = len(self.result)
        if self.max_count is not None:
            self.result = self.result[:self.max_count]
        self.complete = len(self.result) >= self.total

    def _count(self) -> int:
        return -1 if self.max_count is None else self.max_count

    def _read(self, items: list, total: int) -> None:
        self.result, self.total, self.complete = items, total, len(items) >= total


class FetchShipState(FetchState):
    kind: Literal["fetch_ship"] = "fetch_ship"
    ship: str
    written_back: bool = False  # `max_age` counts from the last full read: newer action responses are written back
    result: Ship | None = None


class FetchShipsState(FetchListState):
    """All our ships (every page; 20 per request)."""
    kind: Literal["fetch_ships"] = "fetch_ships"
    result: list[Ship] | None = None


class FetchWaypointsState(FetchListState):
    """The waypoints of a system (every page; 20 per request), optionally only those with the trait `traits`."""
    kind: Literal["fetch_waypoints"] = "fetch_waypoints"
    system: str
    traits: str | None = None  # e.g. "MARKETPLACE"
    result: list[Waypoint] | None = None


class FetchWaypointState(FetchState):
    """One waypoint (one request, against a page per 20 for its system's list). Never answered by the cache; the
    answer updates the waypoint in the cached lists."""
    kind: Literal["fetch_waypoint"] = "fetch_waypoint"
    system: str
    waypoint: str
    result: Waypoint | None = None


class FetchMarketState(FetchState):
    """A market. Trade goods and prices are only included while one of our ships is at the waypoint."""
    kind: Literal["fetch_market"] = "fetch_market"
    system: str
    waypoint: str
    result: Market | None = None


class FetchShipyardState(FetchState):
    """A shipyard. `shipTypes` always; `ships` (prices and specs) only while one of our ships is at the waypoint."""
    kind: Literal["fetch_shipyard"] = "fetch_shipyard"
    system: str
    waypoint: str
    result: Shipyard | None = None


class FetchAgentState(FetchState):
    kind: Literal["fetch_agent"] = "fetch_agent"
    result: Agent | None = None


class FetchContractState(FetchState):
    """One of our contracts. The SQL cache answers a `max_age` read from the last full contract it saw: a read, or an
    accept / deliver / fulfill / negotiate response (write-back). Use None where it may have changed unseen.
    """
    kind: Literal["fetch_contract"] = "fetch_contract"
    contract_id: str
    result: Contract | None = None


class FetchContractsState(FetchState):
    """All our contracts (every page). Never answered by the cache (contracts appear unseen); its items are stored."""
    kind: Literal["fetch_contracts"] = "fetch_contracts"
    result: list[Contract] | None = None


class FetchJumpGateState(FetchState):
    """A jump gate's connections (static: they change only when a gate is built)."""
    kind: Literal["fetch_jump_gate"] = "fetch_jump_gate"
    system: str
    waypoint: str
    result: JumpGate | None = None


class FetchConstructionState(FetchState):
    """A construction site's materials (a gate being built). Never answered by the cache: others supply it too."""
    kind: Literal["fetch_construction"] = "fetch_construction"
    system: str
    waypoint: str
    result: Construction | None = None


class FetchSupplyChainState(FetchState):
    """The game's supply chain (global; rarely changes: callers accept a day-old answer)."""
    kind: Literal["fetch_supply_chain"] = "fetch_supply_chain"
    result: SupplyChain | None = None
