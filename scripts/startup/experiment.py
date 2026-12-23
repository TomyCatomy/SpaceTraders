"""
The feeding test, once per run: does feeding a gate material's maker speed its price recovery? With surplus buying on
and feeds running for the material with the most units left, no new feed is started for its maker until
`feed_test_seconds` after the running ones ended. Then the recovery rate of the material's price there is compared
with the rate while fed, both read only from stretches without our purchases (rates/market_fit.py). If the feeds have
not ended after twice that time, or the gate completes, the test ends with what it has.
"""
import logging
from datetime import datetime, timedelta

from scripts.startup.api import HqClient, HqUnavailable
from scripts.startup.config import StartupConfig
from scripts.startup.experiment_record import FeedTest
from scripts.startup.gate_caps import surplus
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress
from scripts.startup.rates.feed import FEED_KIND
from scripts.startup.rates.market import seen_between
from scripts.startup.rates.market_fit import recovery_rate

log = logging.getLogger("startup")
KEY = "feed_test"


def held_market(progress: Progress, cfg: StartupConfig) -> str | None:
    """The maker no feed may be started for now."""
    test = progress.feed_test
    return test.market if test is not None and test.ended is None and cfg.feed_test_seconds > 0 else None


async def feed_test(obs: Observation, progress: Progress, hq: HqClient, cfg: StartupConfig) -> list[tuple[str, str]]:
    """Start or advance the test; the (key, text) decisions to log."""
    if cfg.feed_test_seconds <= 0:
        return []
    try:
        if progress.feed_test is None:
            return await _start(obs, progress, hq, cfg)
        return [] if progress.feed_test.ended is not None else await _advance(obs, progress.feed_test, hq, cfg)
    except HqUnavailable as error:  # asked again next tick
        log.warning("feed test: %s", error)
        return []


async def _start(obs: Observation, progress: Progress, hq: HqClient, cfg: StartupConfig) -> list[tuple[str, str]]:
    if progress.plan is None or not obs.gate_needs or obs.gate_complete or not surplus(obs, cfg):
        return []
    open_ = [m for m in progress.plan.materials if m.maker and obs.gate_needs.get(m.good, 0) > 0]
    material = max(open_, key=lambda m: obs.gate_needs[m.good], default=None)
    if material is None or material.good not in obs.resting or not _feeding(obs, material.maker.market):
        return []
    market, inputs = material.maker.market, [i.good for i in material.inputs]
    sold = await hq.ledger_groups("good", actor_kind=FEED_KIND, waypoint=market, kind="SELL")
    since = min((g.first_at for g in sold if g.keys["good"] in inputs), default=None)
    if since is None or (obs.now - since).total_seconds() < cfg.feed_test_seconds:
        return []
    progress.feed_test = FeedTest(good=material.good, market=market, inputs=inputs, fed_since=since,
                                  resting=obs.resting[material.good], started=obs.now)
    return [(KEY, f"feed test: no new feeds to {market}, the maker of {material.good} "
                  f"({obs.gate_needs[material.good]} still needed), until {cfg.feed_test_seconds / 3600:.1f} h after "
                  "the running ones end")]


async def _advance(obs: Observation, test: FeedTest, hq: HqClient, cfg: StartupConfig) -> list[tuple[str, str]]:
    seconds = timedelta(seconds=cfg.feed_test_seconds)
    if test.quiet is None and not _feeding(obs, test.market) and not _buying(obs, test.inputs):
        test.quiet = obs.now
    over = obs.now - test.quiet >= seconds if test.quiet else obs.now - test.started >= 2 * seconds
    if not over and not obs.gate_complete:
        return []
    try:
        text = await _compare(test, obs.now, hq)
    except HqUnavailable:
        raise
    except Exception:  # report only: never the reason a run stops
        log.exception("feed test: comparison failed")
        text = "the comparison failed"
    test.ended = obs.now
    return [(KEY, f"feed test ended, feeding {test.market} resumes: {text}")]


def _feeding(obs: Observation, market: str) -> bool:
    return any(s.market == market for s in obs.of_kind("supply_plan"))


def _buying(obs: Observation, inputs: list[str]) -> bool:
    """A feed of one of these goods still waits for its ship."""
    labels = {f"startup:feed:{good}" for good in inputs}
    return any(labels & set(o.get("labels") or []) for o in obs.pending("supply_market"))


async def _compare(test: FeedTest, ended: datetime, hq: HqClient) -> str:
    if test.quiet is None:
        return f"too little data: the feeds of {test.good}'s maker never ended, so nothing was measured"
    pause = await _recovery(test, hq, test.quiet, ended)
    fed = await _recovery(test, hq, test.fed_since, test.started)
    sales = await hq.ledger(actor_kind=FEED_KIND, waypoint=test.market, kind="SELL")
    late = sum(1 for e in sales if e.good in test.inputs and test.quiet < e.at <= ended)
    hours = (ended - test.quiet).total_seconds() / 3600
    verdict = "too little data to compare; " if pause[0] is None or fed[0] is None else ""
    return (f"{verdict}{test.good} price recovery at {test.market} while our purchases paused: "
            f"unfed ({hours:.1f} h, {late} late deliveries) {_text(pause)}, fed {_text(fed)}")


async def _recovery(test: FeedTest, hq: HqClient, since: datetime,
                    until: datetime) -> tuple[float | None, int, float]:
    return recovery_rate(await seen_between(hq, test.good, test.market, since, until), test.resting)


def _text(measured: tuple[float | None, int, float]) -> str:
    rate, samples, hours = measured
    shown = "not measurable" if rate is None else f"{rate:.2f}/h"
    return f"{shown} ({samples} idle stretches, {hours:.1f} h)"
