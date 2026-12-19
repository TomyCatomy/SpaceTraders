"""BuildGate's state: the site, the ships, the budget, and the batches running."""
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from actors.build_gate.members import GateMembers
from actors.contract_plan import CONTRACT_TIME_VALUE
from runtime.leases import ship_lease
from runtime.state import BaseState, ShipRequest

DEFAULT_CREDIT_RESERVE = 100_000  # credits BuildGate never spends (contracts and the rest keep running)
DEFAULT_POLL = timedelta(minutes=5)  # plan again this often while waiting (a finishing batch wakes it sooner)
PRICE_MAX_AGE = timedelta(hours=1)  # cached prices younger than this count as known
PRICE_MARGIN = 1.25  # without a `max_unit_price`: a batch stops buying above the known price times this


class BuildGateError(Exception):
    """The gate cannot be supplied with these ships here. Permanent: retrying cannot help."""


class GatePhase(StrEnum):
    WAYPOINTS = "WAYPOINTS"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    HOLD = "HOLD"  # read a ship whose hold size is not known yet (a borrowed one)
    SAW_HOLD = "SAW_HOLD"
    PLAN = "PLAN"  # take lent ships, absorb finished batches, take the pipelines, read the site
    SAW_SITE = "SAW_SITE"
    SAW_CREDITS = "SAW_CREDITS"
    TERMINATED = "TERMINATED"  # the ships' wind-down batches have finished


class GateBatch(BaseModel):
    """A batch: one ship buying one material at one market, budgeted at `unit_price` (its `stop_above`)."""
    ship: str
    good: str
    market: str
    unit_price: int


class BuildGateState(GateMembers, BaseState):
    kind: Literal["build_gate"] = "build_gate"
    phase: GatePhase = GatePhase.WAYPOINTS

    ship: str | None = None  # its own ship, if any (the `gate` job's); else it works with borrowed ones only
    system: str | None = None  # the gate's system (from `gate` when None)
    gate: str | None = None  # the construction site; None: the system's JUMP_GATE
    buyers: list[str] = []  # more ships of its own
    credit_reserve: int = DEFAULT_CREDIT_RESERVE
    max_unit_price: dict[str, int] | int | None = None  # per good (or one for all): never pay more per unit
    price_max_age: timedelta = PRICE_MAX_AGE
    borrow: int = 3  # at most this many pool ships to borrow while more holds would help
    burn: bool = True
    time_value: float | None = CONTRACT_TIME_VALUE
    poll: timedelta = DEFAULT_POLL
    max_failures: int = 3  # failed batches of one ship in a row (without a supply) before it is left out

    # The system: coordinates and which market sells which good (EXPORT / EXCHANGE).
    coords: dict[str, tuple[int, int]] = {}
    marketplaces: list[str] = []
    market_cursor: int = 0
    sells: dict[str, dict[str, str]] = {}
    holds: dict[str, int] = {}  # ship -> cargo capacity

    # Borrowing: ships are asked for while more holds would help; lent ones join `borrowed`.
    borrow_wanted: int = 0
    offered: list[str] = []
    borrowed: list[str] = []

    # The site and the credits, as last seen; the running batches.
    complete: bool = False
    remaining: dict[str, int] = {}  # good -> units still required
    sampled: dict[str, int] = {}  # good -> pipelines of the running batches, taken before the last site read
    committed: int = 0  # credits the running batches may still spend (pipelines at their unit prices)
    credits: int = 0
    batches: dict[str, GateBatch] = {}  # running, by actor id
    last_batch: dict[str, GateBatch] = {}  # ship -> its latest batch (the wind-down needs one per ship)
    ship_failures: dict[str, int] = {}
    given_up: list[str] = []
    leaving: list[str] = []  # ships taken out of the gate build while a batch of theirs runs: no new batch; then gone
    waiting: dict[str, str] = {}  # good -> why none of it is bought now
    price_rules: dict[str, str] = {}  # good -> how its seller was chosen: fresh / stale / nearest (plan.choose_seller)
    problems: list[str] = []
    terminated: list[str] = []

    # Bookkeeping, from finished batches.
    spawned_batches: int = 0
    acquired: int = 0
    supplied: int = 0
    spent: int = 0
    left: int = 0
    inflight: dict[str, int] = {}  # acquired / supplied / spent of the running batches, as of the last sample

    def live_counts(self) -> dict[str, int]:
        """The operation's counters as views show them: finished batches plus what the running ones did so far."""
        return {name: getattr(self, name) + self.inflight.get(name, 0) for name in ("acquired", "supplied", "spent")}

    def parked(self) -> str | None:
        """Why nothing is bought now (the price is above the limit, no known price, no credits), for status views."""
        if self.finished or self.complete or self.batches or not self.waiting:
            return None
        return "waiting: " + "; ".join(self.waiting.values())

    def all_ships(self) -> list[str]:
        return list(dict.fromkeys([*([self.ship] if self.ship else []), *self.buyers, *self.borrowed]))

    def forget_ship(self, ship: str) -> None:
        """A ship that leaves for good: out of every list (no wind-down batch for it)."""
        if self.ship == ship:
            self.ship = None
        self.buyers = [x for x in self.buyers if x != ship]
        self.leaving = [x for x in self.leaving if x != ship]
        self.borrowed = [x for x in self.borrowed if x != ship]
        self.last_batch.pop(ship, None)
        self.holds.pop(ship, None)

    def limit(self, good: str) -> int | None:
        if isinstance(self.max_unit_price, dict):
            return self.max_unit_price.get(good)
        return self.max_unit_price

    def claims(self) -> set[str]:
        claims = {ship_lease(ship) for ship in self.all_ships()}
        if self.gate is not None:
            claims.add(f"construction:{self.gate}")  # one BuildGate per site
        return claims

    def ship_request(self) -> ShipRequest | None:
        missing = min(self.borrow_wanted, self.borrow - len(self.borrowed)) - len(self.offered)
        if self.finished or self.complete or missing <= 0:
            return None
        return ShipRequest(count=missing, system=self.system)

    def offer_ships(self, ships: list[str]) -> list[str]:
        request = self.ship_request()
        if request is None:
            return []
        taken = [s for s in ships if s not in self.all_ships() and s not in self.offered][:request.count]
        self.offered = [*self.offered, *taken]
        return taken
