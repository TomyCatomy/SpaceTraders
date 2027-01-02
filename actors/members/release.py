"""Stopping the running actor of a removed ship (a pool's copy): let it finish its task, or cancel it."""
import asyncio
from dataclasses import dataclass

from actors.cyclical import CyclicalState, request_stop
from runtime.state import BaseState, cancel_tree
from runtime.supervisor import Supervisor


async def release_copy(supervisor: Supervisor, copy_id: str, allow_finish_task: bool, wait: bool = True) -> None:
    """
    Stop the copy of a removed ship: with `allow_finish_task`, a cyclical copy in the middle of its task finishes the
    task and ends there (`request_stop`); any other is cancelled (its own spawned actors too). Decided in one change
    of the copy's state, between two of its steps. Returns once it has stopped, or with `wait=False` and a task
    finishing, at once.
    """
    release = _Release(allow_finish_task)
    try:
        await supervisor.update(copy_id, release.decide)
    except KeyError:
        return  # no such row: nothing to stop
    if release.finishing and not wait:
        return
    await supervisor.wait(copy_id)  # until its task has ended and its lease is released
    if not release.finishing:
        await asyncio.gather(*(supervisor.cancel(child) for child in supervisor.store.children_of(copy_id)))


@dataclass
class _Release:
    """The change that stops a copy; `finishing` tells whether it was left to finish its task."""
    allow_finish_task: bool
    finishing: bool = False

    def decide(self, state: BaseState) -> None:
        if state.finished:
            return
        if self.allow_finish_task and isinstance(state, CyclicalState) and state.in_task():
            request_stop(state)
            self.finishing = True
        elif self.allow_finish_task and state.stop_after_task():
            self.finishing = True
        else:
            cancel_tree(state)
