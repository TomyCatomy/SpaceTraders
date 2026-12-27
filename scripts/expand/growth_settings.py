"""The investment rules' numbers (docs/design/growth.md). The rules themselves are always on."""
from dataclasses import dataclass


@dataclass(frozen=True)
class GrowthSettings:
    profit_window: float = 14400.0  # profit per freighter ship-hour is measured over this long
    drop_share: float = 0.4  # exploring takes over once it is this far below the best such window
    freighter_idle_seconds: float = 1800.0  # a freighter with no trade under way this long is idle
    idle_share: float = 0.2  # ... and this share of them idle stops all ship investment
    wait_minutes: int = 30  # the window the freighters' requests' average queue wait is read over
    wait_limit: float = 120.0  # ... and above this many seconds all ship investment stops
    payback_share: float = 0.8  # a new freighter must repay at this share of the rate before the reset
    buy_per_hour: int = 3  # freighters bought an hour, at most: this many ...
    buy_share: float = 0.05  # ... or this share of the freighters owned, the higher
    far_jumps: int = 4  # systems this many jumps apart need not wait for each other's purchase
    explore_floor: int = 2_000_000  # an hour of exploring may spend this ...
    explore_share: float = 0.05  # ... or this share of the credits, the higher
    explore_while_buying: bool = True  # exploring keeps that allowance while freighters are bought
    cut_window: float = 7200.0  # shuttles go once freighters out-earned them over this long
    yard_refresh: float = 900.0  # freighter shipyards' prices are read again this often
