"""The investment rules' numbers (docs/design/growth.md). The rules themselves are always on."""
from dataclasses import dataclass


@dataclass(frozen=True)
class GrowthSettings:
    profit_window: float = 14400.0  # profit per freighter ship-hour is measured over this long
    drop_share: float = 0.15  # this far below the best such window: explore and claim, buy no freighter
    freighter_idle_seconds: float = 1800.0  # a freighter with no trade under way this long is idle
    idle_share: float = 0.2  # ... and this share of them idle stops all ship investment
    wait_minutes: int = 30  # the window the freighters' requests' average queue wait is read over
    wait_limit: float = 120.0  # ... and above this many seconds all ship investment stops
    payback_share: float = 0.8  # a new freighter must repay at this share of the rate before the reset
    buy_per_hour: int = 3  # freighters bought an hour, at most: this many ...
    buy_share: float = 0.05  # ... or this share of the freighters owned, the higher
    spread_count: int = 2  # a new freighter is delivered elsewhere only with more freighters than this ...
    spread_jumps: int = 2  # ... within this many jumps of its seller; else it trades from there
    far_jumps: int = 4  # systems this many jumps apart need not wait for each other's purchase
    explore_budget: int = 100_000 # rule 1: what exploring may spend a period (probes and their jumps) ...
    explore_refill: float = 3600.0  # ... topped up again this often
    explore_drop: int = 100_000 # rule 3: given to exploring once, on top
    explore_topup: bool = True  # leftover earnings go to exploring while no freighter seller is known
    drop_interval: float = 3600.0  # ... at most this often
    shuttle_interval: float = 3600.0  # rule 2: at most one small trader bought in this long
    request_limit: float = 0.9  # ... none above this share of the request limit, and above it shuttles are sold
    request_window: int = 60  # minutes the request share is read over
    shed_count: int = 2  # shuttles sold at once ...
    shed_dormant: float = 3600.0  # ... and then none for this long
    yard_refresh: float = 900.0  # freighter shipyards' prices are read again this often
