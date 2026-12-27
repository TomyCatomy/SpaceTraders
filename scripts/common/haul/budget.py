"""The freighters' own HQ budget, `haul`: what their purchases draw from, kept from the expansion budget.

Sized every tick to what the ships can use: min(ships x `max_cost`, `cash_share` of the credits); `budget_per_ship` and
`budget_share` override the two. Only claims of its purchases (`trade:haul:...`, the tag `buy_order` puts on each
`acquire_buy`) draw from it. A claim it cannot cover goes on to the other budgets, so it never makes a purchase wait
that other money would pay for. Without a defined budget the orders carry no tag and spend as they did before."""
import logging

from scripts.common.api import HqUnavailable
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.record import State

log = logging.getLogger("haul")
NAME = "haul"
PREFIX = f"trade:{NAME}:"  # the claim keys of the tagged buyers
PRIORITY = 3  # above trading (2), whose TRADE route takes any trade claim: ours must try this budget first
FUNDING = 1  # filled after fuel (10), trading (3) and the ship fund (2), before expansion (0), which takes the rest
ROUTES = [{"kind": "TRADE", "key_prefix": PREFIX, "compounds": True}]
WAITING = "waiting for money"


def tag(ship: str, good: str) -> dict[str, str]:
    """The `budget` of an `acquire_buy` state."""
    return {"kind": "TRADE", "ref": NAME, "reason": f"haul {good} on {ship}"}


def target(cfg: HaulConfig, ships: int, credits: int) -> int:
    per_ship = cfg.max_cost if cfg.budget_per_ship is None else cfg.budget_per_ship
    share = cfg.cash_share if cfg.budget_share is None else cfg.budget_share
    return max(0, min(ships * per_ship, round(credits * share)))


class HaulBudget:
    def __init__(self, hq: HaulHq):
        self.hq = hq

    async def keep(self, cfg: HaulConfig, ships: int, state: State) -> bool:
        """Define, resize or remove the budget for `ships` haulers. True: purchases may be tagged for it."""
        buying = any(leg.side == "buy" for leg in state.legs.values())
        if not cfg.budget and buying:
            return False  # an order under way still draws from it: removed once it has bought
        try:
            size = await self._size(cfg, ships) if cfg.budget else 0
            if size is None:
                return False
            if size:
                await self.hq.set_budget(NAME, {"target": size, "priority": PRIORITY, "funding": FUNDING,
                                                "routes": ROUTES})
            else:
                await self.hq.remove_budget(NAME)
        except HqUnavailable as error:
            log.warning("haul budget: %s", error)
            return False
        if size != state.budget and (not size or not state.budget or abs(size - state.budget) > state.budget // 10):
            log.info("haul budget %s", f"{size:,} for {ships} ships" if size else "removed")
        state.budget = size
        return size > 0

    async def _size(self, cfg: HaulConfig, ships: int) -> int | None:
        if not ships:
            return 0
        read = await self.hq.agent()
        return None if read is None else target(cfg, ships, read.agent.credits)

    async def remove(self) -> None:
        try:
            await self.hq.remove_budget(NAME)
        except HqUnavailable as error:
            log.warning("haul budget not removed: %s", error)

    async def note_waiting(self, state: State) -> None:
        """Say which purchase under way the budget holds back."""
        buying = {leg.actor_id: ship for ship, leg in state.legs.items() if leg.side == "buy"}
        before = {s: n for s, n in state.notes.items() if n.startswith(WAITING)}
        for ship in before:
            del state.notes[ship]
        if not buying:
            return
        try:
            claims = (await self.hq.budget_claims()).claims
        except HqUnavailable as error:
            log.warning("haul budget: %s", error)
            return
        for claim in claims:
            ship = buying.get(claim.owner)
            if ship and claim.waiting and claim.key.startswith(PREFIX):
                state.notes[ship] = f"{WAITING}: {claim.waiting}"
                if ship not in before:
                    log.warning("%s %s", ship, state.notes[ship])
