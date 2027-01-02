"""The reads behind TRADE and the command ship's choice: cargo ship options, measured rates, contract margin."""
from datetime import timedelta
from typing import TYPE_CHECKING

from scripts.common.api import HqClient
from scripts.common.command import window_of
from scripts.common.earning import haul, sizing
from scripts.startup import cargo, income
from scripts.startup.config import SHUTTLE, StartupConfig
from scripts.startup.progress import Phase
from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


async def observe_trade(obs: "Observation", snap: Snapshot, hq: HqClient, cfg: StartupConfig,
                        phase: Phase) -> None:
    """Fill `obs.cargo` (in TRADE, and later while the trade pool is short: the refill's type and price) and
    `obs.income` (the measured rates, the planner's quote, a margin)."""
    pooled = obs.trade_pool() is not None
    if cfg.trade_ships > 0 and (phase is Phase.TRADE or (pooled and phase is not Phase.DONE)):
        obs.cargo = await cargo.read_options(hq, obs.system, cfg)
    pool = obs.trade_pool()
    since = obs.now - timedelta(seconds=cfg.choice_window)
    rounds = [] if pool is None else await _rounds(obs, hq, cfg, pool.actor_id)
    if pool is not None:
        obs.haul = next((haul.measure(snap.extraction_entries, op, obs.ships, obs.now, cfg,
                                      cfg.cargo_estimates[SHUTTLE])
                         for op in obs.of_kind("extraction")), None)
        obs.sizing = sizing.measure(rounds, obs.now, len(pool.ships), cfg, 0.0 if obs.haul is None else obs.haul.add())
    obs.income = income.Income(trade_rate=income.trade_rate(rounds, obs.now, cfg),
                               trade_quote=await _quote(obs, snap, hq), margin=_margin(obs, snap))
    obs.income.contract_rate, obs.income.contract_at = income.contract_rate(
        [e for e in snap.contract_entries if e.at >= since], obs.now, cfg)
    obs.income.contract_window = window_of(snap.outcomes, obs.now, cfg)


async def _rounds(obs: "Observation", hq: HqClient, cfg: StartupConfig, pool: str) -> list:
    """The pool's rounds reaching into the longer of the two windows (an hour before it for those still under way)."""
    since = obs.now - timedelta(seconds=max(cfg.choice_window, cfg.size_window) + 3600)
    return await hq.trade_rounds(pool, since)


async def _quote(obs: "Observation", snap: Snapshot, hq: HqClient) -> float | None:
    """The best route per hour HQ knows for the command ship's hold, speed and tank; None without a ship."""
    symbol = obs.command_ship()
    if symbol not in snap.speeds or symbol not in obs.ships:
        return None
    info = obs.ships[symbol]
    return await hq.trade_rate(obs.system, snap.speeds[symbol], info.cargo_capacity, info.fuel_capacity,
                               cargo.PRICE_AGE.total_seconds())


def _margin(obs: "Observation", snap: Snapshot) -> int | None:
    """What a contract would leave: the running plan's `expected_margin`, else the best cached open offer's."""
    plans = [p.expected_margin for p in obs.of_kind("contract_plan") if p.expected_margin is not None]
    if plans:
        return plans[0]
    offers = [m for c in snap.contracts if (m := income.offer_margin(c, snap, obs.system)) is not None
              and not c.accepted and not c.fulfilled]
    return max(offers, default=None)
