"""Ships and the moment the pure expand market tests decide at."""
from datetime import UTC, datetime

from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def ship(symbol: str, system: str, cargo: int = 0) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="TRANSPORT", frame="FRAME_SHUTTLE", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", fuel_capacity=300, cargo_capacity=40, cargo_units=cargo)
