"""A sale under way, between its orders: after the arrival read and after every transaction, sell one more at the fresh
price if it is at or above the floor (`floor.py`), else give the market up and leave the rest for the next leg."""
import logging
from datetime import datetime, timedelta

from scripts.common.haul.carry import close_sold, split_remainder
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.cost import fill_costs
from scripts.common.haul.floor import floors, least
from scripts.common.haul.hq import Detail, HaulHq
from scripts.common.haul.look import Look
from scripts.common.haul.model import Quote, Ship, system_of
from scripts.common.haul.orders import lot_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul, Running, State, cargo_of

log = logging.getLogger("haul")


class Sale:
    def __init__(self, hq: HaulHq, state: State, look: Look, cfg: HaulConfig, now: datetime):
        self.hq, self.state, self.look, self.cfg, self.now = hq, state, look, cfg, now

    async def follow(self, symbol: str, leg: Running, wrong: bool) -> None:
        """The sale order `leg` ended (and is settled): the next transaction, or the end of this market."""
        detail = await self.hq.detail(symbol)
        if detail is None:
            return  # the haul stays open: the next look decides what is aboard
        cargo = cargo_of(detail)
        close_sold(self.state, symbol, cargo, self.now)
        if not cargo:
            return
        haul = self.state.open[symbol]
        if wrong:
            haul.tries += 1
        elif leg.stage:  # an order of an earlier version sold all it could: nothing to follow
            await self._next(symbol, leg, detail, cargo, haul)

    async def _next(self, symbol: str, leg: Running, detail: Detail, cargo: dict[str, int], haul: Haul) -> None:
        await self.look.read(system_of(leg.sell), self.now.timestamp())
        quotes = self.look.universe.quotes.get(leg.sell, {})
        ship = Ship(symbol, leg.sell, sum(cargo.values()), detail.engine.speed)
        planner = Planner(self.look.universe, self.look.impact(self.cfg), self.cfg, self.now.timestamp())
        await fill_costs(self.hq, haul, cargo)
        floor, cap = floors(planner, ship, cargo, haul), least(self.cfg, haul, cargo)
        good_enough = [q for g in sorted(cargo) if (q := quotes.get(g)) and q.sell >= floor[g]]
        if good_enough:
            await self._lot(symbol, leg, good_enough, cargo, cap)
            return
        # A market that does not trade what is left (goods bought for a further stop) is no failed try.
        if self.cfg.max_stops <= 2 or leg.stage == "look" or any(g in quotes for g in cargo):
            haul.tries += 1
        haul.refused = [*haul.refused, leg.sell]
        if any(g in quotes and quotes[g].sell < cap.get(g, 0) for g in cargo):
            # Under the cap: not looked at again at once, whatever the price model says it recovers.
            self.state.avoid[f"{symbol} {leg.sell}"] = self.now + timedelta(seconds=self.cfg.failure_pause)
        offers = ", ".join(f"{g} {quotes[g].sell if g in quotes else 'not traded'} (floor {floor[g]:,.0f})"
                           for g in sorted(cargo))
        self.state.notes[symbol] = f"gave up {leg.sell}: {offers}"
        log.info("%s gave up %s: %s", symbol, leg.sell, offers)
        split_remainder(self.state, symbol, cargo, self.now)

    async def _lot(self, symbol: str, leg: Running, quotes: list[Quote], cargo: dict[str, int],
                   cap: dict[str, float]) -> None:
        lots = {q.good: min(q.volume, cargo[q.good]) for q in quotes}
        actor_id, refused = await self.hq.start_leg(lot_order(symbol, leg.sell, lots, cap))
        if actor_id is None:
            self.state.notes[symbol] = f"HQ refused the sale: {refused}"
            return
        stamp = self.now.timestamp()
        self.state.legs[symbol] = leg.model_copy(update={
            "actor_id": actor_id, "stage": "lot", "goods": sorted(lots), "requests": 4, "started_at": self.now,
            "flows": [(leg.sell, good, "S", cargo[good], stamp) for good in sorted(lots)]})
