"""The gate plan's data: per gate material its maker market and the inputs that maker needs."""
from datetime import datetime

from pydantic import BaseModel

EXTRACT, BUY, AUTO = "extract", "buy", "auto"  # AUTO: a feed that mines and buys


class Maker(BaseModel):
    """A market that exports a gate material, as last read (supply and price only where a ship was)."""
    market: str
    supply: str | None = None  # SCARCE ... ABUNDANT
    activity: str | None = None
    price: int | None = None  # its purchase price (what we pay)


class InputPlan(BaseModel):
    good: str
    maker: Maker | None = None  # the market making it (a BUY input: its own raw inputs are fed there)
    source: str  # EXTRACT: a raw good only mining/siphoning yields; BUY: a good some market makes (we cannot refine)


class MaterialPlan(BaseModel):
    good: str
    units: int  # still needed
    maker: Maker | None = None  # None: no market exporting it is known (yet)
    inputs: list[InputPlan] = []  # what the maker imports to make it (the supply chain)
    resting: int | None = None  # the lowest recent price (before our buying)


class GatePlan(BaseModel):
    """What the gate needs and where it comes from. No schedule yet (units/hour is the next step)."""
    built_at: datetime
    gate: str
    materials: list[MaterialPlan]

    def unknown_makers(self) -> list[str]:
        return [m.good for m in self.materials if m.maker is None]

    def materials_inputs(self) -> list[InputPlan]:
        return [i for m in self.materials for i in m.inputs]

    def inputs(self) -> dict[str, str]:
        """Every input good of the plan -> its source."""
        return {i.good: i.source for m in self.materials for i in m.inputs}

    def text(self) -> str:
        parts = [f"{m.good} x{m.units} at {m.maker.market if m.maker else '?'} "
                 f"({m.maker.supply if m.maker else '?'}) <- {', '.join(f'{i.good}[{i.source}]' for i in m.inputs)}"
                 for m in self.materials]
        return "; ".join(parts)
