"""The next leg of each free hauler: a sale when it holds goods, else a purchase. Each choice counts the others'."""
import logging
from datetime import datetime

from scripts.common.haul.claims import claim, claimed, prune
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.floor import candidates, final
from scripts.common.haul.hq import Detail, HaulHq, Vessel
from scripts.common.haul.look import Look
from scripts.common.haul.model import Flow, Leg, Ship
from scripts.common.haul.orders import buy_order, sell_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Running, State, cargo_of
from scripts.common.haul.trip import planned

log = logging.getLogger("haul")


class Dispatch:
    def __init__(self, hq: HaulHq, state: State, look: Look, cfg: HaulConfig, now: datetime):
        self.hq, self.state, self.look, self.cfg, self.now = hq, state, look, cfg, now

    async def run(self, free: list[Vessel]) -> None:
        self.state.avoid = {k: at for k, at in self.state.avoid.items() if at > self.now}
        prune(self.state.claims, self.now)
        read = [(vessel, await self.hq.detail(vessel.symbol)) for vessel in free]
        for vessel, detail in sorted(read, key=lambda r: not cargo_of(r[1])):  # sales first: their goods are bought
            await self._ship(vessel, detail)

    async def _ship(self, vessel: Vessel, detail: Detail | None) -> None:
        symbol = vessel.symbol
        if detail is None:
            self.state.notes[symbol] = "HQ has not read the ship"
            return
        ship = Ship(symbol, detail.nav.waypointSymbol, vessel.cargo.capacity, detail.engine.speed)
        cargo = cargo_of(detail)
        avoid = {k.split(" ", 1)[1] for k in self.state.avoid if k.startswith(symbol + " ")}
        if cargo:
            await self._start(ship, "sell", self._sales(ship, cargo, avoid), sell_order)
            return
        if (haul := self.state.open.pop(symbol, None)) is not None:
            self.state.finish(haul)  # its goods are gone
        planner = self._planner(claimed(self.state.claims))
        legs = [leg for leg in planner.purchases(ship, await self._funds()) if leg.buy not in avoid]
        if not legs:
            log.info("%s idle at %s: %d trade pairs in reach, none worth a leg", symbol, ship.waypoint,
                     planner.reachable)
        await self._start(ship, "buy", legs, buy_order)

    def _sales(self, ship: Ship, cargo: dict[str, int], avoid: set[str]) -> list[Leg]:
        """Where the goods aboard may go: not to a market given up, unless there is no other (then for good)."""
        planner = self._planner(claimed(self.state.claims, but=ship.symbol))
        haul = self.state.open.get(ship.symbol)
        given_up = set(haul.refused) if haul and not final(haul, self.cfg) else set()
        legs = planner.sales_of(ship, cargo, avoid | given_up)
        if not legs and given_up:
            haul.tries = self.cfg.sale_tries
            legs = planner.sales_of(ship, cargo, avoid)
        return candidates(legs, haul, self.cfg)

    def _planner(self, taken: frozenset) -> Planner:
        planned = [Flow(*f, planned=True) for leg in self.state.legs.values() for f in leg.flows]
        impact = self.look.impact(self.cfg, planned)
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
                 ", ".join([leg.buy, *leg.more]) if leg.buy else leg.sell, f"{leg.profit:,}", leg.seconds)

    def _running(self, ship: Ship, side: str, leg: Leg, actor_id: str) -> Running:
        haul = self.state.open.get(ship.symbol)
        return Running(actor_id=actor_id, side=side, buy=leg.buy or (haul and haul.buy), sell=leg.sell,
                       also=list(leg.more) or (haul.also if haul else []),
                       goods=[lot.good for lot in leg.lots],
                       expected=haul.expected if haul else leg.profit if side == "buy" else 0,
                       requests=leg.requests if side == "sell" else max(8, leg.requests // 2),
                       stage="look" if side == "sell" else "",
                       cost=sum(lot.cost for lot in leg.lots), started_at=self.now,
                       plan=planned(leg, self.look.universe, self.now.timestamp()),
                       flows=[(f.market, f.good, f.side, f.units, f.at) for f in leg.flows])
