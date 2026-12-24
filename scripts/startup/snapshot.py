"""`take_snapshot`: what one tick asks HQ, by phase (the pure views of `observe*.py` are built from it)."""
from dataclasses import dataclass, field
from datetime import datetime

from scripts.startup import api
from scripts.startup.api import HqClient
from scripts.startup.config import StartupConfig
from scripts.startup.past import take_past
from scripts.startup.progress import Phase


@dataclass
class Snapshot:
    view: api.DispatcherView
    agent: api.AgentRead | None = None
    waypoints: list[api.Waypoint] | None = None
    shipyards: list = field(default_factory=list)
    ship_prices: list = field(default_factory=list)  # the system's, cheapest first
    construction: api.Construction | None = None  # of the home system's gate
    surveys: list[api.Survey] = field(default_factory=list)  # valid ones
    speeds: dict[str, int] = field(default_factory=dict)  # command ship -> engine speed (TRADE on)
    contracts: list[api.Contract] = field(default_factory=list)  # TRADE on
    prices: list[api.Price] = field(default_factory=list)  # the system's goods (TRADE on)
    outcomes: list[api.Outcome] = field(default_factory=list)  # contract runs (TRADE on)
    supply_chain: api.SupplyChain | None = None  # PLAN on
    markets: list[api.Market] = field(default_factory=list)  # PLAN on
    connections: list[str] | None = None  # the gate's (EARN with next_hooks)
    beyond: dict[str, list[str]] = field(default_factory=dict)  # connected system -> its shipyards

    market_reads: list[api.MarketReads] = field(default_factory=list)  # the system's markets lately (past.py)
    traded: set[str | None] = field(default_factory=set)  # ... and where we traded meanwhile
    feed_sales: dict = field(default_factory=dict)  # (operation, good) -> units sold
    bought_at: dict[str, datetime] = field(default_factory=dict)  # good -> our latest purchase
    contract_entries: list[api.LedgerEntry] = field(default_factory=list)  # the contract plans' (TRADE on)
    extraction_entries: list[api.LedgerEntry] = field(default_factory=list)  # ... and the extraction's (TRADE on)
    resting: dict[str, int] = field(default_factory=dict)  # good -> its lowest recent price (PLAN on)

    def cheapest(self, good: str, system: str | None = None) -> list[api.Price]:
        """Where to buy `good` in the home system, cheapest first."""
        return sorted((p for p in self.prices if p.good == good), key=lambda p: (p.purchase_price, p.market))


async def take_snapshot(hq: HqClient, cfg: StartupConfig | None, phase: Phase | None,
                        now: datetime | None = None) -> Snapshot:
    snap = Snapshot(view=await hq.observation(), agent=await hq.agent())
    if snap.agent is None:
        return snap
    system = snap.agent.agent.headquarters.rsplit("-", 1)[0]
    await _system(hq, snap, system)
    if cfg is not None and phase is not None and now is not None:
        await take_past(hq, snap, system, cfg, phase, now)
    if cfg is not None and phase is not None and phase.at_least(Phase.TRADE):
        await _trading(hq, snap, system)
    if cfg is not None and phase is not None and phase.at_least(Phase.PLAN):
        snap.supply_chain, snap.markets = await hq.supply_chain(), await hq.markets(system)
    if cfg is not None and cfg.next_hooks and phase is Phase.EARN:
        await _beyond(hq, snap, system)
    return snap


async def _system(hq: HqClient, snap: Snapshot, system: str) -> None:
    snap.waypoints = await hq.waypoints(system)
    snap.shipyards, snap.ship_prices = await hq.shipyards(system), await hq.ship_prices(system)
    snap.surveys = await hq.surveys(system)
    gate = next((w.symbol for w in snap.waypoints or [] if w.type == "JUMP_GATE"), None)
    if gate is not None:
        snap.construction = await hq.construction(gate)


async def _trading(hq: HqClient, snap: Snapshot, system: str) -> None:
    snap.contracts, snap.prices = await hq.contracts(), await hq.prices(system)
    snap.outcomes = await hq.contract_outcomes()
    for ship in (s for s in snap.view.ships if s.role == "COMMAND"):
        speed = await hq.ship_speed(ship.symbol)
        if speed is not None:
            snap.speeds[ship.symbol] = speed


async def _beyond(hq: HqClient, snap: Snapshot, system: str) -> None:
    gate = next((w.symbol for w in snap.waypoints or [] if w.type == "JUMP_GATE"), None)
    snap.connections = None if gate is None else await hq.connections(system)
    for other in (g.rsplit("-", 1)[0] for g in snap.connections or []):
        snap.beyond[other] = sorted(w.symbol for w in await hq.waypoints_with_trait(other, "SHIPYARD"))
