"""
Trading inside every system that has markets, the home one and the discovered ones, one trade pool a system.

Each tick: `look` reads the pools, the spare haulers and each system's best route (`trade-rate`, from the prices the
exploration's probes keep fresh); `pools` sizes each pool from its completed rounds and moves ships into and out of
it (size: `resize`, from current prices and measured rounds); `stale` releases members that sold nothing lately;
`acquire` gets ships for the systems that want more (idle haulers jumped in, several at once, else one bought where
price plus the way there is lowest, when `shuttle` allows); `takeover` keeps the budgets and ends what the startup
run left.
Submodules: `look`, `look_types`, `values`, `busy`, `paths`, `pools`, `resize`, `stale`, `demand`, `acquire`, `shuttle`,
`idle`, `depth`, `takeover`, `transports` (the running extraction's).
"""
from scripts.common.actions import Action
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.acquire import acquire
from scripts.expand.markets.demand import note_demand
from scripts.expand.markets.look import look_markets
from scripts.expand.markets.pools import manage, size_pools
from scripts.expand.markets.stale import release_idle, sellers
from scripts.expand.markets.takeover import keep_budgets, wind_down_feeds
from scripts.expand.markets.transports import look_extraction, transports
from scripts.expand.progress import ExpandProgress


async def trade(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """This tick's actions (at most one change per system; several idle ships may jump, one is bought)."""
    extraction = await look_extraction(hq, look, cfg)
    markets = await look_markets(hq, look, progress, cfg, extraction.worth())
    sold = await sellers(hq, look.now, cfg.idle_seconds)
    await keep_budgets(hq, markets)
    size_pools(markets, progress, cfg)
    stale = release_idle(markets, progress, cfg, sold)
    note_demand(markets, progress, cfg, sold)  # before any ship jumps away
    ships = await acquire(hq, markets, progress, cfg)  # first: a ship jumping away is no longer spare here
    actions = await wind_down_feeds(hq) + stale + manage(markets, progress, cfg)
    return actions + transports(extraction, markets, progress, cfg) + ships


__all__ = ["trade"]
