"""The extraction steps: plain, or with the best cached survey."""
from typing import Any

from actors.mining.state import SURVEY_MARGIN, MineGoodState, MinePhase, _cooldown_end, _next, _reader
from actors.supply import see_cargo
from client.errors import SURVEY_UNUSABLE_CODES, SURVEY_WRONG_WAYPOINT, error_code
from runtime.actor import Outcome, StepContext
from runtime.cache.views import SurveyView
from runtime.writeback import note_response


async def extract(s: MineGoodState, ctx: StepContext) -> Outcome:
    """Wait out the cooldown, then choose how to extract: with the best valid cached survey for the good, if any."""
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return MinePhase.EXTRACT
    reader = _reader(ctx)
    best = None if reader is None else reader.best_survey(s.at, s.good, now + SURVEY_MARGIN)
    s.survey_signature = None if best is None else best.signature
    return MinePhase.EXTRACT_PLAIN if best is None else MinePhase.EXTRACT_SURVEY


def _extracted(s: MineGoodState, ctx: StepContext, result: Any) -> Outcome:
    note_response(ctx, s.ship, result)
    got = result.extraction.yield_
    see_cargo(s, result.cargo)
    s.cooldown_until = _cooldown_end(result.cooldown, ctx.clock.now())
    s.extractions += 1
    if got.symbol == s.good:
        s.extracted += got.units
    s.last_yield = f"{got.units} {got.symbol}" + (f" (survey {s.survey_signature})" if s.survey_signature else "")
    s.survey_signature = None
    return _next(s, ctx)


async def extract_plain(s: MineGoodState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.extract(s.ship)
    return _extracted(s, ctx, result)


async def extract_survey(s: MineGoodState, ctx: StepContext) -> Outcome:
    view = _chosen_survey(s, ctx)
    if view is None:
        return MinePhase.EXTRACT  # gone from the cache meanwhile: choose again
    try:
        result = await ctx.api.fleet.extract_with_survey(s.ship, view.survey)
    except Exception as error:
        if error_code(error) not in SURVEY_UNUSABLE_CODES | {SURVEY_WRONG_WAYPOINT}:
            raise
        _drop_survey(s, ctx)
        return MinePhase.EXTRACT  # the next best survey, or none
    return _extracted(s, ctx, result)


def _chosen_survey(s: MineGoodState, ctx: StepContext) -> SurveyView | None:
    """The chosen survey, if the cache still has it and it is still valid."""
    reader = _reader(ctx)
    view = None if reader is None or s.survey_signature is None else reader.survey(s.survey_signature)
    return None if view is None or view.expiration <= ctx.clock.now() else view


def _drop_survey(s: MineGoodState, ctx: StepContext) -> None:
    """The server refused the survey (exhausted, expired, elsewhere): forget it, here and in the cache."""
    drop = getattr(ctx.cache, "drop_survey", None)
    if drop is not None:
        drop(s.survey_signature)
    s.surveys_dropped += 1
    s.survey_signature = None
