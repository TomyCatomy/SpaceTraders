"""What the actor tells its legs' stand-bys: go (release) or read your ship again."""
import asyncio
from typing import Any

from actors.extraction.state import ExtractionState
from actors.multi_step import StandByState, release_stand_by, reread_stand_by
from runtime.actor import StepContext
from runtime.parts import apply_to_parts


async def release(ctx: StepContext, s: ExtractionState, ships: list[str]) -> None:
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], apply_to_parts(StandByState, release_stand_by))
                           for ship in ships))


async def reread_both(ctx: StepContext, s: ExtractionState, t: dict[str, Any]) -> None:
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], apply_to_parts(StandByState, reread_stand_by))
                           for ship in (t["giver"], t["receiver"]) if ship in s.legs))
