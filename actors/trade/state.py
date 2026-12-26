"""TradeRoute's state, and the cooldown after a ship found no trade."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Literal

from actors.trade.history import RoundRecord, RoundStart
from actors.trade.lean import LEAN_MARGIN
from actors.trade.lookahead import LOOKAHEAD
from actors.trade.plan import TradePlan
from actors.trade.quotes import DEFAULT_MIN_PROFIT, DEFAULT_SPEED, MAX_BATCHES, PRICE_MAX_AGE, PRICE_STEP, Quote
from actors.trade.systems import JUMP_MARGIN, MAX_JUMPS
from runtime.clock import Clock
from runtime.leases import ship_lease
from runtime.state import BaseState


class TradePhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    PLAN = "PLAN"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    BUY = "BUY"
    SELL = "SELL"


MUTATING = frozenset({TradePhase.BUY, TradePhase.SELL})


class TradeState(BaseState):
    kind: Literal["trade"] = "trade"
    phase: TradePhase = TradePhase.SHIP

    ship: str
    min_profit: int = DEFAULT_MIN_PROFIT  # per round, estimated, fuel included
    lean_margin: int | None = LEAN_MARGIN  # lean rounds when credits < this (lean.py); None: never
    price_max_age: timedelta = PRICE_MAX_AGE
    rounds: int | None = 1  # None: trade until no route clears min_profit
    burn: bool = True  # price legs in BURN too and let trips fly it, valued at the plan's profit per second
    max_batches: int = MAX_BATCHES
    price_step: float = PRICE_STEP
    cross_system: bool = False  # also sell in the systems reachable from the ship's through built gates (jumping)
    max_jumps: int = MAX_JUMPS  # jumps between buying and selling
    jump_margin: float = JUMP_MARGIN  # share of another system's sell price not counted on (systems.py)
    jump_cooldown: int | None = None  # seconds a jump costs (None: the observed reactor cooldown, else the default)

    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    fuel: int = 0
    fuel_capacity: int = 0
    speed: int = DEFAULT_SPEED
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}
    coords: dict[str, tuple[int, int]] | None = None
    quotes: dict[str, dict[str, Quote]] = {}  # market -> good -> prices this actor read (overlay on the cache)
    lookahead: int = LOOKAHEAD  # cross_system: choose by the sequence of this many trades it starts (1: by itself)
    asked_gates: list[str] = []  # gates this actor read, to find the way out of a system (cross_system)

    # This round.
    plan: TradePlan | None = None
    target_units: int = 0  # units of the good to hold before selling (held at planning + plan.units)
    selling: bool = False
    replans: int = 0

    # This visit to a market: valid while docked where they were read, cleared on every move and re-read.
    price: int | None = None  # the good's current purchase price (buying) or sell price (selling), estimated after
    trade_volume: int | None = None  # a transaction
    credits: int | None = None
    cash: int | None = None  # what the budget leaves this trade of those credits (budget.py); None: the credits

    rounds_done: int = 0
    reason: str | None = None  # why the actor stopped or last dropped a plan
    unloaded: list[str] = []  # what was tried to get rid of the cargo found aboard (unload.py)
    ran_out: bool = False  # stopped at PLAN with no paying route (not at its `rounds` limit): a pool runs it again

    # Bookkeeping for observability. Lost for a transaction whose response a crash lost; fuel not included.
    bought: int = 0
    spent: int = 0
    sold: int = 0
    earned: int = 0
    profit: int = 0  # earned - spent
    round_start: RoundStart | None = None  # the books when this round's plan was chosen
    history: list[RoundRecord] = []  # the latest rounds: plan vs outcome (actors/trade/history.py)

    @property
    def spendable(self) -> int | None:
        return self.credits if self.cash is None else self.cash

    def lendable(self) -> bool:
        """Nothing aboard (as last seen): lending the ship away loses at most a trip to a buy market."""
        return not any(self.cargo.values())

    finishes_tasks: ClassVar[bool] = True

    def stop_after_task(self) -> bool:
        """A round under way (or goods aboard) is finished, and no other started."""
        if self.plan is None and self.lendable():
            return False
        if self.rounds is None:  # set once, so a replayed removal does not allow another round
            self.rounds = self.rounds_done + 1
        return True

    def out_of_work(self) -> bool:
        return self.ran_out

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


@dataclass
class _Idle:
    until: datetime
    clock: Clock
    reason: str


_IDLE: dict[str, _Idle] = {}  # ship -> why its last run found nothing to trade, and until when to decline


def recently_idle(ship: str) -> str | None:
    """Why `ship`'s last trade run ended without a round, if within NO_TRADE_COOLDOWN; else None. Not persisted."""
    entry = _IDLE.get(ship)
    if entry is not None and entry.clock.now() >= entry.until:
        del _IDLE[ship]
        entry = None
    return None if entry is None else entry.reason
