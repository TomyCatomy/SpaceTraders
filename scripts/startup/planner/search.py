"""The candidate grid and the choice among its forecasts."""
import itertools

from scripts.startup.planner.assumptions import HORIZON
from scripts.startup.planner.model import Forecast, LeaderRule, Plan, Settings, Situation
from scripts.startup.planner.sim import forecast, missing_markets

CEILINGS = (1.5, 2.0, 2.5, 3.0, 4.0)
BUYERS = (2, 4, 6)
TRADERS = (0, 2, 4, 6)
SHUTTLES = (0, 2, 4)
LEAD, OTHER, RULE_BUYERS, RULE_TRADERS, RULE_SHUTTLES = 3.0, 1.75, 4, 2, 4  # `PlanSettings` today


def current_rule(at: Situation) -> Settings:
    """Today's rule, less the ships it has already bought."""
    if at.rule is not None:
        return at.rule
    return Settings(LeaderRule(LEAD, OTHER), RULE_BUYERS, max(0, RULE_TRADERS - at.owned_traders),
                    max(0, RULE_SHUTTLES - at.owned_shuttles))


def _cautious(at: Situation) -> Settings:
    """Without a market rate nothing can be compared: the lower ceiling and no new ships."""
    return Settings({g: OTHER for g, n in at.needs.items() if n > 0}, RULE_BUYERS, 0, 0)


def _candidates(at: Situation):
    """Cheapest first, so a tie keeps the cheaper one. Ships whose effect was never measured are not bought."""
    goods = [g for g, n in at.needs.items() if n > 0]
    traders = TRADERS if at.rates.trade and at.rates.trade.per_ship_hour > 0 else (0,)
    helps = any(g in at.rates.feeding and at.rates.feeding[g].recovery_gain > 0 for g in goods)
    shuttles = SHUTTLES if helps else (0,)
    # past two materials the full product grows too fast: one ceiling for all
    ceilings = (itertools.product(CEILINGS, repeat=len(goods)) if len(goods) <= 2
                else ((c,) * len(goods) for c in CEILINGS))
    for marks, buyers, extra, feed in itertools.product(list(ceilings), BUYERS, traders, shuttles):
        yield Settings(dict(zip(goods, marks)), buyers, extra, feed)


def _score(result: Forecast) -> tuple:
    if result.hours is None:
        return (1, result.left, result.spend)
    return (0, result.hours, result.spend)


def choose(at: Situation) -> Plan:
    """The setting that completes the gate soonest (then cheapest), next to the current rule's forecast."""
    rule = current_rule(at)
    as_is = forecast(at, rule)
    if missing_markets(at):
        cautious = _cautious(at)
        return Plan(cautious, forecast(at, cautious), rule, as_is)
    best, result = rule, as_is
    for settings in _candidates(at):
        # nothing slower than the best so far can win, so stop simulating there
        found = forecast(at, settings, HORIZON if result.hours is None else result.hours)
        if _score(found) < _score(result):
            best, result = settings, found
    return Plan(best, result, rule, as_is)
