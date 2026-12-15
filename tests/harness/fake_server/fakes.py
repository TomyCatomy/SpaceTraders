"""The fake world's records: goods, ship types, waypoints, ships, contracts."""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class FakeGood:
    type: str = "EXPORT"  # EXPORT / EXCHANGE (sold here) or IMPORT (bought here only)
    price: int = 50  # purchasePrice
    volume: int = 20  # tradeVolume: most units per transaction
    price_step: int = 0  # price rise after each purchase
    drift: int = 0  # price change per FakeServer.drift_period (may be negative)
    sell: int | None = None  # sellPrice; None: 90% of the purchase price
    sell_step: int = 0  # sell price fall after each sale

    @property
    def sell_price(self) -> int:
        return max(1, self.price * 9 // 10) if self.sell is None else self.sell


@dataclass
class FakeShipType:
    """A ship type a shipyard sells, and what a ship of that type is built with."""
    price: int = 50_000
    price_step: int = 0  # price rise after each purchase
    role: str = "EXCAVATOR"
    frame: str = "FRAME_DRONE"
    reactor: str = "REACTOR_CHEMICAL_I"
    engine: str = "ENGINE_IMPULSE_DRIVE_I"
    speed: int = 9
    fuel_capacity: int = 80
    cargo_capacity: int = 15
    mounts: tuple[str, ...] = ("MOUNT_MINING_LASER_I",)
    modules: tuple[str, ...] = ("MODULE_CARGO_HOLD_I", "MODULE_MINERAL_PROCESSOR_I")


@dataclass
class FakeWaypoint:
    symbol: str
    x: int
    y: int
    type: str = "PLANET"
    sells_fuel: bool = True
    marketplace: bool = True
    fuel_listed_as: str = "exchange"  # where a marketplace lists FUEL: exchange / exports (sold) or imports (not sold)
    goods: dict[str, FakeGood] = field(default_factory=dict)
    traits: list[str] = field(default_factory=list)  # besides MARKETPLACE (added when `marketplace`)
    deposits: list[str] = field(default_factory=list)  # goods its surveys can find (repeats: more likely)
    surveyed: int = 0  # surveys made here so far (seeds the next one)
    extracted: int = 0  # extractions without a survey made here so far (picks the next good)
    shipyard: dict[str, FakeShipType] = field(default_factory=dict)  # ship type -> spec; empty: no shipyard
    connections: list[str] = field(default_factory=list)  # a JUMP_GATE's linked gates
    materials: dict[str, tuple[int, int]] = field(default_factory=dict)  # gate construction: good -> (required, done)


@dataclass
class FakeShip:
    symbol: str
    location: str
    status: str = "DOCKED"
    fuel: int = 400
    fuel_capacity: int = 400
    speed: int = 30
    role: str = "COMMAND"
    frame: str = "FRAME_FRIGATE"
    origin: str = ""
    destination: str = ""
    departure: datetime | None = None
    arrival: datetime | None = None
    cargo_capacity: int = 40
    cargo: dict[str, int] = field(default_factory=dict)
    flight_mode: str = "CRUISE"
    mounts: list[str] = field(default_factory=list)  # e.g. MOUNT_SURVEYOR_I
    cooldown_total: int = 0  # seconds of the last cooldown
    cooldown_until: datetime | None = None
    reactor: str = "REACTOR_FISSION_I"
    engine: str = "ENGINE_ION_DRIVE_I"
    modules: list[str] = field(default_factory=list)

    @property
    def cargo_units(self) -> int:
        return sum(self.cargo.values())


@dataclass
class FakeTerm:
    good: str
    destination: str
    required: int
    fulfilled: int = 0


@dataclass
class FakeContract:
    id: str
    terms: list[FakeTerm]
    deadline: datetime
    deadline_to_accept: datetime
    on_accepted: int = 1_000
    on_fulfilled: int = 5_000
    type: str = "PROCUREMENT"
    accepted: bool = False
    fulfilled: bool = False
