"""The next leg of each free hauler: a sale when it holds goods, else a purchase. Each choice counts the others'."""
import logging
from datetime import datetime

from scripts.common.haul.claims import claim, claimed, prune
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import Detail, HaulHq, Vessel
from scripts.common.haul.impact import Impact
from scripts.common.haul.look import Look
from scripts.common.haul.model import Flow, Leg, Ship
from scripts.common.haul.orders import buy_order, sell_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Running, State
from scripts.common.haul.settle import SKIP

log = logging.getLogger("haul")


class Dispatch:
    def __init__(self, hq: HaulHq, state: State, look: Look, cfg: HaulConfig, now: datetime):
        self.hq, self.state, self.look, self.cfg, self.now = hq, state, look, cfg, now

    async def run(self, free: list[Vessel]) -> None:
        self.state.avoid = {k: at for k, at in self.state.avoid.items() if at > self.now}
        prune(self.state.claims, self.now)
        read = [(vessel, await self.hq.detail(vessel.symbol)) for vessel in free]
        for vessel, detail in sorted(read, key=lambda r: not _cargo(r[1])):  # sales first: their goods are bought
            await self._ship(vessel, detail)

    async def _ship(self, vessel: Vessel, detail: Detail | None) -> None:
        symbol = vessel.symbol
        if detail is None:
            self.state.notes[symbol] = "HQ has not read the ship"
            return
        ship = Ship(symbol, detail.nav.waypointSymbol, vessel.cargo.capacity, detail.engine.speed)
        cargo = _cargo(detail)
        avoid = {k.split(" ", 1)[1] for k in self.state.avoid if k.startswith(symbol + " ")}
        if cargo:
            legs = self._planner(claimed(self.state.claims, but=symbol)).sales_of(ship, cargo, avoid)
            await self._start(ship, "sell", legs, sell_order)
            return
        self.state.open.pop(symbol, None)
        legs = self._planner(claimed(self.state.claims)).purchases(ship, await self._funds())
        await self._start(ship, "buy", [leg for leg in legs if leg.buy not in avoid], buy_order)

    def _planner(self, taken: frozenset) -> Planner:
        planned = [Flow(*f, planned=True) for leg in self.state.legs.values() for f in leg.flows]
        impact = Impact(self.cfg, self.look.flows() + planned)
        return Planner(self.look.universe, impact, self.cfg, self.now.timestamp(), taken)

    async def _funds(self) -> float:
        read = await self.hq.agent()
        committed = sum(leg.cost for leg in self.state.legs.values() if leg.side == "buy")
        return (read.agent.credits if read else 0) * self.cfg.cash_share - committed

    async def _start(self, ship: Ship, side: str, legs: list[Leg], order) -> None:
        if not legs:
            self.state.notes[ship.symbol] = f"no {side} leg found"
            return
        leg = legs[0]
        actor_id, refused = await self.hq.start_leg(order(ship.symbol, leg))
        if actor_id is None:
            self.state.notes[ship.symbol] = f"HQ refused the {side} leg: {refused}"
            return
        self.state.legs[ship.symbol] = self._running(ship, side, leg, actor_id)
        claim(self.state.claims, ship.symbol, leg, self.now, self.cfg.claim_hold)
        log.info("%s %s %s at %s: expects %s in %.0f s", ship.symbol, side, [lot.good for lot in leg.lots],
                 leg.buy or leg.sell, f"{leg.profit:,}", leg.seconds)

    def _running(self, ship: Ship, side: str, leg: Leg, actor_id: str) -> Running:
        haul = self.state.open.get(ship.symbol)
        return Running(actor_id=actor_id, side=side, buy=leg.buy or (haul and haul.buy), sell=leg.sell,
                       goods=[lot.good for lot in leg.lots],
                       expected=haul.expected if haul else leg.profit if side == "buy" else 0,
                       requests=leg.requests if side == "sell" else max(8, leg.requests // 2),
                       cost=sum(lot.cost for lot in leg.lots), started_at=self.now,
                       flows=[(f.market, f.good, f.side, f.units, f.at) for f in leg.flows])


def _cargo(detail: Detail | None) -> dict[str, int]:
    """What is aboard to sell."""
    return {} if detail is None else {i.symbol: i.units for i in detail.cargo.inventory if i.symbol not in SKIP}
