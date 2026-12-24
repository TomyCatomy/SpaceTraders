"""`observe`: fill an `Observation` from HQ's answers (`snapshot.py`), the computed views among them."""
import logging

from scripts.startup import trade_budget
from scripts.startup.api import DispatcherView, HqUnavailable
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import SURVEYORS
from scripts.startup.fuel_budget import keep_fuel_budget
from scripts.startup.observe import Observation
from scripts.startup.observe_freeze import observe_freeze
from scripts.startup.observe_gate import observe_gate, observe_site
from scripts.startup.observe_next import observe_next
from scripts.startup.observe_plan import observe_plan
from scripts.startup.observe_survey import observe_survey
from scripts.startup.observe_trade import observe_trade
from scripts.startup.observe_yards import observe_yards
from scripts.startup.progress import Phase
from scripts.startup.runtime import StartupRuntime
from scripts.startup.sites import crews_of, site_views
from scripts.startup.snapshot import Snapshot, take_snapshot

SNAPSHOT_TRIES = 3
log = logging.getLogger("startup")


async def observe(rt: StartupRuntime, cfg: StartupConfig | None = None, phase: Phase | None = None,
                  feeders=()) -> Observation | None:
    """What the controller sees; with `cfg` and a `phase` from TRADE on also the income and cargo views.
    None: HQ did not answer."""
    try:
        for _ in range(SNAPSHOT_TRIES):  # an actor started or ended meanwhile: the answers may disagree
            snap = await take_snapshot(rt.hq, cfg, phase, rt.clock.now())
            if _ids(snap.view) == _ids(await rt.hq.observation()):
                break
        return await _build(rt, snap, cfg, phase, feeders)
    except HqUnavailable as error:
        log.warning("no look this tick: %s", error)
        return None


def _ids(view: DispatcherView) -> list[str]:
    """The running top-level actors."""
    return [a.actor_id for a in view.actors]


async def _build(rt: StartupRuntime, snap: Snapshot, cfg: StartupConfig | None, phase: Phase | None,
                 feeders) -> Observation:
    now, view = rt.clock.now(), snap.view
    obs = Observation(now=now, feeders=set(feeders), ships={s.symbol: s for s in view.ships}, running=view.actors,
                      policy=view.policy, operations={op["id"]: op for op in view.operations}, history=view.history,
                      incoming=view.incoming, leased=set(view.leased), held=set(view.held), scanned_at=view.scanned_at,
                      refused_surveys=list(view.refused.get("survey_sites", [])))
    agent = snap.agent
    if agent is None:
        return obs
    obs.credits, obs.agent_at, obs.hq = agent.agent.credits, agent.fetched_at, agent.agent.headquarters
    obs.system = obs.hq.rsplit("-", 1)[0]
    obs.waypoints = snap.waypoints
    obs.feed_sales, obs.bought_at = snap.feed_sales, snap.bought_at
    observe_yards(obs, snap)
    observe_site(obs, snap)
    if cfg is not None:
        obs.scouting = await rt.hq.scout_plan(obs.system, cfg.scout_refresh, cfg.scout_probes, cfg.scout_probes_max)
    obs.surveys = len(snap.surveys)
    obs.freeze = observe_freeze(snap, cfg) if cfg is not None else None
    if cfg is not None and phase is not None and phase.at_least(Phase.TRADE):
        await observe_trade(obs, snap, rt.hq, cfg, phase)
    if cfg is not None and phase is not None and phase.at_least(Phase.FLEET):
        await observe_survey(obs, rt.hq, cfg)
    if cfg is not None and phase is not None and phase.at_least(Phase.PLAN) and obs.gate_complete is not True:
        observe_gate(obs, snap)
        observe_plan(obs, snap)
    if cfg is not None and cfg.next_hooks and phase is Phase.EARN:
        observe_next(obs, snap)
    if cfg is not None and phase in (Phase.EXTRACTION, Phase.GATE, Phase.EARN):
        classes = obs.classes()
        obs.sites = await site_views(rt.hq, obs.system, cfg, crews_of(classes, cfg), classes.get(SURVEYORS, []))
    if cfg is not None:  # before the room is read: what it holds is no ship's
        await keep_fuel_budget(rt.hq, cfg.fuel_budget)
    obs.ship_room = await trade_budget.ship_room(rt.hq, obs, cfg)
    return obs
