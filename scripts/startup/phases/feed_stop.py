"""Feeding stops for a gate material once what is left of it is not worth it (feed_needs.py): its whole upstream
chain, not the shared inputs."""
from scripts.startup.actions import Action
from scripts.startup.api import AddMembers, SetExtractionSale, StopOperation, UpdateOperation
from scripts.startup.config import StartupConfig
from scripts.startup.feed_needs import feed_needs
from scripts.startup.feeders import FEED_LABEL
from scripts.startup.observe import Observation
from scripts.startup.phases.traders import wanted_back
from scripts.startup.plan import chain_goods, feed_targets, wanted_goods
from scripts.startup.progress import Phase, Progress

STOPPING = (Phase.EXTRACTION, Phase.GATE, Phase.EARN)


def wind_down(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    Once a plan material is delivered or nearly so (or the gate complete): running feeds no unfinished material needs
    buy no more and sell what is aboard (`wind_down`), pending ones are stopped, the mining sites stop keeping their
    goods, and feeders beyond the feeds left go to the trade pool. `feed.py` itself starts none for a finished material.
    """
    needs = {} if obs.gate_complete else feed_needs(obs, progress, cfg)
    if phase not in STOPPING or progress.plan is None or needs is None:
        return []
    if not obs.gate_complete and (obs.chain is None or all(needs.get(m.good, 0) for m in progress.plan.materials)):
        return []
    targets = [] if obs.gate_complete else feed_targets(progress.plan, obs.chain, obs.chain_makers, needs)
    needed = {(t.market, t.good) for t in targets} | _made(obs, [good for good, units in needs.items() if units > 0])
    return (_stop_feeds(obs, needed) + _release_sites(obs, progress, needs)
            + _release_feeders(obs, progress, len(targets)))


def _made(obs: Observation, open_: list[str]) -> set[tuple[str, str]]:
    """(market, input) for every exporter of a good on an unfinished material's chain: a maker that changed since
    the feed started still counts."""
    if obs.chain is None:
        return set()
    return {(maker.market, item) for good in chain_goods(obs.chain, open_) if good in obs.chain.exportToImportMap
            for maker in obs.chain_makers.get(good, []) for item in obs.chain.inputs(good)}


def _stop_feeds(obs: Observation, needed: set[tuple[str, str]]) -> list[Action]:
    actions = []
    for run in obs.of_kind("supply_plan"):
        labels = obs.operations.get(run.actor_id, {}).get("labels") or []
        fed = any(x.startswith(FEED_LABEL) for x in labels)
        if fed and not run.wind_down and (run.market, run.good) not in needed:
            actions.append(Action(f"feed:stop:{run.actor_id}", f"stop feeding {run.good} to {run.market}: its gate "
                                  "material needs no more feeding (what is aboard is sold)",
                                  UpdateOperation(operation_id=run.actor_id, params={"wind_down": True})))
    goods = {good for _, good in needed}
    for op in obs.pending("supply_market"):
        fed = [x.removeprefix(FEED_LABEL) for x in op.get("labels") or [] if x.startswith(FEED_LABEL)]
        if fed and fed[0] not in goods:
            actions.append(Action(f"feed:stop:{op['id']}", f"drop the pending feed of {fed[0]}: its gate material is "
                                  "delivered", StopOperation(operation_id=op["id"])))
    return actions


def _release_sites(obs: Observation, progress: Progress, needs: dict[str, int]) -> list[Action]:
    """Goods kept only for finished materials are sold again (kept, they would stay in the extractors' holds)."""
    every = wanted_goods(progress.plan, obs.chain)
    done = set(every) - set(wanted_goods(progress.plan, obs.chain, needs))
    actions = []
    for op in obs.of_kind("extraction"):
        for site in op.sites:
            stale = sorted(g for g in done if site.goods.get(g) == "keep" or g in site.prefer_goods)
            if not stale:
                continue
            order = SetExtractionSale(actor_id=op.actor_id, site=site.waypoint, goods={g: None for g in stale},
                                      prefer_goods=[g for g in site.prefer_goods if g not in done])
            actions.append(Action(f"feed:unkeep:{site.waypoint}", f"stop keeping {stale} at {site.waypoint}: their "
                                  "gate material is delivered", order))
    return actions


def _release_feeders(obs: Observation, progress: Progress, feeds: int) -> list[Action]:
    """Free feeders beyond the feeds left go to the trade pool; borrowed ones are `feed_crew.give_back`'s while the
    gate is unfinished."""
    pool = obs.trade_pool()
    excess = len(progress.feeders) - feeds
    if pool is None or excess <= 0:
        return []
    kept = set() if obs.gate_complete else set(progress.borrowed_feeders)
    free = [s for s in progress.feeders if s in obs.ships and s not in obs.leased and s not in kept]
    return [Action(f"feeders:release:{ship}", f"{ship} goes to the trade pool: no feed is left for it",
                   AddMembers(operation_id=pool.actor_id, ships=[ship]), returned=ship)
            for ship in wanted_back(obs, progress, free[:excess])]
