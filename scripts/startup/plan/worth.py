"""Whether a load fed to a maker pays (pure): its sale less its purchase and the CRUISE fuel of the round trip."""
import math

FUEL_PRICE = 100  # credits per market unit of FUEL when none is known
FUEL_UNIT = 100  # ship fuel in one market unit of FUEL


def load_profit(sell: int, buy: int, load: int, distance: float, fuel_price: int = FUEL_PRICE) -> float:
    """Credits one load of `load` units makes (negative: loses), bought at `buy` (0: mined), sold at `sell`."""
    fuel = 2 * max(1, round(distance)) * fuel_price / FUEL_UNIT if distance else 0.0
    return (sell - buy) * load - math.ceil(fuel)
