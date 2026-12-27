"""Explore's state: the probes, the claimed systems, what the gates showed, and the purchase rules."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, model_validator

from actors.explore.members import ExploreMembers
from actors.explore.tiered import ExploreTiers
from runtime.leases import ship_lease
from runtime.state import BaseState

EXPLORE_LEASE = "explore"  # held by every Explore actor: claims of systems live in one actor, so one runs at a time
PROBE = "SHIP_PROBE"
DEFAULT_MAX_PROBE_PRICE = 60_000  # never pay more than this for a probe (about twice the usual live price)
OUTLIER_FACTOR = 3.0  # a yard asking more than this times the median known probe price is not "normal"
DEFAULT_MAX_SYSTEMS = 30
DEFAULT_ORDER_SIZE = 5  # probes of one order: small, so other yards buy in parallel
PRICE_STEP = 0.025  # what each purchase adds to a yard's price (live: 2-3% a probe)
DEFAULT_MAX_DEPTH = 6  # jumps from where the first probe started
POLL = timedelta(minutes=5)  # plan again this often when nothing else wakes it (a finishing leg or trip does)
POLL_LEG = timedelta(minutes=1)  # a leg looks again this often while the system's other probes read
REREAD_AGE = 3600.0  # seconds a market worth it may go unread: what its consumers accept (`price_max_age`)
ROUND_SHARE = 5 / 6  # rounds start this share of `reread_age` apart: waits and flights must not take it past
PROBE_TIME_VALUE = 30.0
SUPPLY_RETRY = timedelta(hours=1)  # after a supply order bought less than asked: none there for this long
MAX_FAILURES = 3  # failed legs or trips of one probe before it is given up

class ExploreError(Exception):
    """Explore cannot go on (a seed probe is missing, no cache). Permanent."""


class ExplorePhase(StrEnum):
    SHIPS = "SHIPS"  # list the fleet: where the seed probes are
    SAW_SHIPS = "SAW_SHIPS"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"  # map the next reached system: its waypoints (the gate)
    SAW_GATE = "SAW_GATE"  # its gate's connections
    SAW_NEIGHBOUR = "SAW_NEIGHBOUR"  # a neighbour's waypoints: is its gate built?
    SAW_RECHECK = "SAW_RECHECK"  # a gate known to be under construction: built by now?
    PLAN = "PLAN"  # take finished legs, trips and orders; map what was reached
    SAW_CREDITS = "SAW_CREDITS"  # decide: buy, scout, send on; spawn


class Step(StrEnum):
    ARRIVED = "ARRIVED"  # in a system with nothing running: buy first (once per system), then scout
    SCOUTING = "SCOUTING"  # a leg reads the system until its first read is complete
    READY = "READY"  # the first read is complete: send on (or settle)
    TRAVELLING = "TRAVELLING"
    SETTLED = "SETTLED"  # stays in its system, scouting it for good (a `forever` leg) or parked (keep_scouting off)
    LOST = "LOST"  # given up after MAX_FAILURES; no longer claimed


class ProbeRec(BaseModel):
    ship: str
    system: str  # where it is, or where its trip ends
    role: Literal["stay", "onward"]  # stay: the probe that claimed the system; onward: bought here, goes on
    step: Step = Step.ARRIVED
    child: str | None = None  # the running trip, order or leg
    target: str | None = None  # the system a trip goes to
    supply: int = 0  # probes to buy at this system for other systems' needs (not its own arrival order)
    supply_cap: int | None = None  # the most to pay for one of them; None: any price
    ordering: int = 0  # probes its running order asks for (one order per system)
    supply_for: list[str] = []  # where the probes it orders were chosen for (`source.py`)
    dest: str | None = None  # where this new probe was bought for
    pricing: bool = False  # its leg reads the shipyard's price before anything else
    failures: int = 0
    note: str | None = None
    removed: bool = False  # taken out by hand: LOST once its running child ends


class SystemRec(BaseModel):
    system: str
    claimed_by: str  # the probe sent there, or that started there
    depth: int  # jumps from the start
    reached: bool = False  # the claimant has arrived
    yards_read: bool = False  # the claimant was sent to read its yards' prices first (once)
    bought: bool = False  # the arrival purchase was decided (made, or not wanted)
    mapped: bool = False  # its gate and connections are in `gates`


class GateRec(BaseModel):
    gate: str | None  # the system's JUMP_GATE waypoint
    built: bool | None  # None: not read
    links: dict[str, str] = {}  # connected system -> its gate (known once the system is mapped)
    markets: int | None = None  # its marketplaces (claimed first where many); None: not counted


class ExploreState(ExploreTiers, ExploreMembers, BaseState):
    kind: Literal["explore"] = "explore"
    phase: ExplorePhase = ExplorePhase.SHIPS
    probes: list[str] = []  # the probes it starts with (any system; the first in each system stays there)
    max_probe_price: int = DEFAULT_MAX_PROBE_PRICE
    max_spend: int | None = None  # order no probe that would take `spent` above this
    probes_per_system: int | None = None  # most the first order in a system asks for; None: `max_probes`
    max_probes: int = DEFAULT_ORDER_SIZE  # cap of one order
    price_step: float = PRICE_STEP  # `source.py`
    max_systems: int = DEFAULT_MAX_SYSTEMS  # claimed systems, the first ones included
    max_depth: int = DEFAULT_MAX_DEPTH
    keep_scouting: bool = True  # probes that stay keep scouting (until cancelled); False: end when nothing is left
    probe_time_value: float = PROBE_TIME_VALUE  # credits a second sooner is worth (`source.py`)
    reread_age: float = REREAD_AGE  # target age of a market's prices
    balance: bool = True  # give each system exactly the probes that takes: move spare ones, park the rest
    handover: bool = True  # bought probes are held by the dispatcher until claimed (needs a running Dispatcher)
    poll: timedelta = POLL
    systems: dict[str, SystemRec] = {}
    fleet: dict[str, ProbeRec] = {}
    inherited: list[str] = []  # failed explorations taken over (`inherit.py`)
    looked: bool = False  # ... looked for since the last load or failed step
    gates: dict[str, GateRec] = {}
    to_map: list[str] = []
    neighbour_todo: list[str] = []
    map_reads: int = 0  # map reads started since the last decision
    fresh: bool = False  # the waypoints read under way asks the server (mapping.py)
    gates_checked: datetime | None = None  # when gates under construction were last queued again
    rechecked: bool = False  # ... since the last decision
    credits: int | None = None
    spent: int = 0
    bought: int = 0
    supply_blocked: dict[str, datetime] = {}  # yard system -> no supply order there before this
    waiting: str | None = None  # why something waits (a purchase turn, ...)
    problems: list[str] = []
    @model_validator(mode="before")
    @classmethod
    def _from_older_store(cls, data):
        """No `max_probes`, or a state from before probes per system were sized (no `reread_age`): updated."""
        if isinstance(data, dict) and data.get("max_probes", 0) is None:
            data = {key: value for key, value in data.items() if key != "max_probes"}
        if not isinstance(data, dict) or "status" not in data or {"probe_refresh", "reread_age"} & data.keys():
            return data
        fleet = dict(data.get("fleet") or {})
        if (ship := data.get("buying")) in fleet:
            rec = fleet[ship] if isinstance(fleet[ship], dict) else fleet[ship].model_dump()
            fleet[ship] = {**rec, "ordering": rec.get("supply") or 1}
        if data.get("max_probes") == 4:
            data = {key: value for key, value in data.items() if key != "max_probes"}
        return {**data, "fleet": fleet}

    def round_every(self) -> timedelta:
        """How far apart a lasting leg's rounds start; probes per system are sized by it too (`needs.py`)."""
        return self.target_age() * ROUND_SHARE

    def target_age(self) -> timedelta:
        return timedelta(seconds=self.reread_age)

    def claims(self) -> set[str]:
        ships = {p.ship for p in self.fleet.values() if p.step is not Step.LOST}
        return {EXPLORE_LEASE} | {ship_lease(ship) for ship in ships | (set(self.probes) - set(self.fleet))}

    def note(self, text: str) -> None:
        self.problems = [*self.problems[-19:], text]
