"""
Jumping between systems through jump gates.

**JumpTo** (`JumpState(ship, gate)`, kind `jump`): one jump from the gate the ship is at to the connected gate
`gate`. SHIP reads the ship fresh: at `gate` already (a jump whose response was lost) -> DONE; in transit -> wait
for the landing and read again; a reactor cooldown -> wait it out (`busy_until`). With a budget, CREDITS then asks it
for the ANTIMATTER (`funding.py`: a JUMP claim; short, the ship waits at its gate and asks again). Then ORBIT if
docked, and JUMP (`POST /my/ships/{ship}/jump {waypointSymbol}`). The response's nav, cooldown and agent go into the
cache, and the ANTIMATTER bought at the origin gate into the ledger as kind JUMP (runtime/ledger.py). `antimatter`
(credits paid) and `cooldown_until` record the jump. After a failed or interrupted ORBIT or JUMP, reconcile goes back
to SHIP, whose read of the ship's position says whether the jump happened, so it is never repeated. Getting to the
gate and on from the far one is TravelTo's work (`allow_jump`, actors/travel/journey.py).

Links (`links.py`, pure): `JumpLink(origin, dest, antimatter, cooldown)`, one direction of a jump; `link_between`
finds the direct one between two systems (one jump only: the trade job and TravelTo plan no routes through a third
system; planners that ask often pass it `indexed(links)`, a `LinkIndex`); `multi_jump_links` adds paths of several
jumps as one link (costs summed, `jumps`), for the prospect views; `jump_path` lists the direct jumps of the
fewest-jump path between two systems (TravelTo `via`, BuyShips).
`DEFAULT_ANTIMATTER_PRICE` (5,000; about 5,057 live at X1-AN9-I59) where the cache knows no ANTIMATTER price at the
origin gate; `DEFAULT_JUMP_COOLDOWN` (600 s) is an unmeasured guess,
used only where no jump was observed: the jump response's `cooldown.totalSeconds` is cached per pair of systems
(`note_jump_cooldown`, table `jump_cooldowns`) and `jump_cooldown(reader, origin, dest)` (view.py) is the one reader the
planners call (that pair, else the latest of any jump, else the default).

View (`view.py`): `gate_view(reader, system)`: the system's gate, whether it is built (a cached complete construction
read wins over the waypoint list) and each connection with its jump price both ways (HQ `GET
/systems/{system}/jump-gate`); `cached_links(reader, system)`: both directions of every link whose gates are both
known to be built, for the trade planner; `known_links(reader, systems)`: those of several systems.
All read only the cache (filled by `prospect`, scouts and our jumps).
"""
from actors.jump.actor import JumpTo
from actors.jump.links import (
    DEFAULT_ANTIMATTER_PRICE,
    DEFAULT_JUMP_COOLDOWN,
    JumpLink,
    LinkIndex,
    indexed,
    jump_path,
    jump_systems,
    link_between,
    multi_jump_links,
    system_of,
)
from actors.jump.state import JumpPhase, JumpState
from actors.jump.view import (
    GateConnection,
    GateView,
    antimatter_price,
    cached_links,
    gate_building,
    gate_view,
    jump_cooldown,
    known_links,
)

__all__ = [
    "DEFAULT_ANTIMATTER_PRICE", "DEFAULT_JUMP_COOLDOWN", "GateConnection", "GateView", "JumpLink", "JumpPhase",
    "LinkIndex", "indexed",
    "JumpState", "JumpTo", "antimatter_price", "cached_links", "gate_building",
    "gate_view", "jump_cooldown", "jump_path",
    "jump_systems", "known_links", "link_between", "multi_jump_links", "system_of",
]
