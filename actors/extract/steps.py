"""ExtractCargo's extraction steps: wait out the cooldown, then mine (plain or with a survey) or siphon."""
from typing import Any

from actors.extract.state import SIPHON, SURVEY_MARGIN, ExtractCargoState, ExtractPhase, _next, cooldown_end
from actors.extract.value import best_by_value
from actors.holdroom import max_recent, recent_yields
from actors.supply import see_cargo
from client.errors import SURVEY_UNUSABLE_CODES, SURVEY_WRONG_WAYPOINT, error_code
from runtime.actor import Outcome, StepContext
from runtime.writeback import note_response


def _reader(ctx: StepContext) -> Any:
    reader = getattr(ctx.cache, "reader", None)
    return reader if reader is not None and hasattr(reader, "surveys") else None


async def extract(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    """Wait out the cooldown, then choose: siphon, or mine with the valid cached survey worth most, if any."""
    now = ctx.clock.now()
    if s.cooldown_until is not None and s.cooldown_until > now:
        s.busy_until = s.cooldown_until
        return ExtractPhase.EXTRACT
    if s.mode == SIPHON:
        return ExtractPhase.SIPHON
    reader = _reader(ctx)
    best = None if reader is None else best_by_value(reader.surveys(waypoint=s.at, valid_at=now + SURVEY_MARGIN),
                                                     s.kept_values())
    s.survey_signature = None if best is None else best.signature
    return ExtractPhase.EXTRACT_PLAIN if best is None else ExtractPhase.EXTRACT_SURVEY


def _extracted(s: ExtractCargoState, ctx: StepContext, result: Any) -> Outcome:
    note_response(ctx, s.ship, result)
    got = result.extraction.yield_
    see_cargo(s, result.cargo)
    s.cooldown_until = cooldown_end(result.cooldown, ctx.clock.now())
    s.first_extract_at = s.first_extract_at or ctx.clock.now()
    s.extractions += 1
    now = ctx.clock.now().timestamp()
    s.yields = recent_yields(s.yields, [[now, got.units]], now)
    s.max_yield = max_recent(s.yields)
    s.extracted[got.symbol] = s.extracted.get(got.symbol, 0) + got.units
    s.surveys_used += s.survey_signature is not None
    s.survey_signature = None
    return _next(s, ctx)


async def extract_plain(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.extract(s.ship)
    return _extracted(s, ctx, result)


async def siphon(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.siphon(s.ship)
    return _extracted(s, ctx, result)


async def extract_survey(s: ExtractCargoState, ctx: StepContext) -> Outcome:
    reader = _reader(ctx)
    view = None if reader is None or s.survey_signature is None else reader.survey(s.survey_signature)
    if view is None or view.expiration <= ctx.clock.now():
        return ExtractPhase.EXTRACT  # gone or expired meanwhile: choose again
    try:
        result = await ctx.api.fleet.extract_with_survey(s.ship, view.survey)
    except Exception as error:
        if error_code(error) not in SURVEY_UNUSABLE_CODES | {SURVEY_WRONG_WAYPOINT}:
            raise
        _drop_survey(s, ctx)
        return ExtractPhase.EXTRACT  # the next best survey, or none
    return _extracted(s, ctx, result)


def _drop_survey(s: ExtractCargoState, ctx: StepContext) -> None:
    drop = getattr(ctx.cache, "drop_survey", None)
    if drop is not None:
        drop(s.survey_signature)
    s.surveys_dropped += 1
    s.survey_signature = None
