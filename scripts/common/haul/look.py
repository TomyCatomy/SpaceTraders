"""Keeping the planner's view current: gates and waypoints once, markets a few systems a tick, our trades as flows."""
from datetime import UTC, datetime, timedelta

from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Flow, Quote
from scripts.common.haul.record import SKIP
from scripts.common.haul.universe import Universe

GATE_AGE = 3600.0
FLOW_HOURS = 6


class Look:
    def __init__(self, hq: HaulHq):
        self.hq, self.universe = hq, Universe()
        self._read: dict[str, float] = {}  # system -> when its markets were last read
        self._mapped_at = 0.0
        self._flows: dict[tuple, Flow] = {}
        self._since: datetime | None = None

    async def refresh(self, homes: set[str], now: datetime, cfg: HaulConfig) -> None:
        await self.prices(homes, now, cfg)
        await self._trades(now)

    def unread(self) -> int:
        """Systems of the map whose markets were never read."""
        return sum(1 for at in self._read.values() if not at)

    async def prices(self, homes: set[str], now: datetime, cfg: HaulConfig) -> None:
        """The map and this tick's markets (no ledger)."""
        stamp = now.timestamp()
        if stamp - self._mapped_at >= GATE_AGE or not homes <= set(self._read):
            await self._map(homes, cfg)
            self._mapped_at = stamp
        unread = [s for s, at in self._read.items() if not at]
        oldest = sorted((s for s, at in self._read.items() if at), key=self._read.get)
        for system in unread + oldest[:cfg.refresh_per_tick]:
            await self.read(system, stamp)

    async def _map(self, homes: set[str], cfg: HaulConfig) -> None:
        """Every system reachable from `homes` through built gates, with its waypoints."""
        seen, todo = set(homes), sorted(homes)
        while todo:
            system = todo.pop(0)
            gate = await self.hq.gate(system)
            self._read.setdefault(system, 0.0)
            if not any(w.startswith(system + "-") for w in self.universe.coords):
                self.universe.coords.update({p.symbol: (p.x, p.y) for p in await self.hq.points(system)})
            if gate is None or gate.gate is None or gate.under_construction:
                continue
            open_ = [c for c in gate.connections if c.under_construction is False]
            self.universe.set_gate(system, gate.gate, {c.system: (c.gate, c.cooldown) for c in open_})
            for c in open_:
                if c.price_known:
                    self.universe.jump_price[system] = c.jump_price
                if c.system not in seen:
                    seen.add(c.system)
                    todo.append(c.system)

    async def read(self, system: str, stamp: float) -> None:
        """The system's markets as HQ has them now."""
        for read in await self.hq.market_reads_full(system):
            if read.prices_at is None or not read.market.tradeGoods:
                continue
            at = read.prices_at.replace(tzinfo=read.prices_at.tzinfo or UTC).timestamp()
            self.universe.set_market(read.symbol, [
                Quote(read.symbol, g.symbol, g.type, g.purchasePrice, g.sellPrice, g.tradeVolume, at)
                for g in read.market.tradeGoods])
        self._read[system] = stamp

    async def _trades(self, now: datetime) -> None:
        """Every purchase and sale of ours in the last hours (whoever made it): what moved prices."""
        since = self._since or now - timedelta(hours=FLOW_HOURS)
        for kind, side in (("PURCHASE", "B"), ("SELL", "S")):
            for e in await self.hq.ledger(kind=kind, since=since - timedelta(minutes=2)):
                if e.good not in (None, *SKIP) and e.waypoint:
                    at = e.at.replace(tzinfo=e.at.tzinfo or UTC).timestamp()
                    self._flows[(at, e.ship, e.good, e.waypoint, side, e.units)] = Flow(
                        e.waypoint, e.good, side, e.units, at)
        self._since = now
        horizon = now.timestamp() - FLOW_HOURS * 3600
        self._flows = {k: f for k, f in self._flows.items() if f.at >= horizon}

    def flows(self) -> list[Flow]:
        return list(self._flows.values())

    def impact(self, cfg: HaulConfig, planned: list[Flow] = []) -> Impact:
        """Prices as moved by our trades made (and `planned`)."""
        return Impact(cfg, self.flows() + planned)
