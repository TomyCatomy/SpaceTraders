"""The cash and ships of a simulation: buying ships when affordable, and what the trade pool earns."""
from scripts.startup.planner.assumptions import BUYER_TRIP, BUYER_UNITS, DT, SHUTTLE_PRICE, TRADER_PRICE
from scripts.startup.planner.model import Settings, Situation


class Fleet:
    def __init__(self, at: Situation, settings: Settings):
        self.reserve = at.reserve
        self.cash = float(at.credits)
        self.lowest = self.cash
        self.spend = 0.0
        self.per_ship = at.rates.trade.per_ship_hour if at.rates.trade else 0.0
        least = at.rates.trade.least_ship_hour if at.rates.trade else None
        self.per_new = 0.0 if least is None else least  # unmeasured: a new trader is taken to earn nothing
        measured = at.rates.trade.ships if at.rates.trade else None
        self.pool = at.pool_ships if at.pool_ships is not None else measured
        self.buyers = settings.buyers
        self.traders_due = settings.traders
        self.shuttles_due = settings.shuttles
        self.shuttles = at.owned_shuttles
        self.bought_traders = 0
        self.buying = True  # False: the gate can buy nothing, so it hands its borrowed ships back

    def pay(self, credits: float) -> bool:
        """Spend unless it would take the cash below the reserve."""
        if credits > 0 and self.cash - credits < self.reserve:
            return False
        self.cash -= credits
        self.spend += credits
        self.lowest = min(self.lowest, self.cash)
        return True

    def buy_ships(self) -> None:
        while self.traders_due and self.pay(TRADER_PRICE):
            self.traders_due -= 1
            self.bought_traders += 1
        while self.shuttles_due and self.pay(SHUTTLE_PRICE):
            self.shuttles_due -= 1
            self.shuttles += 1

    def haulers(self) -> int:
        """Buyers really there: no more than the pool holds (unknown pool: as many as asked)."""
        return self.buyers if self.pool is None else min(self.buyers, self.pool + self.bought_traders)

    def buyer_units(self) -> float:
        return self.haulers() * BUYER_UNITS * DT / BUYER_TRIP

    def income(self) -> float:
        """Credits per hour of the pool ships not borrowed by the gate; the new ones are the first to stay trading
        and earn what the least profitable ship does now."""
        if self.pool is None:
            return 0.0
        trading = max(0, self.pool + self.bought_traders - (self.buyers if self.buying else 0))
        new = min(trading, self.bought_traders)
        return self.per_ship * (trading - new) + self.per_new * new

    def earn(self) -> None:
        self.cash += self.income() * DT
