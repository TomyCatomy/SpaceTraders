"""`observe`: what one tick reads from HQ (`Look`)."""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from scripts.common.api import HqUnavailable, ShipInfo
from scripts.common.runtime import HqRuntime
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExploreView, Operation

PROBE = "SHIP_PROBE"
GATE_ACTORS = ("build_gate", "supply_plan")  # what they buy builds the gate: not a cost of earning
ENDED = ("done", "failed", "stopped")
log = logging.getLogger("expand")


@dataclass
class Look:
    now: datetime
    system: str  # the home system
    credits: int
    gate: str | None = None
    gate_complete: bool | None = None  # None: the home waypoints are not cached yet
    probe_price: int | None = None  # the cheapest cached one, anywhere
    reserved: int = 0  # what the budget's claims hold
    window: dict[str, tuple[int, int]] = field(default_factory=dict)  # ledger by kind: the rate window
    long: dict[str, tuple[int, int]] = field(default_factory=dict)  # ... and over a longer one
    jumps: tuple[int, int] = (0, 0)  # (net, units) of every jump ever
    ships: list[ShipInfo] = field(default_factory=list)
    leased: set[str] = field(default_factory=set)
    held: set[str] = field(default_factory=set)
    scouts: list[str] = field(default_factory=list)  # probes of the home system's scouting
    operations: list[Operation] = field(default_factory=list)  # explore ones, ended ones too
    running: Operation | None = None  # ... the one running, with its params
    view: ExploreView | None = None
    incoming: int = 0  # ships bought and not yet handed over
    running_kinds: set[str] = field(default_factory=set)
    jump_price: int | None = None  # what a jump cost so far, on average
    saving: int = 0  # saved for the next trader: not the exploration's to spend
    room: int | None = None  # what the expansion budget lets be spent now (None: HQ did not say)
    trader_price: int | None = None  # the cheapest cached one
    quote: int = 0  # the best route known in any system, credits/h for one trader
    reset_at: datetime | None = None


async def observe(rt: HqRuntime, cfg: ExpandConfig) -> Look | None:
    """None: HQ did not answer."""
    try:
        return await _observe(rt, cfg)
    except HqUnavailable as error:
        log.warning("no look this tick: %s", error)
        return None


async def _observe(rt: HqRuntime, cfg: ExpandConfig) -> Look | None:
    agent = await rt.hq.agent()
    if agent is None:
        return None
    now = rt.clock.now()
    look = Look(now, agent.agent.headquarters.rsplit("-", 1)[0], agent.agent.credits)
    await _gate(rt, look)
    await _money(rt, cfg, look)
    await _fleet(rt, look)
    await _exploration(rt, look)
    return look


async def _gate(rt: HqRuntime, look: Look) -> None:
    waypoints = await rt.hq.waypoints(look.system)
    if waypoints is None:
        return
    gate = next((w for w in waypoints if w.type == "JUMP_GATE"), None)
    if gate is None:
        look.gate_complete = False
        return
    site = await rt.hq.construction(gate.symbol)
    look.gate = gate.symbol
    look.gate_complete = gate.isUnderConstruction is False or bool(site and site.is_complete)


async def _money(rt: HqRuntime, cfg: ExpandConfig, look: Look) -> None:
    prices = await rt.hq.ship_type_prices(PROBE)
    look.probe_price = min((p.purchase_price for p in prices), default=None)
    look.reserved = await rt.hq.reserved()
    look.window = await rt.hq.ledger_net(look.now - timedelta(seconds=cfg.rate_window), GATE_ACTORS)
    look.long = await rt.hq.ledger_net(look.now - timedelta(seconds=cfg.long_window), GATE_ACTORS)
    look.room = await rt.hq.budget_room("expand:ship", "SHIP")
    traders = await rt.hq.ship_type_prices(cfg.trader_type)
    look.trader_price = min((p.purchase_price for p in traders), default=None)
    look.jumps = (await rt.hq.ledger_net()).get("JUMP", (0, 0))
    look.jump_price = -look.jumps[0] // look.jumps[1] if look.jumps[1] else None


async def _fleet(rt: HqRuntime, look: Look) -> None:
    view = await rt.hq.observation()
    look.ships, look.leased, look.held = view.ships, set(view.leased), set(view.held)
    look.incoming, look.running_kinds = view.incoming, {a.kind for a in view.actors}
    for op in await rt.hq.operations_of("scout"):
        look.scouts += [m.ship for m in op.ships]


async def _exploration(rt: HqRuntime, look: Look) -> None:
    look.operations = await rt.hq.operations_of("explore", finished=True)
    look.running = next((o for o in look.operations if o.status not in ENDED), None)
    if look.running is None:
        return
    if look.running.status != "starting":
        look.running.params = await rt.hq.operation_params(look.running.id)
    look.view = next((v for v in await rt.hq.explorations() if v.actor_id == look.running.id), None)
