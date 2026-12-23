"""The HALCYON fleet: each ship's type, place and, for those under way, where to and how long it still takes."""
from datetime import timedelta

from scripts.ui_demo.world.geography import HOME, OTHER
from scripts.ui_demo.world.specs import SPECS

# suffix, type, waypoint (home system unless given in full), status, cargo
PARKED = [
    ("2", "SHIP_PROBE", "A1", "DOCKED", {}), ("3", "SHIP_PROBE", "B7", "DOCKED", {}),
    ("5", "SHIP_PROBE", "A2", "DOCKED", {}), ("6", "SHIP_PROBE", "C40", "DOCKED", {}),
    ("7", "SHIP_MINING_DRONE", "H53", "IN_ORBIT", {"IRON_ORE": 6}),
    ("8", "SHIP_MINING_DRONE", "H53", "IN_ORBIT", {"COPPER_ORE": 9, "IRON_ORE": 3}),
    ("9", "SHIP_MINING_DRONE", "H53", "IN_ORBIT", {}), ("A", "SHIP_SIPHON_DRONE", "F48", "IN_ORBIT", {}),
    ("B", "SHIP_SIPHON_DRONE", "F48", "IN_ORBIT", {"HYDROCARBON": 8}),
    ("C", "SHIP_SURVEYOR", "H53", "IN_ORBIT", {}), ("D", "SHIP_LIGHT_HAULER", "H53", "IN_ORBIT", {"IRON_ORE": 31}),
    ("F", "SHIP_LIGHT_HAULER", "A1", "DOCKED", {}), ("12", "SHIP_LIGHT_HAULER", "B7", "DOCKED", {}),
    ("15", "SHIP_LIGHT_SHUTTLE", "A4", "DOCKED", {}), ("16", "SHIP_EXPLORER", "A1", "IN_ORBIT", {}),
    ("17", "SHIP_LIGHT_SHUTTLE", "C39", "DOCKED", {}), ("18", "SHIP_SURVEYOR", "A4", "IN_ORBIT", {}),
    ("1A", "SHIP_LIGHT_SHUTTLE", f"{OTHER}-B2", "DOCKED", {"MEDICINE": 12}),
    ("1B", "SHIP_SURVEYOR", "A1", "IN_ORBIT", {}),
]
# suffix, type, from, to, minutes left, cargo
UNDER_WAY = [
    ("1", "SHIP_COMMAND", "D43", "A1", 2.2, {}),
    ("4", "SHIP_PROBE", "A1", "F49", 4.5, {}),
    ("E", "SHIP_LIGHT_HAULER", "F49", "H53", 3.4, {}),
    ("10", "SHIP_LIGHT_HAULER", "B7", "J60", 7.8, {"FAB_MATS": 80}),
    ("11", "SHIP_LIGHT_HAULER", "E46", "G52", 5.6, {"EQUIPMENT": 40}),
    ("13", "SHIP_LIGHT_HAULER", "A2", "I55", 16.0, {}),
    ("14", "SHIP_LIGHT_SHUTTLE", "F50", "I55", 11.5, {"ADVANCED_CIRCUITRY": 20}),
    ("19", "SHIP_PROBE", f"{OTHER}-I9", f"{OTHER}-A1", 27.0, {}),
]


def add_fleet(server) -> None:
    for suffix, type, where, status, cargo in PARKED:
        _ship(server, suffix, type, where, status=status, cargo=dict(cargo))
    for suffix, type, origin, dest, minutes, cargo in UNDER_WAY:
        ship = _ship(server, suffix, type, dest, status="IN_TRANSIT", cargo=dict(cargo))
        now = server.clock.now()
        ship.origin, ship.arrival = _full(origin), now + timedelta(minutes=minutes)
        ship.departure = now - timedelta(minutes=minutes / 2 + 1)


def _full(waypoint: str) -> str:
    return waypoint if waypoint.startswith("X1-") else f"{HOME}-{waypoint}"


def _ship(server, suffix: str, type: str, where: str, **kwargs):
    spec = {k: list(v) if isinstance(v, tuple) else v for k, v in SPECS[type].items()}
    fuel = round(spec["fuel_capacity"] * 0.8) if len(suffix) > 1 else spec["fuel_capacity"]
    return server.add_ship(f"{server.agent_symbol}-{suffix}", _full(where), fuel=fuel, **spec, **kwargs)
