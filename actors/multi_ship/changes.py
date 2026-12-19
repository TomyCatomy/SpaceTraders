"""The state change MultiShipControl applies to a running pool besides the members protocol: giving up lent ships."""
from dataclasses import dataclass

from actors.multi_ship.checks import _pool
from runtime.state import BaseState


@dataclass
class _Unlend:
    """Stop waiting for lent ships that will not come back (`lent`); the pool may then end."""
    ships: list[str]

    def __call__(self, state: BaseState) -> None:
        s = _pool(state)
        s.lent = [ship for ship in s.lent if ship not in self.ships]
