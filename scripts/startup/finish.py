"""The run's end: whether the home gate is complete (cache reads only), and what HQ still runs at that moment."""
from scripts.common.api import HqClient


class HomeGate:
    """The home system's jump gate as HQ's cache shows it. Asked at every step event, so its symbol is kept."""

    def __init__(self, hq: HqClient):
        self._hq, self._system, self.symbol = hq, None, None

    async def complete(self) -> bool:
        """False while unknown (no agent or waypoints read yet, no jump gate)."""
        if self.symbol is None and await self._find() is None:
            return False
        site = await self._hq.construction(self.symbol)
        if site is not None:
            return site.is_complete
        gate = await self._find()
        return gate is not None and gate.isUnderConstruction is False

    async def _find(self):
        if self._system is None:
            agent = await self._hq.agent()
            if agent is None:
                return None
            self._system = agent.agent.headquarters.rsplit("-", 1)[0]
        waypoints = await self._hq.waypoints(self._system)
        gate = next((w for w in waypoints or [] if w.type == "JUMP_GATE"), None)
        self.symbol = gate and gate.symbol
        return gate


async def left_running(hq: HqClient) -> str:
    """The kinds of the actors HQ still runs, counted."""
    kinds = [a.kind for a in (await hq.observation()).actors]
    return ", ".join(f"{kinds.count(k)} {k}" for k in sorted(set(kinds))) or "nothing"
