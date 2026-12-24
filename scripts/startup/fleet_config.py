"""How many ships the run works with and what a ship must earn (a base of `StartupConfig`, so `--config` sets them)."""
from dataclasses import dataclass

from scripts.startup.plan_config import PlanSettings


@dataclass(frozen=True)
class FleetSettings(PlanSettings):
    """
    Live (CLBR2212, 20:02): 1 shuttle traded while 8 fed suppliers, and trading is what earns. So side jobs get only
    the ships trading does not need (phases/traders.py), and more ships are bought when trading or feeding want them,
    saved for in the ship fund (ship_fund.py).
    """
    # The trade pool's size is measured, with no cap (sizing.py): every `size_interval` it moves one ship towards
    # what the completed rounds of the last `size_window` pay for.
    size_window: float = 3600.0  # seconds of completed trade rounds looked at
    size_interval: float = 600.0  # seconds between moves of one ship
    size_busy_share: float = 0.8  # the share of its time a trader is taken to trade (the rest: waiting for a route)
    size_floor: float | None = None  # credits/h a trader must add to stay; None: `drone_rate` (other work's worth)
    size_band: float = 0.25  # hysteresis: one more needs floor x (1 + this), one leaves below floor x (1 - this)
    size_min_rounds: int = 10  # fewer completed rounds in the window judge nothing
    # A transport is worth the dumped units it would carry (haul.py). Selling more at a market lowers its price: the
    # share lost on doubling the units sold there (a guess; live, G48 fell 34 -> 27 as our sales there began).
    haul_price_impact: float = 0.5
    # A feed may lose per input unit this share of what the gate material costs above its resting price, at least
    # `feed_loss_per_unit`. Live: FAB_MATS 3,900 against 1,234 while IRON lost 235 a unit: a cap of 200 bought none.
    feed_premium_share: float = 0.25
    # No ship is bought that would not earn its price back before the gate is finished (gate_eta.py), after that
    # before the server reset, and never later than this (payback.py). A shuttle (about 110k) at 20k/h: 5.5 h.
    ship_payback_hours: float = 12.0
    rate_caution: float = 0.75  # of the measured credits/h per ship that one more is taken to make (a guess)
    eta_caution: float = 0.75  # of the gate's estimated hours left that count (deliveries speed up: a guess)
    eta_window: float = 14_400.0  # seconds of deliveries the gate's pace is measured over
    eta_min_span: float = 3_600.0  # ... and at least this many
    ship_rate_default: float = 20_000.0  # net credits/h of a 40-hold trader, unmeasured (live: 16-60k)
    drone_rate: float = 6_000.0  # net credits/h of a mining or siphon drone (live: 5-8k)
    feed_haulers_max: int = 8  # feeding ships at most, also while an input is scarce
    # What feeding can save is a part of what the rest of a material costs, so a chain is fed only while that rest is
    # worth this much (units x resting price). Feeding lowers a price by a quarter at best, so under 200k it saves
    # less than 50k while it ties 3-5 ships up for hours that earn more trading. Live: ADVANCED_CIRCUITRY 24 x 3,675
    # = 88k (stop), FAB_MATS 842 x 1,234 = 1.04M (feed on). Inputs another material needs are fed on.
    feed_min_value: int = 200_000
    contract_borrow: int = 0  # pool ships a contract may borrow as buyers: they earn more trading
