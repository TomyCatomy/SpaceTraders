"""What the controller sees each tick (`Observation`); `look.py` fills it."""
from dataclasses import dataclass, field
from datetime import datetime

from scripts.startup.api import RunningActor, ScoutPlan, ShipInfo, SupplyChain, Waypoint
from scripts.startup.cargo import CargoOption
from scripts.startup.fleet import COMMAND, HAULERS, by_class
from scripts.startup.haul import Haul
from scripts.startup.income import Income
from scripts.startup.observe_freeze import Freeze
from scripts.startup.plan import Maker
from scripts.startup.sites import SiteView
from scripts.startup.sizing import Sizing


@dataclass
class Observation:
    now: datetime
    credits: int | None = None  # the cached agent's
    ship_room: object = None  # reserve -> what the budget would let a ship purchase keeping it hold now
    agent_at: datetime | None = None  # when the cached agent was read
    system: str | None = None  # the headquarters' system
    hq: str | None = None
    waypoints: list[Waypoint] | None = None  # the home system's complete list, if cached
    yards: dict[str, list[str]] = field(default_factory=dict)  # cached shipyard -> ship types it sells
    prices: dict[str, int] = field(default_factory=dict)  # ship type -> cheapest known price in the system
    scouting: ScoutPlan | None = None  # HQ's scout plan for the system's markets
    ships: dict[str, ShipInfo] = field(default_factory=dict)  # the dispatcher's last scan
    scanned_at: datetime | None = None  # ... and when it was taken
    leased: set[str] = field(default_factory=set)  # ships some actor holds
    held: set[str] = field(default_factory=set)  # ships held on purpose: never touched
    sizing: Sizing | None = None  # what the pool's completed trades say about its size (sizing.py)
    pool_size: int | None = None  # the size decided from it (Progress.pool_size)
    haul: Haul | None = None  # what the extraction's transports are worth (haul.py)
    running: list[RunningActor] = field(default_factory=list)  # top-level actors running
    policy: dict = field(default_factory=dict)  # the dispatcher's current policy (JSON)
    operations: dict[str, dict] = field(default_factory=dict)  # running operations by id (`GET /operations`)
    history: list[dict] = field(default_factory=list)  # ... and with the finished ones (`?finished=true`)
    feeders: set[str] = field(default_factory=set)  # cargo ships kept for feeding the gate's makers
    mined: set[str] = field(default_factory=set)  # goods running extraction sites yield
    traders: dict[str, dict] = field(default_factory=dict)  # raw input -> market -> (sells it, its supply)
    quotes: dict = field(default_factory=dict)  # (market, good) -> its last known price row (PLAN on)
    incoming: int = 0  # ships being handed over (bought, not yet delivered)
    gate: str | None = None  # the home system's JUMP_GATE
    gate_complete: bool | None = None  # None: not known yet
    surveys: int = 0  # valid surveys cached in the system
    command_targets: bool = False  # the command ship has sites it could survey (observe_survey.py, FLEET on)
    command_surveyed: bool = False  # its survey tour has been started (ever)
    refused_surveys: list[str] = field(default_factory=list)  # survey targets refused for good (dispatcher)
    survey_blocked: dict[str, str] = field(default_factory=dict)  # idle surveyor -> why it gets no tour (no surveys)
    cargo: dict[str, CargoOption] = field(default_factory=dict)  # cargo ship types sold, with their credits/h (TRADE)
    income: Income = field(default_factory=Income)  # measured contract and trade rates (from TRADE on)
    gate_goods: list[str] | None = None  # the gate's materials still missing (None: the site was never read)
    resting: dict[str, int] = field(default_factory=dict)  # gate good -> its lowest recent price (observe_gate.py)
    gate_progress: float | None = None  # share of all the gate's units delivered
    gate_needs: dict[str, int] | None = None  # gate good -> units still missing (None: the site was never read)
    chain: SupplyChain | None = None  # the game's supply chain, if cached (PLAN only)
    makers: dict[str, list[Maker]] = field(default_factory=dict)  # gate good -> markets exporting it (PLAN only)
    connections: list[str] | None = None  # the complete gate's connected gates (cfg.next_hooks, EARN)
    beyond: dict[str, list[str]] = field(default_factory=dict)  # their systems -> shipyards cached there
    chain_makers: dict[str, list[Maker]] = field(default_factory=dict)  # ... for every good down the chain (PLAN)
    watch: list[str] = field(default_factory=list)  # the gate materials' makers (PLAN on)
    feed_sales: dict = field(default_factory=dict)  # (operation, good) -> units it sold lately (the checks)
    bought_at: dict[str, datetime] = field(default_factory=dict)  # good -> our latest purchase (the checks)
    freeze: Freeze | None = None  # how many untraded markets stand still (observe_freeze.py)
    sites: dict[str, SiteView] | None = None  # per extraction mode, where its ships can go (in EXTRACTION only)

    def classes(self) -> dict[str, list[str]]:
        return by_class(self.ships, set() if self.gate_complete else self.feeders)

    def free(self, ship_class: str) -> list[str]:
        return [s for s in self.classes().get(ship_class, []) if s not in self.leased and s not in self.held]

    def running_kinds(self) -> set[str]:
        return {actor.kind for actor in self.running}

    def of_kind(self, kind: str) -> list[RunningActor]:
        return [s for s in self.running if s.kind == kind]

    def trade_pool(self) -> RunningActor | None:
        """The running multi-ship actor whose template trades, if any."""
        return next((s for s in self.of_kind("multi_ship") if s.template.kind == "trade"), None)

    def pool_members(self) -> list[str]:
        """The trade pool's cargo ships, still ours: running in it, lent out, or borrowed by the gate (mid-loan)."""
        pool, haulers = self.trade_pool(), set(self.classes().get(HAULERS, []))
        lent = [] if pool is None else [*pool.lent, *(s for g in self.of_kind("build_gate") for s in g.borrowed)]
        return [s for s in dict.fromkeys([*(pool.ships if pool else []), *lent]) if s in haulers]

    def pending(self, kind: str) -> list[dict]:
        """Operations of `kind` started with only ships to buy: a record, no actor yet (status `starting`)."""
        running = {actor.actor_id for actor in self.running}
        return [o for o in self.operations.values()
                if o["kind"] == kind and o["id"] not in running and o["status"] == "starting"]

    def command_ship(self) -> str | None:
        return next(iter(self.classes().get(COMMAND, [])), None)

    def parked(self) -> dict[str, str]:
        """Shipyard -> the ship a `stay` actor keeps there (once it has arrived)."""
        return {s.at: s.ship for s in self.of_kind("stay") if s.since is not None}

    def shipyard_waypoints(self) -> list[str]:
        return sorted(w.symbol for w in self.waypoints or [] if any(t.symbol == "SHIPYARD" for t in w.traits or []))

    def coords(self) -> dict[str, tuple[int, int]]:
        return {w.symbol: (w.x, w.y) for w in self.waypoints or []}
