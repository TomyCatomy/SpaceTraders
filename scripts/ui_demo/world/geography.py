"""The two systems' waypoints: (name, type, x, y, market, traits). Orbiting ones share their planet's coordinates."""
import math
import random

HOME, OTHER = "X1-KV42", "X1-ZQ7"
GATE = f"{HOME}-I55"
RESTRICTED = f"{HOME}-XC3"  # an unstable asteroid: the DemoServer refuses to navigate there

# name, type, x, y, has a market, traits
PLANETS = [
    ("A1", "PLANET", 12, -8, True, ["TEMPERATE", "HIGH_POPULATION"]), ("A2", "MOON", 12, -8, True, ["BARREN"]),
    ("A3", "MOON", 12, -8, False, ["FROZEN"]), ("A4", "ORBITAL_STATION", 12, -8, True, ["OUTPOST"]),
    ("B7", "PLANET", -26, 19, True, ["VOLCANIC", "INDUSTRIAL"]), ("B8", "MOON", -26, 19, True, ["ROCKY"]),
    ("C39", "PLANET", 38, 31, True, ["OCEAN"]), ("C40", "ORBITAL_STATION", 38, 31, True, ["MILITARY_BASE"]),
    ("D43", "PLANET", -44, -33, True, ["JUNGLE"]), ("D44", "MOON", -44, -33, False, ["SWAMP"]),
    ("E46", "PLANET", 55, -21, True, ["ROCKY", "COMMON_METAL_DEPOSITS"]),
    ("F48", "GAS_GIANT", -82, 94, False, []), ("F49", "ORBITAL_STATION", -82, 94, True, ["OUTPOST"]),
    ("F50", "MOON", -82, 94, True, ["FROZEN"]), ("G51", "GAS_GIANT", 148, -136, False, []),
    ("G52", "MOON", 148, -136, True, ["BARREN"]), ("H53", "ENGINEERED_ASTEROID", -16, -22, False,
                                                     ["COMMON_METAL_DEPOSITS", "STRIPPED"]),
    ("XC3", "ASTEROID", 25, 8, False, ["RADIOACTIVE"]), ("K88", "FUEL_STATION", 160, 72, True, []),
    ("K89", "FUEL_STATION", -168, -92, True, []), ("K90", "FUEL_STATION", -300, 108, True, []),
    ("K91", "FUEL_STATION", 232, -204, True, []), ("J60", "ASTEROID_BASE", 322, 96, True, ["TRADING_HUB"]),
    ("I55", "JUMP_GATE", -512, 178, True, []),
]
DEPOSITS = ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "ALUMINUM_ORE", "QUARTZ_SAND", "SILICON_CRYSTALS", "ICE_WATER"]
GASES = ["LIQUID_HYDROGEN", "HYDROCARBON", "LIQUID_NITROGEN"]
BELT_TRAITS = ["COMMON_METAL_DEPOSITS", "MINERAL_DEPOSITS", "PRECIOUS_METAL_DEPOSITS", "RARE_METAL_DEPOSITS"]


def belt(count: int = 26) -> list[tuple]:
    """`count` asteroids in a ring of radius 300-400, deterministic."""
    rng = random.Random(42)
    out = []
    for n in range(count):
        angle, radius = 2 * math.pi * n / count + rng.uniform(-0.09, 0.09), rng.uniform(300, 400)
        x, y = round(radius * math.cos(angle)), round(radius * math.sin(angle))
        out.append((f"B{n + 9}" if n < 13 else f"BA{n}", "ASTEROID", x, y, False, [rng.choice(BELT_TRAITS)]))
    return out


OTHER_WAYPOINTS = [
    ("A1", "PLANET", -6, 14, True, ["ROCKY"]), ("A2", "MOON", -6, 14, False, []),
    ("B2", "PLANET", 41, -17, True, ["TEMPERATE"]), ("C3", "GAS_GIANT", -93, -40, False, []),
    ("C4", "ORBITAL_STATION", -93, -40, True, []), ("D5", "ASTEROID", 210, 160, False, ["MINERAL_DEPOSITS"]),
    ("E6", "ASTEROID", -260, 190, False, ["COMMON_METAL_DEPOSITS"]), ("I9", "JUMP_GATE", 402, -310, True, []),
]
