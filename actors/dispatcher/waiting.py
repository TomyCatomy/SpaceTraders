"""Receivers that are stored unfinished but not running yet (after a restart, or a shutdown): ships wait for them."""
from actors.dispatcher.manual import _Manual


class _Waiting(_Manual):
    """Dispatcher layer: what handovers and loans share to wait for an actor that will start (never to give up)."""

    def _init_waiting(self) -> None:
        self._deferred = False  # a handover waits for a receiver that is not running yet
        self._loans_deferred = False  # a ship waits to rejoin a pool that is not running yet

    def _not_running_yet(self, actor_id: str | None) -> bool:
        """Whether `actor_id` is stored unfinished with no task now: the Supervisor will start it, so wait."""
        state = self._supervisor.get(actor_id) if actor_id else None
        return state is not None and not state.finished and not self._supervisor.is_running(actor_id)

    async def _retry_deferred(self) -> None:
        """An actor started: later layers serve what waited for one."""
