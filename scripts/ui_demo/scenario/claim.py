"""A budget claim that waits for cash, so the UI has one to show: the rest of the gate's materials.

No running spender of the demo is short of credits, so this one is put into the Budget directly, as the gate's (rank
last among the gate claims, so it holds nobody back), and asked again before it lapses."""
import asyncio

from runtime.budget import LAPSE, Budget, ClaimKind
from scripts.ui_demo.world import GATE

NEED = 14_500_000  # far more than the agent will have


async def keep_waiting_claim(budget: Budget, server, owner: str) -> None:
    while True:
        budget.ask(f"gate:{owner}:remaining", ClaimKind.GATE, server.credits, NEED, keep=600_000, score=-1.0,
                   reason=f"the remaining materials of {GATE}", owner=owner)
        await asyncio.sleep(LAPSE.total_seconds() / 3)
