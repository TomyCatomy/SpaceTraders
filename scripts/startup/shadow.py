"""Log only: the effect checks, and what the gate planner would choose. Neither ever issues a command, and a failure
here is logged and passed over: it must not stop the run."""
import logging
from datetime import timedelta
from typing import Any

from scripts.startup.api import HqClient
from scripts.startup.checks import check
from scripts.startup.checks.reads import check_reads
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.plan import pick_maker
from scripts.startup.planner import LeaderRule, Plan, Settings, Situation, choose
from scripts.startup.progress import Progress
from scripts.startup.rates import Rates
from scripts.startup.rates.feed import feed_rates
from scripts.startup.rates.market import market_rate
from scripts.startup.rates.trade import trade_rate

log = logging.getLogger("startup")


async def shadow(obs: Observation, progress: Progress, cfg: StartupConfig,
                 operations: Any, hq: HqClient) -> list[tuple[str, str]]:
    """The (key, text) lines to log now: each finding when it first holds, the planner's view every `data_every`."""
    lines: list[tuple[str, str]] = []
    try:
        lines += _findings(obs, progress, await check_reads(hq, obs), cfg, operations)
    except Exception:  # report only: never the reason a run stops
        log.exception("shadow: _findings failed")
    try:
        lines += await _planned(obs, progress, cfg, hq)
    except Exception:
        log.exception("shadow: _planned failed")
    return lines


def _findings(obs, progress, reader, cfg, operations) -> list[tuple[str, str]]:
    found = check(obs, progress, reader, cfg, progress.checks, operations=operations())
    new = [(f"check:{f.key}", f.text) for f in found if f.key not in progress.findings]
    progress.findings = [f.key for f in found]
    return new


async def _planned(obs, progress, cfg, hq) -> list[tuple[str, str]]:
    last = progress.planned_at
    if progress.plan is None or not obs.gate_needs or obs.credits is None:
        return []
    if last is not None and obs.now - last < timedelta(seconds=cfg.data_every):
        return []
    progress.planned_at = obs.now
    return [("planner", describe(choose(await situation(obs, progress, hq, cfg))))]


async def situation(obs: Observation, progress: Progress, hq: HqClient, cfg: StartupConfig) -> Situation:
    pool = len(obs.pool_members())
    markets = {}
    for good in obs.gate_needs:
        maker = pick_maker(obs.makers.get(good, []))
        if maker is not None and good in obs.resting:
            rate = await market_rate(hq, good, maker.market, obs.resting[good], obs.now)
            markets |= {} if rate is None else {good: rate}
    rates = Rates(markets, await trade_rate(hq, pool, obs.now, members=obs.pool_members()),
                  await feed_rates(hq, progress.plan, obs.now, makers=obs.chain_makers))
    rule = Settings(LeaderRule(cfg.gate_surplus_multiple, cfg.gate_surplus_ahead), cfg.gate_surplus_buyers,
                    max(0, (progress.pool_size or cfg.trade_ships) - pool), max(0, cfg.feed_haulers - len(obs.feeders)))
    return Situation(obs.gate_needs, obs.credits, cfg.gate_surplus, rates, pool, max(0, pool - cfg.trade_ships),
                     len(obs.feeders), rule)


def describe(plan: Plan) -> str:
    def one(settings: Settings, hours: float | None, spend: int, why: str) -> str:
        caps = settings.ceilings
        caps = f"{caps.lead}/{caps.other}" if isinstance(caps, LeaderRule) else str(caps)
        when = f"no estimate ({why or 'unknown'})" if hours is None else f"{hours:.1f} h"
        return (f"ceilings {caps}, {settings.buyers} buyers, +{settings.traders} traders, "
                f"+{settings.shuttles} shuttles: {when}, spends {spend}")

    best, now = plan.forecast, plan.current_forecast
    return (f"would pick {one(plan.settings, best.hours, best.spend, best.note)} | current rule "
            f"{one(plan.current, now.hours, now.spend, now.note)}")
