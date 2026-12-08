"""Ship loans: what a node asks to borrow (`BaseState.ship_request`), answered by whoever allocates ships."""
from pydantic import BaseModel


class ShipRequest(BaseModel):
    """`count` more ships with at least `min_cargo` hold, in `system` (None: any), wanted now."""
    count: int
    system: str | None = None
    min_cargo: int = 1
