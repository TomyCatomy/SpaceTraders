"""Sending commands to the dispatcher, and waiting for its first scan."""
import asyncio
import logging

from actors.dispatcher import Dispatcher
from runtime.control import CommandResult, parse_command

log = logging.getLogger("ui_demo")


async def command(dispatcher: Dispatcher, type: str, **fields) -> CommandResult:
    result = await dispatcher.execute(parse_command({"type": type, **fields}))
    if not result.ok:
        log.warning("demo command %s %s refused: %s", type, fields, result.error)
    return result


async def first_scan(dispatcher: Dispatcher, ships: int) -> None:
    for _ in range(200):
        if len(dispatcher.fleet_ships()) == ships:
            return
        await asyncio.sleep(0.05)
    raise RuntimeError("the dispatcher did not scan the fleet")


async def start(dispatcher: Dispatcher, kind: str, ships: dict, params: dict | None = None,
                title: str | None = None, labels: list[str] | None = None) -> str:
    result = await command(dispatcher, "start_operation", kind=kind, ships=ships, params=params or {},
                           title=title, labels=labels or [])
    if not result.ok:
        raise RuntimeError(f"could not start {kind}: {result.error}")
    return result.actor_id
