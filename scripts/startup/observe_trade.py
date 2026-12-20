"""The reads behind TRADE and the command ship's choice: cargo ship options, measured rates, contract margin."""
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from actors.prospect.opportunities import trade_prospects
from actors.prospect.score import ShipSpec
from scripts.startup import cargo, contract_window, income
from scripts.startup.config import StartupConfig
from scripts.startup.progress import Phase

if TYPE_CHECKING:
    from scripts.startup.observe import Observation


def observe_trade(obs: "Observation", reader: Any, cfg: StartupConfig, phase: Phase) -> None:
    """Fill `obs.cargo` (in TRADE, and later while the trade pool is short: the refill's type and price) and
    `obs.income` (the measured rates, the planner's quote, a margin)."""
    short = obs.trade_pool() is not None and len(obs.pool_members()) < cfg.trade_ships
    if cfg.trade_ships > 0 and (phase is Phase.TRADE or (short and phase is not Phase.DONE)):
        obs.cargo = cargo.read_options(reader, obs.system, obs.now, cfg, obs.running)
    entries = reader.ledger(obs.now - timedelta(seconds=cfg.choice_window), limit=None)
    pool = obs.trade_pool()
    obs.income = income.Income(trade_rate=None if pool is None else income.trade_rate(entries, pool.actor_id, obs.now,
                                                                                   cfg),
                               trade_quote=_quote(obs, reader), margin=_margin(obs, reader))
    obs.income.contract_rate, obs.income.contract_at = income.contract_rate(entries, obs.now, cfg)
    obs.income.contract_window = contract_window.read_window(reader, obs.now, cfg)


def _quote(obs: "Observation", reader: Any) -> float | None:
    """The best route per hour the cache knows for the command ship's hold, speed and tank; None without a ship."""
    symbol = obs.command_ship()
    cached = reader.ship(symbol) if symbol else None
    if cached is None or symbol not in obs.ships:
        return None
    info = obs.ships[symbol]
    spec = ShipSpec(speed=cached.value.engine.speed, cargo=info.cargo_capacity, fuel_capacity=info.fuel_capacity)
    routes = trade_prospects(reader, obs.now, spec, system=obs.system, max_age=cargo.PRICE_AGE, kind="intra", links=[],
                             running=obs.running)
    return routes[0].credits_per_hour if routes else 0.0


def _margin(obs: "Observation", reader: Any) -> int | None:
    """What a contract would leave: the running plan's `expected_margin`, else the best cached open offer's."""
    plans = [p.expected_margin for p in obs.of_kind("contract_plan") if p.expected_margin is not None]
    if plans:
        return plans[0]
    offers = [m for c in reader.contracts() if (m := income.offer_margin(c.value, reader, obs.system)) is not None
              and not c.value.accepted and not c.value.fulfilled]
    return max(offers, default=None)
