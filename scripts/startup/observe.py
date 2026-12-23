"""What the controller sees each tick (`Observation`): read from the cache, the dispatcher and the supervisor only."""
from dataclasses import dataclass, field
from datetime import datetime

from actors.jobs import ShipInfo
from models.systems.supply_chain import SupplyChain
from models.systems.waypoint import Waypoint
from runtime.leases import ship_lease
from runtime.state import BaseState
from scripts.startup import trade_budget
from scripts.startup.cargo import CargoOption
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import COMMAND, HAULERS, SURVEYORS, by_class
from scripts.startup.income import Income
from scripts.startup.observe_freeze import Freeze, observe_freeze
from scripts.startup.observe_gate import observe_gate, observe_site
from scripts.startup.observe_next import observe_next
from scripts.startup.observe_plan import observe_plan
from scripts.startup.observe_survey import observe_survey
from scripts.startup.observe_trade import observe_trade
from scripts.startup.observe_yards import observe_yards
from scripts.startup.plan import Maker
from scripts.startup.progress import Phase
from scripts.startup.runtime import StartupRuntime
from scripts.startup.sites import SiteView, crews_of, site_views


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
    ships: dict[str, ShipInfo] = field(default_factory=dict)  # the dispatcher's last scan
    scanned_at: datetime | None = None  # ... and when it was taken
    leased: set[str] = field(default_factory=set)  # ships some actor holds
    running: list[BaseState] = field(default_factory=list)  # top-level actors running
    policy: dict = field(default_factory=dict)  # the dispatcher's current policy (JSON)
    operations: dict[str, dict] = field(default_factory=dict)  # running operations by id (`Dispatcher.operations()`)
    feeders: set[str] = field(default_factory=set)  # cargo ships kept for feeding the gate's makers
    mined: set[str] = field(default_factory=set)  # goods running extraction sites yield
    traders: dict[str, dict] = field(default_factory=dict)  # raw input -> market -> (sells it, its supply)
    incoming: int = 0  # ships being handed over (bought, not yet delivered)
    gate: str | None = None  # the home system's JUMP_GATE
    gate_complete: bool | None = None  # None: not known yet
    surveys: int = 0  # valid surveys cached in the system
    command_targets: bool = False  # the command ship has sites it could survey (observe_survey.py, FLEET on)
    command_surveyed: bool = False  # its survey tour has been started (ever)
    refused_surveys: list[str] = field(default_factory=list)  # survey targets refused for good (dispatcher)
    cargo: dict[str, CargoOption] = field(default_factory=dict)  # cargo ship types sold, with their credits/h (TRADE)
    income: Income = field(default_factory=Income)  # measured contract and trade rates (from TRADE on)
    gate_goods: list[str] | None = None  # the gate's materials still missing (None: the site was never read)
    resting: dict[str, int] = field(default_factory=dict)  # gate good -> its lowest recent price (observe_gate.py)
    gate_needs: dict[str, int] | None = None  # gate good -> units still missing (None: the site was never read)
    chain: SupplyChain | None = None  # the game's supply chain, if cached (PLAN only)
    makers: dict[str, list[Maker]] = field(default_factory=dict)  # gate good -> markets exporting it (PLAN only)
    connections: list[str] | None = None  # the complete gate's connected gates (cfg.next_hooks, EARN)
    beyond: dict[str, list[str]] = field(default_factory=dict)  # their systems -> shipyards cached there
    watch: list[str] = field(default_factory=list)  # the gate materials' makers (PLAN on)
    freeze: Freeze | None = None  # how many untraded markets stand still (observe_freeze.py)
    sites: dict[str, SiteView] | None = None  # per extraction mode, where its ships can go (in EXTRACTION only)

    def classes(self) -> dict[str, list[str]]:
        return by_class(self.ships, set() if self.gate_complete else self.feeders)

    def free(self, ship_class: str) -> list[str]:
        return [s for s in self.classes().get(ship_class, []) if s not in self.leased]

    def running_kinds(self) -> set[str]:
        return {state.kind for state in self.running}

    def of_kind(self, kind: str) -> list[BaseState]:
        return [s for s in self.running if s.kind == kind]

    def trade_pool(self) -> BaseState | None:
        """The running multi-ship actor whose template trades, if any."""
        return next((s for s in self.of_kind("multi_ship") if s.template.kind == "trade"), None)

    def pool_members(self) -> list[str]:
        """The trade pool's cargo ships, still ours: running in it, lent out, or borrowed by the gate (mid-loan)."""
        pool, haulers = self.trade_pool(), set(self.classes().get(HAULERS, []))
        lent = [] if pool is None else [*pool.lent, *(s for g in self.of_kind("build_gate") for s in g.borrowed)]
        return [s for s in dict.fromkeys([*(pool.ships if pool else []), *lent]) if s in haulers]

    def pending(self, kind: str) -> list[dict]:
        """Operations of `kind` started with only ships to buy: a record, no actor yet (status `starting`)."""
        running = {state.actor_id for state in self.running}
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


def observe(rt: StartupRuntime, cfg: StartupConfig | None = None, phase: Phase | None = None,
            feeders=()) -> Observation:
    """What the controller sees; with `cfg` and a `phase` from TRADE on also the income and cargo views."""
    reader, now = rt.cache.reader, rt.clock.now()
    obs = Observation(now=now, feeders=set(feeders), ships=dict(_dispatcher(rt).ships),
                      running=[s for s in rt.supervisor.running() if s.parent_id is None],
                      policy=_dispatcher(rt).policy.model_dump(mode="json"),
                      operations={op["id"]: op for op in rt.dispatcher.operations()},
                      incoming=len(rt.dispatcher.fleet_ships(state="incoming")))
    obs.scanned_at = _dispatcher(rt).scanned_at
    obs.refused_surveys = list(_dispatcher(rt).refused.get("survey_sites", []))
    leases = rt.supervisor.leases.snapshot()
    obs.leased = {s for s in obs.ships if leases.get(ship_lease(s))}
    agent = reader.agent(rt.agent_symbol)
    if agent is None:
        return obs
    obs.credits, obs.agent_at, obs.hq = agent.value.credits, agent.fetched_at, agent.value.headquarters
    obs.system = obs.hq.rsplit("-", 1)[0]
    obs.ship_room = rt.budget and trade_budget.ship_room(rt, obs, cfg)
    obs.waypoints = getattr(reader.waypoints(obs.system), "value", None)
    observe_yards(obs, reader)
    observe_site(obs, reader)
    obs.surveys = reader.survey_count(system=obs.system, valid_at=now)
    obs.freeze = observe_freeze(obs, reader, cfg) if cfg is not None else None
    if cfg is not None and phase is not None and phase.at_least(Phase.TRADE):
        observe_trade(obs, reader, cfg, phase)
    if cfg is not None and phase is not None and phase.at_least(Phase.FLEET):
        observe_survey(obs, rt, cfg)
    if cfg is not None and phase is not None and phase.at_least(Phase.PLAN) and obs.gate_complete is not True:
        observe_gate(obs, reader, cfg)
        observe_plan(obs, reader)
    if cfg is not None and cfg.next_hooks and phase is Phase.EARN:
        observe_next(obs, reader)
    if cfg is not None and phase in (Phase.EXTRACTION, Phase.GATE, Phase.EARN):
        classes = obs.classes()
        obs.sites = site_views(reader, obs.system, now, cfg, crews_of(classes, cfg), classes.get(SURVEYORS, []))
    return obs


def _dispatcher(rt: StartupRuntime):
    return rt.supervisor.get(rt.dispatcher.actor_id)
