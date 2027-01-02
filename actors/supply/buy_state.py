"""BuyGood's state and phases."""
from enum import StrEnum
from typing import Literal

from actors.supply.acquire import AcquireState
from runtime.budget import BudgetTag
from runtime.state import Status


def trade_lease(market: str, good: str) -> str:
    """Held by the one limited buyer of `good` at `market` buying now (actors/supply/turns.py)."""
    return f"trade:{market}:{good}"


class BuyPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    TURN = "TURN"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    BUY = "BUY"


class BuyGoodState(AcquireState):
    """
    Buy `units` of `good` at the market at `at`: read the ship (fresh), travel there (docked), read the market
    (fresh: prices are only shown while a ship is there), buy in transactions of at most `tradeVolume`. Ends docked
    at the market. With a price limit it reads the market before every lot (a purchase moves the price): above
    `max_unit_price` it ends DONE with what it has, or fails (SupplyError) if it has bought nothing; above
    `stop_above` it ends DONE (maybe with nothing bought); `paced` reads and takes turns the same way, without a stop.
    With a limit it also waits for its turn at the market
    (`trade_lease`), so ships arriving together never buy on the same stale price. Also fails when the good is not
    for sale there, or the hold is full of other goods before anything was bought. Every lot is sized to the agent's
    credits; short of credits for one unit it WAITS (CREDITS_WAIT), never fails (actors/supply/credits.py), except
    that a gate buyer with some of the good aboard ends DONE with that.
    """
    kind: Literal["acquire_buy"] = "acquire_buy"
    phase: BuyPhase = BuyPhase.SHIP

    max_unit_price: int | None = None
    # Re-read the market before every lot, and once the price is above this, stop (DONE) with what it has. For goods
    # whose price climbs as we buy (scarce goods, small trade volumes).
    stop_above: int | None = None
    # Take turns at the market and re-read the price before every lot, but never stop on price (a contract's buyers:
    # their supplier's `pace_above` only paces how many are sent).
    paced: bool = False
    # This visit to the market: cleared on every read of the ship.
    price: int | None = None
    trade_volume: int | None = None
    price_seen: int | None = None  # the last price it could not afford (for the waiting note)
    trading: bool = False  # holds the market's trade lease: its turn to read the price and buy
    credits: int | None = None  # the agent's credits as last seen (a read or a purchase response); None: read them
    recheck: bool = False  # credits must be read from the API: a purchase was refused or may have gone through unseen
    fresh_ship: bool = False  # the next ship read asks the server (see actors/fetch `known_ship`)
    # Asks the budget for every lot (actors/supply/credits.py); None: spends whatever the agent has.
    budget: BudgetTag | None = None
    budget_note: str | None = None  # why the budget holds less than the last lot needed
    waiting_credits: bool = False  # waiting for credits to afford one unit (actors/supply/credits.py)

    bought: int = 0  # bookkeeping (lost for a purchase whose response a crash lost)
    spent: int = 0

    def limited(self) -> bool:
        return self.paced or self.stop_above is not None or self.max_unit_price is not None

    def parked(self) -> str | None:
        if not self.waiting_credits:
            return None
        why = f": {self.budget_note}" if self.budget_note else ""
        return f"{self.ship} waiting for credits to buy {self.good} at {self.at} (unit price {self.price_seen}){why}"

    def claims(self) -> set[str]:
        claims = super().claims()
        if self.trading and self.status is Status.RUNNING:
            claims.add(trade_lease(self.at, self.good))
        return claims
