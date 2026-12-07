"""
NavigateTo: get a ship to a waypoint in the same system, optionally docking and refuelling on arrival.

Reused by other actors via `Call(NavigateState(...), then=...)`. It does a single hop; multi-hop routes (needed when
the destination is out of fuel range) are TravelTo's (actors/travel.py).

Flight mode: the hop flies in `flight_mode` (CRUISE unless asked). The ship's mode persists across navigates, so
before navigating the hop sets it (PATCH nav, its own step) unless the ship is known to be in that mode already:
`ship_mode` is the ship's mode as last seen (from the caller, the orbit response or reconcile's GET); unknown counts
as different, so a hop never flies in a mode left behind by an earlier trip. Setting the mode is idempotent, and
reconcile re-reads it from the ship, so a crash between setting it and navigating just sets it again or skips ahead.

Cargo fuel (planned by TravelTo): on arrival, after any market refuel, the hop may buy FUEL into the hold until it
holds `buy_fuel_to` units (reading the market once for FUEL's trade volume, then one purchase per step), or move FUEL
from the hold into the tank until the hold is down to `cargo_fuel_to` units (one `refuel(fromCargo=True)` of whole
units). Both targets are absolute counts of FUEL in the hold, so a step repeated after a crash, or reconcile's fresh
read of the cargo, never buys or moves twice. A hop never does both (FUEL is bought where it is sold and moved where
it is not).
"""
from actors.navigate.actor import NavigateTo
from actors.navigate.state import NavigatePhase, NavigateState, cargo_fuel

__all__ = [
    "NavigatePhase", "NavigateState", "NavigateTo", "cargo_fuel",
]
