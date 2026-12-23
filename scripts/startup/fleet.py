"""What each ship is for: a class from its scan (role, frame, mounts, holds), and the ship types of each class."""
from scripts.startup.api import ShipInfo
from scripts.startup.config import MINER, PROBE, SHUTTLE, SIPHON, SURVEYOR

COMMAND, PROBES, MINERS, SIPHONS, SURVEYORS, HAULERS, OTHER, FEEDERS = (
    "command", "probe", "miner", "siphon", "surveyor", "hauler", "other", "feeder")

TYPE_CLASS = {PROBE: PROBES, MINER: MINERS, SIPHON: SIPHONS, SURVEYOR: SURVEYORS, SHUTTLE: HAULERS,
              "SHIP_LIGHT_HAULER": HAULERS}


def ship_class(ship: ShipInfo) -> str:
    """The command frigate first (it may carry a laser and a surveyor), then by mounts, then by holds."""
    if ship.role == "COMMAND":
        return COMMAND
    if ship.frame == "FRAME_PROBE" or (ship.fuel_capacity == 0 and ship.cargo_capacity == 0 and not ship.mounts):
        return PROBES
    if any(m.startswith("MOUNT_GAS_SIPHON") for m in ship.mounts):
        return SIPHONS
    if any(m.startswith("MOUNT_MINING_LASER") for m in ship.mounts):
        return MINERS
    if ship.can_survey:
        return SURVEYORS
    return HAULERS if ship.cargo_capacity > 0 and ship.fuel_capacity > 0 else OTHER


def ship_order(symbol: str) -> tuple[int, str]:
    """Purchase order of `<AGENT>-<n>` symbols (n is hex live: 9 before A before 10)."""
    return len(symbol), symbol


def by_class(ships: dict[str, ShipInfo], feeders: set[str] = frozenset()) -> dict[str, list[str]]:
    """Ship symbols per class, in purchase order; the gate's `feeders` are a class of their own."""
    out: dict[str, list[str]] = {}
    for symbol in sorted(ships, key=ship_order):
        out.setdefault(FEEDERS if symbol in feeders else ship_class(ships[symbol]), []).append(symbol)
    return out
