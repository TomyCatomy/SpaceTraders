"""
Prospecting the systems our jump gate reaches, without sending a ship (stage 1 of trading beyond the home system).

`ProspectSystems` (`ProspectState(system)`, kind `prospect`, BACKGROUND priority, claims nothing) reads into the
cache: the home system's waypoints (its JUMP_GATE), the gate's connections (`FetchJumpGate`), what the gate still
needs if it is under construction (`FetchConstruction`, kept on the state as `construction`), then each connected
system's waypoints (its own gate's construction status in `neighbour_gates`) and every one of its markets. Market
listings need no ship there, prices do; static reads are taken from the cache up to STATIC_MAX_AGE old, so a rerun
is nearly free. A gate under construction can be read but not jumped through (4256 / 4262).

`system_prospects(reader, home, now, ship)` (view.py, from the cache) and `prospect` (score.py, pure) guess what
trading there might earn from the listings alone, priced at the typical prices we know (score.py explains the
model and its limits); HQ serves it at `GET /systems/{system}/prospects`. `plan_routes` (score.py) is how every
prospect prices routes with `plan_trades`.

`opportunities/` (read the package's docstring): the same planners over every known system with real cached prices,
as ranked trade routes (within and between systems, net of jumps), extraction sites and ship prices (HQ `GET
/prospects*`).
"""
from actors.prospect.actor import ProspectSystems
from actors.prospect.opportunities import Prospecting
from actors.prospect.score import ShipSpec, SystemProspect, plan_routes, prospect, typical_prices
from actors.prospect.state import ProspectPhase, ProspectState
from actors.prospect.view import system_prospects

__all__ = [
    "ProspectPhase", "ProspectState", "ProspectSystems", "Prospecting", "ShipSpec", "SystemProspect", "plan_routes",
    "prospect", "system_prospects", "typical_prices",
]
