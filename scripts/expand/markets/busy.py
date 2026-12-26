"""Why no ship is to be bought or fetched now: a cargo ship is on its way. Probes being bought or handed over do not
count: they are delivered one at a time, for hours, and would hold every trader where it is."""
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import PROBE, Look

BUSY = "a bought cargo ship is not delivered yet"


async def busy(hq: ExpandHq, look: Look, pools: list[Operation]) -> str | None:
    if any(op.status == "starting" for op in pools):
        return BUSY
    if look.incoming and any(capacity > 0 for capacity in await hq.incoming_holds()):
        return BUSY
    if "buy_ships" in look.running_kinds and any(kind != PROBE for kind in await hq.ordered_types()):
        return BUSY
    return None
