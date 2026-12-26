"""The fake world and its setup."""
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from harness.fake_server.fakes import FakeContract, FakeGood, FakeShip, FakeShipType, FakeTerm, FakeWaypoint
from runtime.clock import FakeClock


@dataclass
class _World:
    """The fake game world: waypoints, ships, goods, shipyards, contracts; time, drift and distance."""

    clock: FakeClock = field(default_factory=FakeClock)
    credits: int = 100_000
    agent_symbol: str = "TESTER"  # set by POST /register (register.py)
    faction: str = "COSMIC"
    registered: list[str] = field(default_factory=list)  # agent symbols registered so far
    account_tokens: list[str] = field(default_factory=list)  # the Bearer tokens /register was called with
    fuel_price: int = 72  # per 100 fuel units, i.e. one market unit
    fuel_volume: int = 180  # FUEL's tradeVolume: most units per purchase as cargo
    system: str = "X1-TEST"
    waypoints: dict[str, FakeWaypoint] = field(default_factory=dict)
    ships: dict[str, FakeShip] = field(default_factory=dict)
    contracts: dict[str, FakeContract] = field(default_factory=dict)
    offers: list[FakeContract] = field(default_factory=list)  # handed out, in order, by negotiate
    calls: list[str] = field(default_factory=list)
    on_request: Callable[[str], None] | None = None  # called with "METHOD /path" before a request is handled
    drift_period: timedelta = timedelta(minutes=10)  # prices move by each good's `drift` once per period
    frozen: bool = False  # `freeze()`: the drift stands still
    drifted_at: datetime | None = None  # start of the current drift period (set on the first observation)
    survey_cooldown: int = 70  # seconds of reactor cooldown after a survey
    survey_minutes: tuple[int, int] = (30, 90)  # a survey expires this many minutes after it was made (random)
    surveys: dict[str, dict] = field(default_factory=dict)  # every survey handed out, by signature
    survey_uses: dict[str, int] = field(default_factory=dict)  # signature -> extractions made with it
    extractions: list[tuple[str, str, int, str | None]] = field(default_factory=list)  # (ship, good, units, survey)
    flights: list[tuple[str, str, str, int]] = field(default_factory=list)  # (ship, destination, flight mode, fuel)
    antimatter_price: int = 5_000  # a jump's price where the origin gate lists no ANTIMATTER (jumps.py)
    headquarters: str = "X1-TEST-A1"  # of the agent
    jump_cooldown: int = 600  # seconds of reactor cooldown after a jump
    supply_chain: dict[str, list[str]] = field(default_factory=dict)  # export good -> the imports making it
    jumps: list[tuple[str, str, str]] = field(default_factory=list)  # (ship, origin gate, destination gate)

    def add_waypoint(self, symbol: str, x: int, y: int, sells_fuel: bool = True, marketplace: bool | None = None,
                     fuel_listed_as: str = "exchange") -> FakeWaypoint:
        """A waypoint that sells fuel is a marketplace; one that does not may still be (listing FUEL as an import)."""
        marketplace = sells_fuel if marketplace is None else marketplace
        if sells_fuel and fuel_listed_as == "imports":
            raise ValueError("a market that only imports FUEL does not sell it")
        self.waypoints[symbol] = FakeWaypoint(symbol, x, y, sells_fuel=sells_fuel, marketplace=marketplace,
                                              fuel_listed_as=fuel_listed_as if sells_fuel else "imports")
        return self.waypoints[symbol]

    def add_asteroid(self, symbol: str, x: int, y: int, deposits: list[str], type: str = "ASTEROID",
                     traits: tuple[str, ...] = ("COMMON_METAL_DEPOSITS",)) -> FakeWaypoint:
        """A surveyable waypoint without a market whose surveys find `deposits`."""
        wp = self.add_waypoint(symbol, x, y, sells_fuel=False, marketplace=False)
        wp.type, wp.traits, wp.deposits = type, list(traits), list(deposits)
        return wp

    def add_gas_giant(self, symbol: str, x: int, y: int, gases: list[str]) -> FakeWaypoint:
        """A GAS_GIANT without a market whose siphon yields are `gases` in turn."""
        wp = self.add_waypoint(symbol, x, y, sells_fuel=False, marketplace=False)
        wp.type, wp.deposits = "GAS_GIANT", list(gases)
        return wp

    def add_ship(self, symbol: str, location: str, **kwargs) -> FakeShip:
        self.ships[symbol] = FakeShip(symbol, location, origin=location, destination=location, **kwargs)
        return self.ships[symbol]

    def ships_of_frame(self, frame: str) -> list[FakeShip]:
        return [ship for ship in self.ships.values() if ship.frame == frame]

    def add_good(self, waypoint: str, good: str, type: str = "EXPORT", price: int = 50, volume: int = 20,
                 price_step: int = 0, drift: int = 0, sell: int | None = None, sell_step: int = 0) -> FakeGood:
        self.waypoints[waypoint].goods[good] = FakeGood(type, price, volume, price_step, drift=drift, sell=sell,
                                                        sell_step=sell_step)
        return self.waypoints[waypoint].goods[good]

    def add_shipyard(self, waypoint: str, ship_type: str, **spec) -> FakeShipType:
        """Sell `ship_type` at `waypoint` (which gets the SHIPYARD trait); `spec`: FakeShipType fields."""
        self.waypoints[waypoint].shipyard[ship_type] = FakeShipType(**spec)
        return self.waypoints[waypoint].shipyard[ship_type]

    def contract(self, id: str, *terms: tuple[str, str, int], offer: bool = False, **kwargs) -> FakeContract:
        """A contract with delivery terms (good, destination, units required); an offer is handed out by
        negotiate instead of existing now."""
        kwargs.setdefault("deadline", self.clock.now() + timedelta(days=7))
        kwargs.setdefault("deadline_to_accept", self.clock.now() + timedelta(days=1))
        contract = FakeContract(id, [FakeTerm(*t) for t in terms], **kwargs)
        if offer:
            self.offers.append(contract)
        else:
            self.contracts[id] = contract
        return contract

    def snapshot(self) -> dict:
        """Observable game state, for comparing runs (times excluded)."""
        self._advance()
        return {"credits": self.credits,
                "ships": {s.symbol: (s.status, s.location, s.fuel) for s in self.ships.values()},
                "flight_modes": {s.symbol: s.flight_mode for s in self.ships.values()},
                "cargo": {s.symbol: sorted(s.cargo.items()) for s in self.ships.values()},
                "contracts": {c.id: (c.accepted, c.fulfilled, [t.fulfilled for t in c.terms])
                              for c in self.contracts.values()},
                "prices": {(w.symbol, g): good.price for w in self.waypoints.values() for g, good in w.goods.items()},
                "sell_prices": {(w.symbol, g): good.sell_price for w in self.waypoints.values()
                                for g, good in w.goods.items()},
                "fleet": {s.symbol: (s.role, s.frame, tuple(s.mounts)) for s in self.ships.values()},
                "ship_prices": {(w.symbol, t): spec.price for w in self.waypoints.values()
                                for t, spec in w.shipyard.items()},
                "construction": {w.symbol: dict(w.materials) for w in self.waypoints.values() if w.materials}}

    def _advance(self) -> None:
        now = self.clock.now()
        self._drift(now)
        for ship in self.ships.values():
            if ship.status == "IN_TRANSIT" and ship.arrival is not None and ship.arrival <= now:
                ship.status, ship.location = "IN_ORBIT", ship.destination

    def freeze(self) -> None:
        """Stop the price drift (the live game's market simulation was once frozen); trades still move prices."""
        self.frozen = True

    def unfreeze(self) -> None:
        """Let prices drift again, from now (the frozen time is not made up)."""
        self.frozen = False

    def _drift(self, now: datetime) -> None:
        if self.drifted_at is None or self.frozen:
            self.drifted_at = now
        periods = (now - self.drifted_at) // self.drift_period
        if periods <= 0:
            return
        self.drifted_at += periods * self.drift_period
        for wp in self.waypoints.values():
            for good in wp.goods.values():
                if good.drift:
                    good.price = max(1, good.price + good.drift * periods)

    def _distance(self, a: str, b: str) -> float:
        wa, wb = self.waypoints[a], self.waypoints[b]
        return math.hypot(wa.x - wb.x, wa.y - wb.y)
