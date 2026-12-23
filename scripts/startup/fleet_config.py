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
    # While every pool ship is busy and trading pays, buy one more trader, up to this many ships trading at once
    # (a guess: more would press the same routes; a ship lent to the gate does not trade and is replaced).
    trade_ships_max: int = 12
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
