"""The phases' decisions: for each phase, what to do now (pure functions of the Observation and the Progress)."""
from dataclasses import replace

from actors.build_gate import BuildGateState
from actors.fetch import FetchAgentState, FetchShipyardState, FetchWaypointsState
from runtime.control import AssignJob, CancelActor
from runtime.state import BaseState
from scripts.startup.actions import Action, advance, start, wait
from scripts.startup.buying import owned, park_yards, probes_wanted, purchase
from scripts.startup.config import PROBE, SHUTTLE, StartupConfig
from scripts.startup.crew import extraction_crew
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.policy import EXTRACTION_STARTED
from scripts.startup.progress import Phase, Progress

GATE_COMPLETE, TARGET_REACHED = "gate_complete", "target_reached"


def fetch(obs: Observation, progress: Progress, cfg: StartupConfig, key: str, text: str, state: BaseState) -> Action:
    """A one-off read (a fetch actor; its answer goes into the cache), unless one runs or was started lately."""
    since = progress.since(key, obs.now)
    if state.kind in obs.running_kinds() or (since is not None and since < cfg.fetch_retry):
        return wait(key, f"waiting for: {text}")
    return start(key, text, state)


def refresh_agent(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """Every phase: keep the cached credits at most `agent_refresh` old (one GET /my/agent)."""
    age = None if obs.agent_at is None else (obs.now - obs.agent_at).total_seconds()
    if age is not None and age < cfg.agent_refresh:
        return []
    action = fetch(obs, progress, cfg, "fetch:agent", "re-read the agent (credits)", FetchAgentState())
    return [replace(action, quiet=True)]


def boot(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    if obs.system is None:
        return [wait("boot", "no cached agent yet")]
    if obs.waypoints is None:
        return [fetch(obs, progress, cfg, "fetch:waypoints", f"read the waypoints of {obs.system}",
                      FetchWaypointsState(system=obs.system))]
    missing = [y for y in obs.shipyard_waypoints() if y not in obs.yards]
    if missing:
        return [fetch(obs, progress, cfg, f"fetch:shipyard:{y}", f"read what shipyard {y} sells",
                      FetchShipyardState(system=obs.system, waypoint=y)) for y in missing]
    return [advance(Phase.PROBES, f"home system {obs.system}: {len(obs.waypoints)} waypoints; shipyards {obs.yards}; "
                                  f"gate {obs.gate} complete={obs.gate_complete}; probes park at "
                                  f"{park_yards(obs, cfg)}")]


def probes(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    wanted, have = probes_wanted(obs, cfg), owned(obs, PROBE)
    if have >= wanted or not any(PROBE in types for types in obs.yards.values()):
        return [advance(Phase.FLEET, f"probes: {have} of {wanted} wanted (parked at {park_yards(obs, cfg)}, "
                                     f"{cfg.scout_probes} scouting)")]
    return [purchase(obs, progress, cfg, PROBE, wanted)]


def fleet(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    sold = {t for types in obs.yards.values() for t in types}
    for ship_type, count in cfg.extraction_fleet():
        if count > 0 and ship_type in sold and owned(obs, ship_type) < count:
            return [purchase(obs, progress, cfg, ship_type, count)]
    have = {t: owned(obs, t) for t, _ in cfg.extraction_fleet()}
    return [advance(Phase.EXTRACTION, f"extraction fleet bought: {have} (types not sold here: "
                                      f"{sorted({t for t, _ in cfg.extraction_fleet()} - sold)})")]


def extraction(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    if EXTRACTION_STARTED in progress.milestones or obs.of_kind("extraction"):
        return [Action("extraction", "the extraction runs", advance=Phase.GATE, milestone=EXTRACTION_STARTED)]
    entered = progress.milestones.get(Phase.EXTRACTION, obs.now)
    crew = extraction_crew(obs, cfg)
    if crew is None or (obs.now - entered).total_seconds() > cfg.extraction_wait:
        why = "no site to run" if crew is None else f"not started within {cfg.extraction_wait:.0f} s"
        return [Action("extraction", f"going on without extraction: {why}", advance=Phase.GATE,
                       milestone="extraction_skipped")]
    if any(site["mode"] == "MINE" for site in crew.params["sites"]) and obs.surveys < cfg.min_surveys:
        return [wait("extraction", f"waiting for surveys: {obs.surveys} of {cfg.min_surveys} cached")]
    busy = [s for s in crew.ships if s in obs.leased]
    if busy:
        return _free(obs, busy)
    since = progress.since("extraction", obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait("extraction", f"the extraction job declined {since:.0f} s ago; trying again")]
    return [Action("extraction", f"start the extraction: {crew.params}", AssignJob(
        ship=crew.first, job="extraction", params=crew.params), milestone=EXTRACTION_STARTED)]


def _free(obs: Observation, busy: list[str]) -> list[Action]:
    """The surveyor's survey tour ends once enough surveys are cached; other busy crew is waited for."""
    tours = [s for s in obs.of_kind("sequence") if getattr(s, "ship", None) in busy]
    if tours:
        return [Action(f"cancel:{s.actor_id}", f"enough surveys: end the survey tour of {s.ship}",
                       CancelActor(actor_id=s.actor_id)) for s in tours]
    return [wait("extraction", f"waiting for the crew to be free: {busy}")]


def gate(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    if obs.gate is None or obs.gate_complete:
        what = "no jump gate in the home system" if obs.gate is None else f"the gate {obs.gate} is complete"
        return [Action("gate", what, advance=Phase.EARN, milestone=GATE_COMPLETE if obs.gate else None)]
    if obs.of_kind("build_gate"):
        return [wait("gate", "BuildGate runs")]
    target = cfg.stores + cfg.transports + cfg.gate_buyers
    if SHUTTLE in {t for types in obs.yards.values() for t in types} and owned(obs, SHUTTLE) < target:
        return [purchase(obs, progress, cfg, SHUTTLE, target)]
    extracting = {ship for state in obs.of_kind("extraction") for ship in state.all_ships()}
    buyers = [s for s in obs.free(HAULERS) if s not in extracting][:max(1, cfg.gate_buyers)]
    if not buyers or obs.credits is None or obs.credits < cfg.gate_start_credits:
        return [wait("gate", f"gate: buyers {buyers}, credits {obs.credits} (start at {cfg.gate_start_credits})")]
    since = progress.since("gate", obs.now)
    if since is not None and since < cfg.gate_retry:
        return [wait("gate", f"BuildGate ended {since:.0f} s ago with the gate unfinished; retry later")]
    state = BuildGateState(system=obs.system, gate=obs.gate, buyers=buyers, borrow=0, credit_reserve=cfg.gate_reserve,
                           max_unit_price=cfg.gate_max_unit_price)
    return [start("gate", f"build the gate {obs.gate} with {buyers}, credits {obs.credits}, reserve "
                          f"{cfg.gate_reserve}, max unit price {cfg.gate_max_unit_price}", state)]


def earn(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    if obs.credits is not None and obs.credits >= cfg.target_credits:
        return [Action("done", f"credits {obs.credits} >= target {cfg.target_credits}", advance=Phase.DONE,
                       milestone=TARGET_REACHED)]
    return [wait("earn", f"earning: credits {obs.credits} of {cfg.target_credits}")]


PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.FLEET: fleet, Phase.EXTRACTION: extraction,
          Phase.GATE: gate, Phase.EARN: earn, Phase.DONE: lambda obs, progress, cfg: []}


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    return refresh_agent(obs, progress, cfg) + PHASES[phase](obs, progress, cfg)
