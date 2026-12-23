"""`observe`: fill an `Observation` from HQ's answers (`snapshot.py`), plus, until they move there too, the running
actors' states and what is still computed on the cache
here (ledger and price history)."""
import logging

from scripts.startup import trade_budget
from scripts.startup.api import HqUnavailable
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import SURVEYORS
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
        for _ in range(SNAPSHOT_TRIES):  # an actor started or ended meanwhile: the answers may disagree with `running`
            snap = await take_snapshot(rt.hq, cfg, phase)
            if snap.view.running == [s.actor_id for s in _running(rt)]:
                break
        return await _build(rt, snap, cfg, phase, feeders)
    except HqUnavailable as error:
        log.warning("no look this tick: %s", error)
        return None


def _running(rt: StartupRuntime) -> list:
    """The running top-level actors' states, live."""
    return [s for s in rt.supervisor.running() if s.parent_id is None]


async def _build(rt: StartupRuntime, snap: Snapshot, cfg: StartupConfig | None, phase: Phase | None,
           feeders) -> Observation:
    reader, now, view = rt.cache.reader, rt.clock.now(), snap.view
    obs = Observation(now=now, feeders=set(feeders), ships={s.symbol: s for s in view.ships}, running=_running(rt),
                      policy=view.policy, operations={op["id"]: op for op in view.operations}, history=view.history,
                      incoming=view.incoming, leased=set(view.leased), scanned_at=view.scanned_at,
                      refused_surveys=list(view.refused.get("survey_sites", [])))
    agent = snap.agent
    if agent is None:
        return obs
    obs.credits, obs.agent_at, obs.hq = agent.agent.credits, agent.fetched_at, agent.agent.headquarters
    obs.system = obs.hq.rsplit("-", 1)[0]
    obs.waypoints = snap.waypoints
    observe_yards(obs, snap)
    observe_site(obs, snap)
    obs.surveys = len(snap.surveys)
    obs.freeze = observe_freeze(obs, reader, cfg) if cfg is not None else None
    if cfg is not None and phase is not None and phase.at_least(Phase.TRADE):
        await observe_trade(obs, snap, rt.hq, reader, cfg, phase)
    if cfg is not None and phase is not None and phase.at_least(Phase.FLEET):
        await observe_survey(obs, rt.hq, cfg)
    if cfg is not None and phase is not None and phase.at_least(Phase.PLAN) and obs.gate_complete is not True:
        observe_gate(obs, snap, reader, cfg)
        observe_plan(obs, snap)
    if cfg is not None and cfg.next_hooks and phase is Phase.EARN:
        observe_next(obs, snap)
    if cfg is not None and phase in (Phase.EXTRACTION, Phase.GATE, Phase.EARN):
        classes = obs.classes()
        obs.sites = await site_views(rt.hq, obs.system, cfg, crews_of(classes, cfg), classes.get(SURVEYORS, []))
    obs.ship_room = await trade_budget.ship_room(rt.hq, obs, cfg)
    return obs
