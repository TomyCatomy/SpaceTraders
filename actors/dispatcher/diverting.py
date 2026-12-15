"""Putting a contract plan's request to the extraction operations (`BaseState.diversion_request`)."""
import logging

from runtime.state import DiversionItem, DiversionRequest
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)


class _Diverting:
    """Dispatcher layer: whenever a top-level actor asks other operations to carry units of a good to it (a contract
    plan, after accepting), each operation asked is changed (`claim_diversion`, idempotent: a request served twice,
    e.g. after a restart, claims once), then the asker is told which ones took their share (`diversions_granted`)
    and woken. The operations do the carrying themselves (actors/extraction/diversion.py); nothing moves between
    actors. Needs `_supervisor`."""
    _supervisor: Supervisor

    async def _divert(self, holder: str) -> None:
        live = self._supervisor.get(holder)
        request = None if live is None or live.finished else live.diversion_request()
        if request is None:
            return
        granted = [item.op_id for item in request.items if await self._claim(request, item)]
        await self._supervisor.update(holder, lambda state: state.diversions_granted(granted))
        self._supervisor.nudge(holder)

    async def _claim(self, request: DiversionRequest, item: DiversionItem) -> bool:
        taken: list[bool] = []
        try:
            await self._supervisor.update(item.op_id, lambda state: taken.append(state.claim_diversion(request, item)))
        except KeyError:
            return False
        return bool(taken and taken[-1])
