"""The haul script's settings; the file named by --config is read again every tick."""
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class HaulConfig:
    enabled: bool = True  # false: start nothing more and release the ships once their legs end
    min_cargo: int = 200  # ships with a hold this large are hauled with (not the command ship)
    max_ships: int = 20
    exclude: tuple[str, ...] = ()  # ship symbols left alone
    max_jumps: int = 4  # jumps in one leg
    widen_jumps: int = 6  # ... and this many where no leg within `max_jumps` scores `widen_score` (0: never)
    widen_score: float = 100.0  # credits a second
    price_age: float = 6 * 3600.0  # seconds a price may be old (untraded prices barely move: p90 5 % in 8 h)
    age_haircut: float = 0.003  # share taken off a margin per hour of price age, each side
    min_margin: float = 0.08  # a tranche must sell this far above its purchase price
    min_profit: int = 60_000  # a purchase leg must expect this much
    chain: int = 3  # trades a purchase is judged by (chain.py); above 1 `min_profit` gives way to the next line
    chain_min_profit: int = 50_000  # ... and they must expect this much together
    chain_beam: int = 12  # first legs continued
    chain_follow: int = 25  # trades priced for each further leg
    chain_reach: int = 2  # jumps from the ship to where a further leg buys
    chain_gap: float = 900.0  # seconds counted for each leg a chain runs short of `chain`
    max_batches: int = 6  # tradeVolume transactions per good and side
    request_cost: int = 500  # credits a request is worth elsewhere (they are the binding limit)
    ship_value: float = 400.0  # credits a second of a hauler's time is worth, choosing where to sell
    overhead: float = 60.0  # seconds a leg takes beyond flights and cooldowns (measured 40-75)
    ceiling: float = 1.07  # buy while the price is at most this times the planned last tranche's
    max_stops: int = 4  # markets a purchase leg may use, both systems together (2: one buy and one sell market)
    stop_legs: int = 20  # best pairs tried for further stops
    stop_seconds: float = 40.0  # a further stop takes this long beyond the flight
    trade_seconds: float = 4.0  # ... and a transaction this long
    max_cost: int = 4_000_000  # most one purchase leg may spend
    cash_share: float = 0.5  # of the credits, at most this much is out in purchases at once
    budget: bool = True  # keep the `haul` budget in HQ that the purchases draw from (budget.py)
    budget_per_ship: int | None = None  # its size a ship (None: `max_cost`) ...
    budget_share: float | None = None  # ... and at most this share of the credits (None: `cash_share`)
    buy_step_small: float = 0.09  # price move per tradeVolume bought (fitted), tradeVolume <= 20 ...
    buy_step_mid: float = 0.075  # ... <= 60 ...
    buy_step: float = 0.06  # ... and above
    sell_step: float = 0.025  # ... sold: median 2 %, mean 2.7 % (the mean counts the rare dumps)
    claim_hold: float = 3600.0  # seconds after a trade no other purchase uses that good in that system
    claim_penalty: float = 0.3  # share of a sale not counted on where another ship has the claim
    max_loss: float = 0.10  # a unit is never sold under its cost less this share
    sale_alt_share: float = 0.85  # nor, for now, under this share of what the best other market nets
    sale_tries: int = 2  # markets given up (or failed sales) before any price within `max_loss` takes the goods
    planned_share: float = 0.9  # the planned sale market is left only for one paying at least this share of it
    half_life: float = 4500.0  # seconds a moved price takes to recover half way (fitted)
    jump_price: int = 5_600  # ANTIMATTER, while unknown
    tick_seconds: float = 20.0
    sale_tick_seconds: float = 5.0  # ... while a sale is under way (it goes a transaction an order)
    refresh_per_tick: int = 8  # systems whose markets are read again each tick (the oldest first)
    failure_pause: float = 900.0  # a ship's failed pair is not tried again for this long
    timed_reads: bool = False  # ask HQ to have the likely next markets freshly read at each decision (wanted.py)
    timed_legs: int = 3  # the best this many next legs' markets are asked for, a decision
    timed_price_age: float = 48 * 3600.0  # a price this old still ranks a market among them
    timed_horizon: float = 1800.0  # decisions further ahead are not asked for yet
    timed_replan: float = 120.0  # a running leg's markets are ranked again this often
    buy_age_grace: float = 1800.0  # seconds old a buy price may be on arrival before its margin is discounted (age.py)
    buy_age_loss: float = 0.12  # share of the margin expected lost per hour beyond that (fitted) ...
    buy_age_loss_max: float = 0.20  # ... and at most (0: no discount)
    check_reads: bool = True  # have a big leg's old buy and sale prices read before flying to it (check.py)
    check_profit: int = 200_000  # a purchase leg expecting more than this is big ...
    check_age: float = 600.0  # ... and a price of it old beyond this many seconds (HQ takes 180 as fresh)
    check_wait: float = 420.0  # a ship waits at most this long for the reads (a probe's flight across a system)
    penalty: bool = True  # report a purchase less by what such trips fell short (penalty.py) ...
    penalty_rank: bool = False  # ... and choose by it, in place of `buy_age_loss` (backtest: no gain)
    penalty_since: str = ""  # only trips finished since this ISO time are fitted ("": any)
    penalty_window: int = 500  # ... the newest this many of them
    penalty_min_trips: int = 150  # ... and with fewer there is no penalty (the price-age discount alone)
    penalty_max: float = 0.5  # the most share of a leg's expected profit not counted on

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "HaulConfig":
        unknown = sorted(set(values) - {f.name for f in fields(cls)})
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        if values.get("penalty_since") and datetime.fromisoformat(values["penalty_since"]).tzinfo is None:
            raise ValueError("penalty_since needs a time zone")
        return cls(**{k: tuple(v) if k == "exclude" else v for k, v in values.items()})
