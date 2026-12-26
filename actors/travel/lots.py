"""A lot: goods bought along a trip (actors/along) that are still aboard, and where they are to be sold."""
from pydantic import BaseModel


class Lot(BaseModel):
    good: str
    units: int
    sell_at: str
    bought_at: str


def lot_units(lots: list[Lot]) -> int:
    return sum(lot.units for lot in lots)


def clamp_lots(lots: list[Lot], held: dict[str, int]) -> list[Lot]:
    """`lots` cut to what the hold really has of each good."""
    left, out = dict(held), []
    for lot in lots:
        units = min(lot.units, left.get(lot.good, 0))
        if units > 0:
            left[lot.good] -= units
            out.append(lot.model_copy(update={"units": units}))
    return out
