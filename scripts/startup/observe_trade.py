"""The reads behind TRADE and the command ship's choice: cargo ship options, measured rates, contract margin."""
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from actors.prospect.opportunities import trade_prospects
from actors.prospect.score import ShipSpec
from scripts.startup import cargo, contract_window, income
from scripts.startup.config import StartupConfig
from scripts.startup.progress import Phase
from scripts.startup.snapshot import Snapshot

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_trade(obs: "Observation", snap: Snapshot, reader: Any, cfg: StartupConfig, phase: Phase,
                  live: list) -> None:
    """Fill `obs.cargo` (in TRADE, and later while the trade pool is short: the refill's type and price) and
    `obs.income` (the measured rates, the planner's quote, a margin)."""
    short = obs.trade_pool() is not None and len(obs.pool_members()) < cfg.trade_ships
    if cfg.trade_ships > 0 and (phase is Phase.TRADE or (short and phase is not Phase.DONE)):
        obs.cargo = cargo.read_options(reader, obs.system, obs.now, cfg, live)
    pool = obs.trade_pool()
    since = obs.now - timedelta(seconds=cfg.choice_window)
    obs.income = income.Income(trade_rate=None if pool is None else income.trade_rate(snap.trades, pool.actor_id,
                                                                                   obs.now, cfg),
                               trade_quote=_quote(obs, snap, reader, live), margin=_margin(obs, snap))
    obs.income.contract_rate, obs.income.contract_at = income.contract_rate(
        [e for e in snap.contract_entries if e.at >= since], obs.now, cfg)
    obs.income.contract_window = contract_window.window_of(snap.outcomes, obs.now, cfg)


def _quote(obs: "Observation", snap: Snapshot, reader: Any, live: list) -> float | None:
    """The best route per hour the cache knows for the command ship's hold, speed and tank; None without a ship."""
    symbol = obs.command_ship()
    if symbol not in snap.speeds or symbol not in obs.ships:
        return None
    info = obs.ships[symbol]
    spec = ShipSpec(speed=snap.speeds[symbol], cargo=info.cargo_capacity, fuel_capacity=info.fuel_capacity)
    routes = trade_prospects(reader, obs.now, spec, system=obs.system, max_age=cargo.PRICE_AGE, kind="intra", links=[],
                             running=live)
    return routes[0].credits_per_hour if routes else 0.0


def _margin(obs: "Observation", snap: Snapshot) -> int | None:
    """What a contract would leave: the running plan's `expected_margin`, else the best cached open offer's."""
    plans = [p.expected_margin for p in obs.of_kind("contract_plan") if p.expected_margin is not None]
    if plans:
        return plans[0]
    offers = [m for c in snap.contracts if (m := income.offer_margin(c, snap, obs.system)) is not None
              and not c.accepted and not c.fulfilled]
    return max(offers, default=None)
