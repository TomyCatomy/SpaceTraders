"""What goes into the planner and what comes out."""
from dataclasses import dataclass

from scripts.startup.rates import Rates


@dataclass(frozen=True)
class Situation:
    needs: dict[str, int]  # units still to supply per gate material
    credits: int
    reserve: int  # cash never spent below
    rates: Rates
    pool_ships: int | None = None  # trade pool before borrowing; None: the size the trade rate was measured at
    owned_traders: int = 0  # of the current rule's extra traders, those already bought
    owned_shuttles: int = 0  # feed shuttles already owned: they feed at no purchase price
    rule: "Settings | None" = None  # the rule in force, less the ships already bought; None: the planner's copy


@dataclass(frozen=True)
class LeaderRule:
    """The current rule's ceilings: `lead` for the material with most units left, `other` for the rest."""
    lead: float
    other: float


@dataclass(frozen=True)
class Settings:
    ceilings: dict[str, float] | LeaderRule  # price ceiling per material, as a multiple of its resting price
    buyers: int  # pool ships borrowed to buy for the gate (they stop earning)
    traders: int  # trade ships to buy
    shuttles: int  # feed shuttles to buy


@dataclass(frozen=True)
class Forecast:
    hours: float | None  # to a complete gate; None: not within the horizon, or not knowable
    spend: int  # gate materials, ships and feeding losses
    lowest_cash: int
    left: int = 0  # units still missing where the simulation stopped
    note: str = ""


@dataclass(frozen=True)
class Plan:
    settings: Settings
    forecast: Forecast
    current: Settings  # the rule in force today
    current_forecast: Forecast
