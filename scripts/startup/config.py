"""The startup script's decisions as named constants: one `StartupConfig`, every default justified by a live number."""
from dataclasses import asdict, dataclass, field, fields
from typing import Any

PROBE, MINER, SURVEYOR = "SHIP_PROBE", "SHIP_MINING_DRONE", "SHIP_SURVEYOR"
SIPHON, SHUTTLE = "SHIP_SIPHON_DRONE", "SHIP_LIGHT_SHUTTLE"

# What a ship of each type cost live (journal docs/live-runs/clbr234646.md, and the BuyShips check in X1-DG43): used
# only until a shipyard read puts a real price in the cache. Each purchase raises the price a little.
PRICE_ESTIMATES = {
    PROBE: 25_000,  # 23,000-27,000 (rises with each one bought)
    MINER: 44_000,  # 40,000-44,000 (42,931 in X1-DG43)
    SURVEYOR: 27_000,  # 26,811
    SIPHON: 44_000,  # about a mining drone's
    SHUTTLE: 110_000,  # 105,000-110,000 (109,252); 40 cargo, the best cargo per credit
}


@dataclass(frozen=True)
class StartupConfig:
    """
    Every threshold the controller decides with. The live numbers behind the defaults (agent CLBR234646):

    - Contracts with the command frigate alone earned about 330-420k credits/h (net +177,875 in the first 37 min);
      they are the income everything else is bought from, so they start at once and are never interrupted.
    - A fresh agent starts with about 175-180k credits. `contract_reserve` (100k) stays untouched by ship purchases:
      a contract buys its goods up front (the FOOD contract netted +104,544 on a few tens of thousands spent).
    - Probes are cheap (23-27k) and make purchases immediate: one parked at each shipyard we buy from (`stay`; at most
      `parked_probes_max`, X1-AN9 had 3 yards), plus `scout_probes` keeping prices fresh (`scout`).
    - Extraction fleet (the shape running live): 2 mining drones in one operation, 1 siphon drone, 1 surveyor, a
      store ship per site and transports. Drones net about 5-8k/h each (journal "Decisions"): they never pay for the
      gate, so they come after the probes and only above the reserve.
    - The gate cost 1,171,428 live (FAB_MATS 335 units at 1,270-2,784, ADVANCED_CIRCUITRY 79 at 5,912-8,555) and took
      about 2 h of running with 3 shuttles. A price cap of 2,000 stalled it for 30 min (our own buying lifted FAB_MATS
      from 1,270 to 2,003), so by default no cap: BuildGate pays at most the known price x 1.25 each round.
    """
    target_credits: int = 1_000_000  # spare cash to reach once the gate is complete (the CLI's --target-credits)
    contract_reserve: int = 100_000  # ship purchases never leave fewer credits than this
    parked_probes_max: int = 3  # shipyards that get a parked probe
    scout_probes: int = 1  # probes that scout markets besides the parked ones
    miners: int = 2  # SHIP_MINING_DRONE, both extractors of one mining site
    siphons: int = 1  # SHIP_SIPHON_DRONE, the extractor of a gas giant site
    surveyors: int = 1  # SHIP_SURVEYOR: surveys candidates first, then keeps the mining site's surveys valid
    min_surveys: int = 1  # valid surveys in the system before the mining site is ranked and started
    stores: int = 2  # SHIP_LIGHT_SHUTTLE parked at the sites as stores (one per site)
    transports: int = 1  # SHIP_LIGHT_SHUTTLE carrying the sites' output to market
    extraction_drift: bool = False  # sites farther than the tank from fuel: fly there keeping only DRIFT fuel
    extraction_wait: float = 3600.0  # seconds to try starting the extraction before going on without it
    gate_buyers: int = 2  # SHIP_LIGHT_SHUTTLE bought for the gate (BuildGate's buyers; live 3 shuttles, about 2 h)
    gate_start_credits: int = 400_000  # start BuildGate at this many credits (it spends only above gate_reserve)
    gate_reserve: int = 100_000  # BuildGate never spends below this (BuildGate's default, as live)
    gate_max_unit_price: dict[str, int] | int | None = None  # None: known price x 1.25 per round (see above)
    earn_trade: bool = True  # after the gate, the gate's shuttles trade (rule `trade`) while contracts go on
    trade_reserve: int = 100_000  # credit_reserve of those trades
    buy_retry: float = 300.0  # seconds before a purchase of the same type is tried again
    gate_retry: float = 600.0  # seconds before BuildGate is started again after it ended with the gate unfinished
    fetch_retry: float = 60.0  # seconds before a one-off read (waypoints, shipyard, agent) is started again
    tick_seconds: float = 60.0  # the controller looks at the game at least this often (and on every actor finishing)
    agent_refresh: float = 600.0  # re-read the agent (credits) when the cached one is older than this
    sample_every: float = 600.0  # a credits sample in the report this often
    rescan_seconds: float = 600.0  # the dispatcher's rescan period
    price_estimates: dict[str, int] = field(default_factory=lambda: dict(PRICE_ESTIMATES))

    def extraction_fleet(self) -> list[tuple[str, int]]:
        """What the FLEET phase buys, in this order (the order is the priority when money runs short)."""
        return [(MINER, self.miners), (SURVEYOR, self.surveyors), (SIPHON, self.siphons),
                (SHUTTLE, self.stores + self.transports)]

    def wanted_types(self) -> set[str]:
        return {PROBE, SHUTTLE} | {t for t, n in self.extraction_fleet() if n > 0}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "StartupConfig":
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(values) - known)
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        return cls(**values)
