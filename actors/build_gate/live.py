"""What a running batch has done so far (its own counters are set when it ends; its buy and drop-off nodes know)."""
from actors.supply import DropOffState, SupplierState
from actors.supply.buy_state import BuyGoodState
from runtime.parts import for_each_part, history


def progress_of(batch: SupplierState) -> dict[str, int]:
    """acquired / supplied / spent by the buy and drop-off nodes of one running batch (each counted once)."""
    nodes = {id(n): n for n in [*history(batch), *for_each_part(batch)]}.values()
    out = {"acquired": 0, "supplied": 0, "spent": 0}
    for node in nodes:
        if isinstance(node, BuyGoodState):
            out["acquired"] += node.gained
            out["spent"] += node.spent
        elif isinstance(node, DropOffState):
            out["supplied"] += node.dropped
    return out
