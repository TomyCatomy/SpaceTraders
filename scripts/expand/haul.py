"""Hauling beside the run: the freighters' inter-system trading (`scripts/common/haul/`) as a task of this process, its
record in `haul.json` next to the report. With `haul` off it only gives back the ships an earlier run held."""
import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from scripts.common.haul import HaulHq, HaulService
from scripts.common.runtime import Clock
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq

NAME = "haul.json"
log = logging.getLogger("expand")


def _ended(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("hauling ended: %r; restart the script to haul again", task.exception())


@asynccontextmanager
async def hauling(hq: ExpandHq, report: Path, cfg: ExpandConfig, clock: Clock,
                  sleep: Callable[[float], Awaitable[None]]) -> AsyncIterator[None]:
    path = report.with_name(NAME)
    if not cfg.haul and not path.is_file():
        yield
        return
    stop = asyncio.Event()
    service = HaulService(HaulHq.sharing(hq), path, cfg.haul_settings, clock.now, sleep)
    task = asyncio.create_task(service.run(stop))
    task.add_done_callback(_ended)
    try:
        yield
    finally:  # the tick under way ends first: its commands and its record stay together
        stop.set()
        await task
