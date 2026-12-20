"""The startup script's decisions as named constants: one `StartupConfig`, every default justified by a live number."""
from dataclasses import asdict, dataclass, field, fields
from typing import Any

PROBE, MINER, SURVEYOR = "SHIP_PROBE", "SHIP_MINING_DRONE", "SHIP_SURVEYOR"
SIPHON, SHUTTLE = "SHIP_SIPHON_DRONE", "SHIP_LIGHT_SHUTTLE"
HAULER = "SHIP_LIGHT_HAULER"

# What a ship of each type cost live (journal docs/live-runs/clbr234646.md, and the BuyShips check in X1-DG43): used
# only until a shipyard read puts a real price in the cache. Each purchase raises the price a little.
PRICE_ESTIMATES = {
    PROBE: 25_000,  # 23,000-27,000 (rises with each one bought)
    MINER: 44_000,  # 40,000-44,000 (42,931 in X1-DG43)
    SURVEYOR: 27_000,  # 26,811
    SIPHON: 44_000,  # about a mining drone's
    SHUTTLE: 110_000,  # 105,000-110,000 (109,252); 40 cargo, the best cargo per credit
    HAULER: 300_000,  # a guess: about 80 cargo; only used if a shipyard that sells it was never read priced
}

# The hold of each cargo ship type, for shipyard reads that do not show module capacities (the shuttle's 40 is
# measured live; the hauler's is a guess, replaced by the module capacities whenever the read shows them).
CARGO_ESTIMATES = {SHUTTLE: 40, HAULER: 80}


@dataclass(frozen=True)
class StartupConfig:
    """
    Every threshold the controller decides with. The live numbers behind the defaults (agent CLBR234646):

    - Contracts with the command frigate alone earned about 330-420k credits/h (net +177,875 in the first 37 min);
      they are the income everything else is bought from, so they start at once and are never interrupted.
    - A fresh agent starts with about 175-180k credits. `contract_reserve` (40k) stays untouched by ship purchases:
      a contract buys its goods up front (the FOOD contract netted +104,544 on a few tens of thousands spent). It
      was 100k, which stalled purchases for hours: early income is only about 10-40k/h (a bad week's contracts:
      19.7k in 40 min, +10k/h net), so a 100k reserve is a 3-10 h wait for the next ship. 40k still covers one
      contract's goods up front.
    - Trading (the TRADE phase): contracts alone paid little some weeks (+10k/h net), while trading earned well while
      its routes were fresh and then wore down (3-4 shuttles made about 20-25k/h together once worn down, so about
      6k/h per shuttle). `trade_ships` (5) cargo ships trade in one pool from early on, and the command ship goes
      where the measured net per hour is higher (`choice.py`): contracts were 420k/h another week.
    - Probes are cheap (23-27k) and make purchases immediate: one parked at each shipyard we buy from (`stay`; at most
      `parked_probes_max`, X1-AN9 had 3 yards), plus as many scouting probes as keep every market re-read within
      `scout_refresh` (`scout`; `scouting.py`, from `scout_probes` up to `scout_probes_max`).
    - Extraction fleet (the shape running live): 2 mining drones in one operation, 1 siphon drone, 1 surveyor, a
      store ship per site and transports. Drones net about 5-8k/h each (journal "Decisions"): they never pay for the
      gate, so they come after the probes and only above the reserve.
    - The gate cost 1,171,428 live (FAB_MATS 335 units at 1,270-2,784, ADVANCED_CIRCUITRY 79 at 5,912-8,555) and took
      about 2 h of running with 3 shuttles. A price cap of 2,000 stalled it for 30 min (our own buying lifted FAB_MATS
      from 1,270 to 2,003), so by default no cap: BuildGate pays at most the known price x 1.25 each round.
    - The next gate's ~800 FAB_MATS were bought in one burst in the GATE phase: our buying drove FAB_MATS from its
      resting 1,391 to 2,400+ (x1.7) within an hour. Hence the trickle (phases/trickle.py): from FLEET on BuildGate
      runs alongside growth, within the `gate_*` fields below.
    """
    target_credits: int = 1_000_000  # spare cash to reach once the gate is complete (the CLI's --target-credits)
    # The budget (docs/design/budget.md) ranks the spenders; these reserves are what each leaves untouched:
    # `contract_reserve` is the `keep` of ship claims (a purchase never leaves fewer credits than this),
    # `trade_reserve` is the budget's `working_cash` and the pool's credit_reserve, `gate_reserve` the gate's `keep`.
    # A contract's goods are not behind any reserve: they are the first claim (a ship order waits for them).
    contract_reserve: int = 40_000  # ship purchases never leave fewer credits than this (justified above)
    trade_ships: int = 5  # cargo ships bought into the trade pool in the TRADE phase (0: no TRADE phase)
    cargo_type: str | None = None  # the cargo ship type to buy; None: the best credits/h per credit among those sold
    cargo_estimates: dict[str, int] = field(default_factory=lambda: dict(CARGO_ESTIMATES))
    # From FLEET on, a cargo ship that left the trade pool for good (taken into the extraction, lost) is bought again
    # (phases/refill.py); loans do not count as leaving. The phase's own purchases come first: FLEET waits for the
    # extraction fleet, and in GATE the refill keeps `gate_reserve` untouched (BuildGate buys above it).
    pool_refill: bool = True
    # Transports the extraction takes out of the trade pool. 0: the stores and transports are all bought (the trade
    # pool is never touched; live, taking pool ships made the refill buy a 328k hauler). Taken ships cut the pool's
    # target (`Progress.pool_target_cut`), so the refill does not buy them back.
    pool_transports: int = 0
    # Contracts or trading for the command ship (choice.py). Rates are net credits per hour.
    choice_window: float = 7200.0  # seconds of ledger the measured rates look back over (live contracts: ~15 min each)
    min_rate_span: float = 1800.0  # a measured rate counts only over at least this many (ship-)seconds
    trade_quote_factor: float = 0.5  # trading's quote before any pool earnings exist: the planner's best route x this
    # Live: the planner quoted 736,832/h, the command ship switched to trading, which then measured 97,930/h against
    # contracts' 174,078/h, and it switched back (a contract round lost). The quote is optimistic (it ignores our own
    # price impact and travel), so it is capped at about what trading measured there, and choice.py never lets a
    # quote take the ship from measured contracts.
    trade_quote_cap: float = 150_000.0  # trading's quoted rate (after the factor) never exceeds this per hour
    contract_hours: float = 0.25  # how long one contract is assumed to take: its expected_margin / this = its rate
    switch_ratio: float = 1.25  # the other choice must be ahead by this factor to switch (no flapping)
    contract_retry: float = 7200.0  # seconds of trading before one contract is tried again (they vary week to week)
    parked_probes_max: int = 8  # shipyards that get a parked probe (one per yard we buy from; a system has a few)
    scout_probes: int = 1  # the fewest probes that scout markets besides the parked ones (the floor)
    # How often every market is re-read at the most. BuildGate and the planners trust a price only within an hour
    # (`price_max_age` 1 h), so a re-read every half hour keeps one missed read from making every price stale. Live
    # (X1-QN15: 30 markets, 3 yards): the one scout probe came round only every few hours, the only FAB_MATS price was
    # 4 h old and the gate bought nothing for 4 h. `scouts_for` (scouting.py) takes the fewest probes whose balanced
    # shares (actors/scout/split.py) have no rotation longer than this.
    scout_refresh: float = 1800.0
    scout_probes_max: int = 12  # at most this many scouting probes (25k each), whatever the system's size
    miners: int = 2  # SHIP_MINING_DRONE, both extractors of one mining site
    siphons: int = 1  # SHIP_SIPHON_DRONE, the extractor of a gas giant site
    surveyors: int = 1  # SHIP_SURVEYOR: surveys candidates first, then keeps the mining site's surveys valid
    min_surveys: int = 1  # valid surveys in the system before the mining site is ranked and started
    stores: int = 2  # SHIP_LIGHT_SHUTTLE parked at the sites as stores (one per site)
    transports: int = 1  # SHIP_LIGHT_SHUTTLE carrying the sites' output to market
    extraction_drift: bool = True  # a site no ship cruises to (tank too small for the escape): drift there, last
    extraction_site_params: dict[str, dict[str, Any]] = field(default_factory=dict)  # by mode: crew.SITE_PARAMS
    extraction_wait: float = 3600.0  # seconds to try starting the extraction before going on without it
    gate_buyers: int = 2  # buyers of the gate: shuttles bought for it (live 3, about 2 h), or borrowed from the pool
    gate_start_credits: int = 400_000  # start BuildGate at this many credits (it spends only above gate_reserve)
    gate_reserve: int = 100_000  # BuildGate never spends below this (BuildGate's default, as live)
    gate_max_unit_price: dict[str, int] | int | None = None  # None: known price x 1.25 per round (see above)
    # The trickle. Share 25 %: growth keeps 75 % of the net (the budget ranks ship purchases above the gate anyway),
    # and the market recovers between lots. Premium 1.15: a few lots (about +0.1 %/unit live: 1,391 -> 2,400 over 800
    # units) stay under 1,600. Window = `scout_refresh`: one price read steers one allowance. Resting window 12 h: the
    # market recovers over hours, so its lowest price in half a day is where it rests. Borrow 1: one pool ship.
    gate_trickle: bool = True  # run BuildGate alongside growth from FLEET on (False: only in the GATE phase)
    gate_trickle_share: float = 0.25  # of the measured net credits per hour (contracts + the pool's trading)
    gate_trickle_premium: float = 1.15  # the first stage's cap, x the resting price
    gate_trickle_borrow: int = 1  # pool ships the trickle may borrow
    gate_trickle_window: float = 1800.0  # seconds between allowance refreshes (a stage change: at once)
    gate_resting_window: float = 12 * 3600.0  # the resting price: the lowest priced read this many seconds back
    # (credits, cap x resting price); GATE takes the highest. Resting 1,391, seen up to 2,784: x1.4 = 1,950 (under the
    # 2,000 that stalled the last gate), x1.75 = 2,430 (where the burst peaked), x2.2 = 3,060 (above all seen).
    gate_stages: tuple[tuple[int, float], ...] = ((250_000, 1.4), (500_000, 1.75), (1_000_000, 2.2))
    earn_trade: bool = True  # after the gate, the gate's shuttles trade in a pool contracts borrow from
    trade_reserve: int = 40_000  # credit_reserve of the pool's trades and the budget's working_cash (the cash trading
    # compounds from while a contract's goods are not fully funded: as the purchases, little cash sits idle)
    buy_retry: float = 300.0  # seconds before a purchase of the same type is tried again
    gate_retry: float = 600.0  # seconds before BuildGate is started again after it ended with the gate unfinished
    fetch_retry: float = 60.0  # seconds before a one-off read (waypoints, shipyard, agent) is started again
    tick_seconds: float = 60.0  # the controller looks at the game at least this often (and on every actor finishing)
    agent_refresh: float = 600.0  # re-read the agent (credits) when the cached one is older than this
    sample_every: float = 600.0  # a credits sample in the report this often
    rescan_seconds: float = 600.0  # the dispatcher's rescan period
    price_estimates: dict[str, int] = field(default_factory=lambda: dict(PRICE_ESTIMATES))

    def extraction_fleet(self, pooled: bool = True) -> list[tuple[str, int]]:
        """What the FLEET phase buys, in this order (the order is the priority when money runs short). Shuttles: the
        stores and the transports a trade pool does not give (`pool_share`; `pooled`: whether one trades)."""
        return [(MINER, self.miners), (SURVEYOR, self.surveyors), (SIPHON, self.siphons),
                (SHUTTLE, self.stores + self.transports - self.pool_share(pooled))]

    def pool_share(self, pooled: bool = True) -> int:
        """Transports the extraction takes from the trade pool (none when nothing trades)."""
        return min(self.transports, self.pool_transports) if pooled and self.trade_ships > 0 else 0

    def wanted_types(self) -> set[str]:
        cargo = {self.cargo_type} if self.cargo_type else set()
        return {PROBE, SHUTTLE} | cargo | {t for t, n in self.extraction_fleet() if n > 0}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "StartupConfig":
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(values) - known)
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        return cls(**values)
