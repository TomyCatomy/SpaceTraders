"""
SupplyConstruction: the construction drop-off. Fly a ship to a construction site (a jump gate being built) and supply
what it holds of a material.

`SupplyConstructionState` (kind `construction_supply`, a `DropOffState`, actors/supply/): `ship`, `site` (the
waypoint under construction), `good`, `max_units` (None: as much as the site still needs and the ship holds). It
neither buys nor collects anything: what is not aboard is not supplied. Suppliers `Call` it at the end of the line
(BuildGate, actors/build_gate/).

1. Read the ship (fresh); nothing of the good aboard: DONE. Then the site's construction (fresh, `FetchConstruction`:
   never from the cache, other agents supply it too). With `max_units`, the first read fixes `target`: the
   material's `fulfilled` to stop at.
2. Units to supply: min(units held, required - fulfilled, what the target still allows). None: DONE.
3. Not docked at the site: `Call(TravelState(..., dock=True))`, then read the ship again (the trip may leave FUEL in
   the hold). The supply is made docked (the FakeServer answers 4244 otherwise, as for contract deliveries).
4. Supply (`POST .../construction/supply`), take over the response's construction and cargo, write both back
   (`note_response`: the cached ship's hold, and the cached construction that HQ shows), and look again (step 2).

It claims only the ship: several drop-offs may supply the same site side by side (the server counts each supply).

Crash safety: every decision comes from the cargo and the material's progress as last read, and the cap from the
fixed `target`, never from a counter. After a failed or lost supply reconcile goes back to reading the ship and the
site, so a supply applied unseen shows as cargo and `fulfilled` and is not repeated (a stale view that asks for more
than required answers 4801 and is retried after the same re-read). Fails permanently (ConstructionError) when the
site does not need `good` at all.
"""
from actors.construction.actor import SupplyConstruction
from actors.construction.state import ConstructionError, SupplyConstructionState, SupplyPhase

__all__ = ["ConstructionError", "SupplyConstruction", "SupplyConstructionState", "SupplyPhase"]
