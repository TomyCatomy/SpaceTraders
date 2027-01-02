"""The thresholds of earning that both scripts decide with (a base of each script's config, so `--config` sets them)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class EarnSettings:
    # The trade pool's size is measured, with no cap (sizing.py): every `size_interval` it moves one ship towards
    # what the completed rounds of the last `size_window` pay for.
    size_window: float = 3600.0  # seconds of completed trade rounds looked at
    size_interval: float = 600.0  # seconds between moves of one ship
    size_busy_share: float = 0.8  # the share of its time a trader is taken to trade (the rest: waiting for a route)
    size_floor: float | None = None  # credits/h a trader must add to stay; None: `drone_rate` (other work's worth)
    size_band: float = 0.25  # hysteresis: one more needs floor x (1 + this), one leaves below floor x (1 - this)
    size_min_rounds: int = 10  # fewer completed rounds in the window judge nothing
    min_rate_span: float = 1800.0  # a measured rate counts only over at least this many (ship-)seconds
    trade_quote_factor: float = 0.5  # trading's quote before any pool earnings exist: the planner's best route x this
    # Live: the planner quoted 736,832/h but trading measured 97,930/h (contracts 174,078/h): the quote ignores our own
    # price impact and travel, so it is capped near what trading measured.
    trade_quote_cap: float = 150_000.0  # trading's quoted rate (after the factor) never exceeds this per hour
    # No ship is bought that would not earn its price back before the gate is finished (gate_eta.py), after that
    # before the server reset, and never later than this (payback.py). A shuttle (about 110k) at 20k/h: 5.5 h.
    ship_payback_hours: float = 12.0
    # A transport is worth the dumped units it would carry (haul.py). Selling more at a market lowers its price: the
    # share lost on doubling the units sold there (a guess; live, G48 fell 34 -> 27 as our sales there began).
    haul_price_impact: float = 0.5
    drone_rate: float = 6_000.0  # net credits/h of a mining or siphon drone (live: 5-8k)
