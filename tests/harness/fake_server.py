"""
In-memory SpaceTraders for tests. Implements only the endpoints actors use so far; extend it with each new actor.

Rules mirror the real API where it matters to actors (orbit/dock/navigate preconditions, fuel use, arrival time,
refuel cost; contracts, market listings and prices, buying cargo). Fuel use and flight time use the same formulas as
the planner (actors/routing.py), in the ship's flight mode, which persists across navigates and is set with PATCH
nav (refused here while in transit; the real API's behaviour there is unchecked and no actor does it). Ships in
transit arrive lazily when a request observes them after arrival.

Fuel: refuel buys from the market (to a full tank) where fuel is sold; FUEL can also be bought as cargo there
(`fuel_price` per unit, at most `fuel_volume` units per purchase), and `refuel` with `fromCargo` moves it into the tank
anywhere the ship is docked (each started 100 ship fuel takes one unit).

Markets: a waypoint's `goods` are listed as exports / exchange / imports; like the real API, prices (`tradeGoods`)
are only shown while one of the agent's ships is at the waypoint. Only exported and exchanged goods can be bought
here (whether the real API sells imports is an open question, see docs/architecture.md). A purchase is limited to
the good's `volume` (tradeVolume) and raises its price by `price_step`, so a repeated purchase shows in `snapshot()`.
Any listed good can be sold, `volume` units at most per sale; each sale lowers its sell price by `sell_step` (shown in
`snapshot()["sell_prices"]`), so a repeated sale shows too.
Prices can also drift with time: every `drift_period` of the server's clock adds each good's `drift` to its price
(at least 1), deterministically, so tests can watch fresh prices reach the cache (actors/scout.py).

Surveys: `add_asteroid` adds a surveyable waypoint (type ASTEROID etc., deposit traits, the goods its surveys may
find). A ship with surveyor mounts (`mounts=["MOUNT_SURVEYOR_I"]`, strength 1/2/3 for I/II/III) in orbit there gets
one survey per point of strength, generated deterministically from the waypoint and its survey count, and a reactor
cooldown of `survey_cooldown`; a survey (or extraction) during the cooldown answers 409 / 4000 like the real API.
`GET /my/ships/{ship}/cooldown` answers 204 when there is none. `surveys` keeps every survey handed out.

Mining: a ship with mining lasers (`MOUNT_MINING_LASER_I/II/III`) in orbit at an asteroid with `deposits` extracts
`LASER_YIELD` units per laser (summed, capped at the hold's free room; a full hold answers 4228) and gets a reactor
cooldown of the longest `LASER_COOLDOWN` of its lasers. The good is deterministic: the waypoint's deposits in turn
(`extracted` counts extractions there). Extracting with a survey (`POST .../extract/survey`, the survey verbatim)
draws from the survey's deposits in turn instead; a survey not handed out by this server or changed answers 4220,
an expired one 4221, one used `SURVEY_USES[size]` times 4224 (exhausted), one of another waypoint 4270.
Transfers (`POST .../transfer`) need both ships at the same waypoint (4234) and both docked or both in orbit (4271),
the units in the sender's hold (4218 / 4219) and room in the receiver's (4217); the response shows both holds, as the
real API's `cargo` and `targetCargo`. Jettison removes units anywhere.

Shipyards (`add_shipyard`): a waypoint with ship types for sale has the SHIPYARD trait. Like the real API, a shipyard
read always lists `shipTypes`, and `ships` (prices and specs) only while one of the agent's ships is there. Buying
(`POST /my/ships`) needs one of our ships at the shipyard and the credits; the new ship appears docked there, named
`<agent>-<n>`, built from the type's spec, and the type's price rises by its `price_step`, so a repeated purchase shows
in `snapshot()` (the fleet and `ship_prices`).
"""
import json
import math
import random
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from actors.routing import fuel_cost, travel_seconds
from runtime.clock import FakeClock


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


@dataclass
class FakeServer:
    clock: FakeClock = field(default_factory=FakeClock)
    credits: int = 100_000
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
    drifted_at: datetime | None = None  # start of the current drift period (set on the first observation)
    survey_cooldown: int = 70  # seconds of reactor cooldown after a survey
    survey_minutes: tuple[int, int] = (30, 90)  # a survey expires this many minutes after it was made (random)
    surveys: dict[str, dict] = field(default_factory=dict)  # every survey handed out, by signature
    survey_uses: dict[str, int] = field(default_factory=dict)  # signature -> extractions made with it
    extractions: list[tuple[str, str, int, str | None]] = field(default_factory=list)  # (ship, good, units, survey)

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

    def add_ship(self, symbol: str, location: str, **kwargs) -> FakeShip:
        self.ships[symbol] = FakeShip(symbol, location, origin=location, destination=location, **kwargs)
        return self.ships[symbol]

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
                                for t, spec in w.shipyard.items()}}

    # --- HTTP -------------------------------------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self._advance()
        path = request.url.path.removeprefix("/v2")
        self.calls.append(f"{request.method} {path}")
        if self.on_request is not None:
            self.on_request(self.calls[-1])
        body = json.loads(request.content) if request.content else {}
        if request.method == "GET" and path == "/my/agent":
            return _ok(self._agent_json())
        if request.method == "GET" and path == "/my/ships":
            return _page(request.url.params, [self._ship_json(s) for s in self.ships.values()])
        if request.method == "POST" and path == "/my/ships":
            return self._purchase_ship(body)
        for method, pattern, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                ship = self.ships.get(match.group(1))
                if ship is None:
                    return _error(404, 3000, "ship not found")
                return handler(ship, body)
        for method, pattern, handler in self._contract_routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                contract = self.contracts.get(match.group(1))
                if contract is None:
                    return _error(404, 4506, "contract not found")
                return handler(contract, body)
        if request.method == "GET" and path == "/my/contracts":
            return _page(request.url.params, [self._contract_json(c) for c in self.contracts.values()])
        for method, pattern, handler in self._system_routes():
            match = re.fullmatch(pattern, path)
            if match and method == request.method:
                if match.group(1) != self.system:
                    return _error(404, 0, "system not found")
                return handler(request.url.params, *match.groups()[1:])
        return _error(404, 0, f"fake server has no route for {request.method} {path}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _routes(self):
        ship = r"/my/ships/([^/]+)"
        return [
            ("GET", ship, lambda s, b: _ok(self._ship_json(s))),
            ("POST", ship + "/orbit", self._orbit),
            ("POST", ship + "/dock", self._dock),
            ("POST", ship + "/navigate", self._navigate),
            ("PATCH", ship + "/nav", self._set_flight_mode),
            ("POST", ship + "/refuel", self._refuel),
            ("GET", ship + "/cargo", lambda s, b: _ok(self._cargo_json(s))),
            ("POST", ship + "/purchase", self._purchase),
            ("POST", ship + "/sell", self._sell),
            ("POST", ship + "/negotiate/contract", self._negotiate),
            ("POST", ship + "/survey", self._survey),
            ("POST", ship + "/extract", self._extract),
            ("POST", ship + "/extract/survey", self._extract_with_survey),
            ("POST", ship + "/transfer", self._transfer),
            ("POST", ship + "/jettison", self._jettison),
            ("GET", ship + "/cooldown", self._cooldown),
        ]

    def _contract_routes(self):
        contract = r"/my/contracts/([^/]+)"
        return [
            ("GET", contract, lambda c, b: _ok(self._contract_json(c))),
            ("POST", contract + "/accept", self._accept),
            ("POST", contract + "/deliver", self._deliver),
            ("POST", contract + "/fulfill", self._fulfill),
        ]

    def _system_routes(self):
        waypoints = r"/systems/([^/]+)/waypoints"
        return [
            ("GET", waypoints, self._list_waypoints),
            ("GET", waypoints + r"/([^/]+)/market", self._market),
            ("GET", waypoints + r"/([^/]+)/shipyard", self._shipyard),
        ]

    def _list_waypoints(self, params, *_) -> httpx.Response:
        """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10), optional `traits` filter."""
        wanted = params.get("traits")
        matching = [wp for wp in self.waypoints.values() if wanted is None or wanted in self._traits(wp)]
        return _page(params, [self._waypoint_json(wp) for wp in matching])

    def _market(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.marketplace:
            return _error(404, 4001, "no market at this waypoint")
        listings = {"exports": [], "imports": [], "exchange": []}
        listings[wp.fuel_listed_as].append({"symbol": "FUEL", "name": "Fuel", "description": "fuel"})
        lists = {"EXPORT": "exports", "IMPORT": "imports", "EXCHANGE": "exchange"}
        for good, info in wp.goods.items():
            listings[lists[info.type]].append({"symbol": good, "name": good.title(), "description": good})
        market = {"symbol": symbol, **listings}
        if any(s.location == symbol and s.status != "IN_TRANSIT" for s in self.ships.values()):
            fuel = FakeGood({"exports": "EXPORT", "imports": "IMPORT", "exchange": "EXCHANGE"}[wp.fuel_listed_as],
                            self.fuel_price, self.fuel_volume)
            market["tradeGoods"] = [
                {"symbol": good, "type": info.type, "tradeVolume": info.volume, "supply": "MODERATE",
                 "activity": "WEAK", "purchasePrice": info.price, "sellPrice": info.sell_price}
                for good, info in [("FUEL", fuel), *wp.goods.items()]]
            market["transactions"] = []
        return _ok(market)

    def _present(self, waypoint: str) -> bool:
        return any(s.location == waypoint and s.status != "IN_TRANSIT" for s in self.ships.values())

    def _shipyard(self, params, symbol: str) -> httpx.Response:
        wp = self.waypoints.get(symbol)
        if wp is None or not wp.shipyard:
            return _error(404, 4001, "no shipyard at this waypoint")
        shipyard = {"symbol": symbol, "shipTypes": [{"type": t} for t in wp.shipyard], "modificationsFee": 100}
        if self._present(symbol):
            shipyard["ships"] = [
                {"type": t, "name": t.title(), "description": t, "supply": "MODERATE", "activity": "WEAK",
                 "purchasePrice": spec.price, "crew": {"required": 0, "capacity": 0},
                 **_parts_json(spec.frame, spec.reactor, spec.engine, spec.speed, spec.fuel_capacity, spec.mounts,
                               spec.modules)}
                for t, spec in wp.shipyard.items()]
            shipyard["transactions"] = []
        return _ok(shipyard)

    def _purchase_ship(self, body: dict) -> httpx.Response:
        ship_type, symbol = body.get("shipType"), body.get("waypointSymbol")
        wp = self.waypoints.get(symbol)
        if wp is None or ship_type not in wp.shipyard:
            return _error(400, 4605, f"{ship_type} is not sold at {symbol}")
        if not self._present(symbol):
            return _error(400, 4245, "a ship of the agent must be at the shipyard")
        spec = wp.shipyard[ship_type]
        if spec.price > self.credits:
            return _error(400, 4216, "insufficient funds")
        self.credits -= spec.price
        n = len(self.ships) + 1
        while f"TESTER-{n}" in self.ships:
            n += 1
        ship = self.add_ship(f"TESTER-{n}", symbol, status="DOCKED", fuel=spec.fuel_capacity,
                             fuel_capacity=spec.fuel_capacity, speed=spec.speed, role=spec.role, frame=spec.frame,
                             cargo_capacity=spec.cargo_capacity, reactor=spec.reactor, engine=spec.engine,
                             mounts=list(spec.mounts), modules=list(spec.modules))
        transaction = {"waypointSymbol": symbol, "shipSymbol": ship_type, "shipType": ship_type, "price": spec.price,
                       "agentSymbol": "TESTER", "timestamp": self.clock.now().isoformat()}
        spec.price += spec.price_step
        return _ok({"agent": self._agent_json(), "ship": self._ship_json(ship), "transaction": transaction},
                   status=201)

    def _purchase(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        wp = self.waypoints[ship.location]
        good = wp.goods.get(symbol)
        if symbol == "FUEL" and wp.sells_fuel:  # FUEL as cargo, at the market's fuel price
            good = FakeGood("EXCHANGE", self.fuel_price, self.fuel_volume)
        if good is None or good.type == "IMPORT":
            return _error(400, 4601, f"{symbol} is not sold here")
        if not 1 <= units <= good.volume:
            return _error(400, 4604, f"at most {good.volume} units per transaction")
        if ship.cargo_units + units > ship.cargo_capacity:
            return _error(400, 4217, "cargo exceeds the ship's capacity")
        price = good.price * units
        if price > self.credits:
            return _error(400, 4600, "insufficient funds")
        self.credits -= price
        ship.cargo[symbol] = ship.cargo.get(symbol, 0) + units
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": symbol,
                       "type": "PURCHASE", "units": units, "pricePerUnit": good.price, "totalPrice": price,
                       "timestamp": self.clock.now().isoformat()}
        good.price += good.price_step
        return _ok({"agent": self._agent_json(), "cargo": self._cargo_json(ship), "transaction": transaction},
                   status=201)

    def _sell(self, ship: FakeShip, body: dict) -> httpx.Response:
        """Any good the market lists can be sold there; each sale lowers its sell price by `sell_step`."""
        symbol, units = body.get("symbol"), body.get("units", 0)
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        good = self.waypoints[ship.location].goods.get(symbol)
        if good is None:
            return _error(400, 4602, f"{symbol} is not traded here")
        if not 1 <= units <= good.volume:
            return _error(400, 4604, f"at most {good.volume} units per transaction")
        if ship.cargo.get(symbol, 0) < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        price = good.sell_price * units
        self.credits += price
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": symbol,
                       "type": "SELL", "units": units, "pricePerUnit": good.sell_price, "totalPrice": price,
                       "timestamp": self.clock.now().isoformat()}
        good.sell = max(1, good.sell_price - good.sell_step)
        return _ok({"agent": self._agent_json(), "cargo": self._cargo_json(ship), "transaction": transaction},
                   status=201)

    # --- surveys ----------------------------------------------------------------------------------------------

    def _survey(self, ship: FakeShip, body: dict) -> httpx.Response:
        strength = sum(SURVEYOR_STRENGTH.get(m, 0) for m in ship.mounts)
        if not strength:
            return _error(400, 4240, "ship has no surveyor mount")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        if ship.status != "IN_ORBIT":
            return _error(400, 4223, "ship must be in orbit to survey")
        wp = self.waypoints[ship.location]
        if wp.type not in SURVEYABLE_TYPES or not wp.deposits:
            return _error(400, 4222, "this waypoint cannot be surveyed")
        if ship.cooldown_until is not None and ship.cooldown_until > self.clock.now():
            return _error(409, 4000, "ship is on cooldown", data={"cooldown": self._cooldown_json(ship)})
        surveys = [self._make_survey(wp) for _ in range(strength)]
        ship.cooldown_total = self.survey_cooldown
        ship.cooldown_until = self.clock.now() + timedelta(seconds=self.survey_cooldown)
        return _ok({"cooldown": self._cooldown_json(ship), "surveys": surveys}, status=201)

    def _make_survey(self, wp: FakeWaypoint) -> dict:
        rng = random.Random(f"{wp.symbol}:{wp.surveyed}")
        wp.surveyed += 1
        expiration = self.clock.now() + timedelta(minutes=rng.randint(*self.survey_minutes))
        survey = {"signature": f"{wp.symbol}-{wp.surveyed:03d}{rng.getrandbits(24):06X}", "symbol": wp.symbol,
                  "deposits": [{"symbol": rng.choice(wp.deposits)} for _ in range(rng.randint(3, 6))],
                  "expiration": _timestamp(expiration), "size": rng.choice(["SMALL", "MODERATE", "LARGE"])}
        self.surveys[survey["signature"]] = survey
        return survey

    def _cooldown(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.cooldown_until is None or ship.cooldown_until <= self.clock.now():
            return httpx.Response(204)
        return _ok(self._cooldown_json(ship))

    def _cooldown_json(self, ship: FakeShip) -> dict:
        now = self.clock.now()
        if ship.cooldown_until is None or ship.cooldown_until <= now:
            return {"shipSymbol": ship.symbol, "totalSeconds": 0, "remainingSeconds": 0}
        return {"shipSymbol": ship.symbol, "totalSeconds": ship.cooldown_total,
                "remainingSeconds": math.ceil((ship.cooldown_until - now).total_seconds()),
                "expiration": _timestamp(ship.cooldown_until)}

    # --- mining and cargo -------------------------------------------------------------------------------------

    def _extract(self, ship: FakeShip, body: dict, survey: dict | None = None) -> httpx.Response:
        lasers = [m for m in ship.mounts if m in LASER_YIELD]
        if not lasers:
            return _error(400, 4243, "ship has no mining laser")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        if ship.status != "IN_ORBIT":
            return _error(400, 4236, "ship must be in orbit to extract")
        wp = self.waypoints[ship.location]
        if wp.type not in SURVEYABLE_TYPES or not wp.deposits:
            return _error(400, 4205, "nothing can be extracted here")
        now = self.clock.now()
        if ship.cooldown_until is not None and ship.cooldown_until > now:
            return _error(409, 4000, "ship is on cooldown", data={"cooldown": self._cooldown_json(ship)})
        signature = None
        if survey is not None:
            signature = survey.get("signature")
            if signature not in self.surveys or survey != self.surveys[signature]:
                return _error(400, 4220, "the survey failed verification")
            if survey["symbol"] != ship.location:
                return _error(400, 4270, "the survey is of another waypoint")
            if datetime.fromisoformat(survey["expiration"]) <= now:
                return _error(400, 4221, "the survey has expired")
            uses = self.survey_uses.get(signature, 0)
            if uses >= SURVEY_USES[survey["size"]]:
                return _error(400, 4224, "the survey is exhausted")
            deposits = [d["symbol"] for d in survey["deposits"]]
            good = deposits[uses % len(deposits)]
            self.survey_uses[signature] = uses + 1
        else:
            good = wp.deposits[wp.extracted % len(wp.deposits)]
            wp.extracted += 1
        free = ship.cargo_capacity - ship.cargo_units
        if free <= 0:
            return _error(400, 4228, "the cargo hold is full")
        units = min(free, sum(LASER_YIELD[m] for m in lasers))
        ship.cargo[good] = ship.cargo.get(good, 0) + units
        ship.cooldown_total = max(LASER_COOLDOWN[m] for m in lasers)
        ship.cooldown_until = now + timedelta(seconds=ship.cooldown_total)
        self.extractions.append((ship.symbol, good, units, signature))
        return _ok({"extraction": {"shipSymbol": ship.symbol, "yield": {"symbol": good, "units": units}},
                    "cooldown": self._cooldown_json(ship), "cargo": self._cargo_json(ship), "modifiers": [],
                    "events": []}, status=201)

    def _extract_with_survey(self, ship: FakeShip, body: dict) -> httpx.Response:
        return self._extract(ship, body, survey=body)

    def _transfer(self, ship: FakeShip, body: dict) -> httpx.Response:
        target = self.ships.get(body.get("shipSymbol"))
        symbol, units = body.get("tradeSymbol"), body.get("units", 0)
        if target is None:
            return _error(404, 4231, "receiving ship not found")
        if target is ship:
            return _error(400, 4233, "cannot transfer to the same ship")
        if "IN_TRANSIT" in (ship.status, target.status) or ship.location != target.location:
            return _error(400, 4234, "the ships are not at the same waypoint")
        if ship.status != target.status:
            return _error(400, 4271, "both ships must be docked or both in orbit")
        if symbol not in ship.cargo:
            return _error(400, 4218, f"the ship holds no {symbol}")
        if units < 1 or ship.cargo[symbol] < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        if target.cargo_units + units > target.cargo_capacity:
            return _error(400, 4217, "the receiving ship has no room")
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        target.cargo[symbol] = target.cargo.get(symbol, 0) + units
        return _ok({"cargo": self._cargo_json(ship), "targetCargo": self._cargo_json(target)})

    def _jettison(self, ship: FakeShip, body: dict) -> httpx.Response:
        symbol, units = body.get("symbol"), body.get("units", 0)
        if symbol not in ship.cargo:
            return _error(400, 4218, f"the ship holds no {symbol}")
        if units < 1 or ship.cargo[symbol] < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        return _ok({"cargo": self._cargo_json(ship)})

    # --- contracts --------------------------------------------------------------------------------------------

    def _negotiate(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        if any(not c.fulfilled for c in self.contracts.values()):
            return _error(400, 4511, "the agent already has a contract")
        if not self.offers:
            return _error(400, 4700, "no faction here offers contracts")
        contract = self.offers.pop(0)
        self.contracts[contract.id] = contract
        return _ok({"contract": self._contract_json(contract)}, status=201)

    def _accept(self, contract: FakeContract, body: dict) -> httpx.Response:
        if contract.accepted:
            return _error(400, 4501, "contract already accepted")
        if self.clock.now() > contract.deadline_to_accept:
            return _error(400, 4503, "contract can no longer be accepted")
        contract.accepted = True
        self.credits += contract.on_accepted
        return _ok({"contract": self._contract_json(contract), "agent": self._agent_json()})

    def _deliver(self, contract: FakeContract, body: dict) -> httpx.Response:
        ship = self.ships.get(body.get("shipSymbol"))
        symbol, units = body.get("tradeSymbol"), body.get("units", 0)
        if ship is None:
            return _error(404, 3000, "ship not found")
        if not contract.accepted:
            return _error(400, 4505, "contract not accepted")
        if contract.fulfilled:
            return _error(400, 4504, "contract already fulfilled")
        if self.clock.now() > contract.deadline:
            return _error(400, 4503, "contract deadline has passed")
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        term = next((t for t in contract.terms if t.good == symbol), None)
        if term is None:
            return _error(400, 4508, f"the contract does not ask for {symbol}")
        if ship.location != term.destination:
            return _error(400, 4510, f"{symbol} is delivered at {term.destination}")
        if units < 1 or term.fulfilled + units > term.required:
            return _error(400, 4509, "delivery exceeds the units required")
        if ship.cargo.get(symbol, 0) < units:
            return _error(400, 4219, f"the ship does not hold {units} {symbol}")
        ship.cargo[symbol] -= units
        if not ship.cargo[symbol]:
            del ship.cargo[symbol]
        term.fulfilled += units
        return _ok({"contract": self._contract_json(contract), "cargo": self._cargo_json(ship)})

    def _fulfill(self, contract: FakeContract, body: dict) -> httpx.Response:
        if not contract.accepted:
            return _error(400, 4505, "contract not accepted")
        if contract.fulfilled:
            return _error(400, 4504, "contract already fulfilled")
        if any(t.fulfilled < t.required for t in contract.terms):
            return _error(400, 4502, "delivery terms are not fulfilled")
        contract.fulfilled = True
        self.credits += contract.on_fulfilled
        return _ok({"contract": self._contract_json(contract), "agent": self._agent_json()})

    def _orbit(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.status = "IN_ORBIT"
        return _ok({"nav": self._nav_json(ship)})

    def _dock(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.status = "DOCKED"
        return _ok({"nav": self._nav_json(ship)})

    def _navigate(self, ship: FakeShip, body: dict) -> httpx.Response:
        dest = body.get("waypointSymbol")
        if dest not in self.waypoints:
            return _error(404, 4001, "waypoint not found")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        if ship.status != "IN_ORBIT":
            return _error(400, 4236, "ship is not in orbit")
        if dest == ship.location:
            return _error(400, 4204, "ship is already at the destination")
        distance = self._distance(ship.location, dest)
        cost = fuel_cost(distance, ship.flight_mode, ship.fuel_capacity)
        if cost > ship.fuel:
            return _error(400, 4203, "insufficient fuel")
        ship.fuel -= cost
        ship.origin, ship.destination = ship.location, dest
        ship.departure = self.clock.now()
        ship.arrival = ship.departure + timedelta(seconds=travel_seconds(distance, ship.speed, ship.flight_mode))
        ship.status = "IN_TRANSIT"
        return _ok({"nav": self._nav_json(ship), "fuel": self._fuel_json(ship), "events": []})

    def _set_flight_mode(self, ship: FakeShip, body: dict) -> httpx.Response:
        mode = body.get("flightMode")
        if mode not in ("CRUISE", "DRIFT", "BURN", "STEALTH"):
            return _error(422, 4000, f"invalid flight mode {mode}")
        if ship.status == "IN_TRANSIT":
            return _error(400, 4214, "ship is in transit")
        ship.flight_mode = mode
        return _ok({"nav": self._nav_json(ship), "fuel": self._fuel_json(ship), "events": []})

    def _refuel(self, ship: FakeShip, body: dict) -> httpx.Response:
        if ship.status != "DOCKED":
            return _error(400, 4244, "ship is not docked")
        if body.get("fromCargo"):
            return self._refuel_from_cargo(ship, body.get("units"))
        if not self.waypoints[ship.location].sells_fuel:
            return _error(400, 4601, "no fuel sold here")
        units = ship.fuel_capacity - ship.fuel
        if units <= 0:
            return _error(400, 4211, "ship is already full")
        market_units = math.ceil(units / 100)
        price = market_units * self.fuel_price
        if price > self.credits:
            return _error(400, 4600, "insufficient funds")
        self.credits -= price
        ship.fuel = ship.fuel_capacity
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": "FUEL",
                       "type": "PURCHASE", "units": market_units, "pricePerUnit": self.fuel_price,
                       "totalPrice": price, "timestamp": self.clock.now().isoformat()}
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "transaction": transaction})

    def _refuel_from_cargo(self, ship: FakeShip, units: int | None) -> httpx.Response:
        """
        Docked, anywhere (the real API's rules here are unchecked: see docs/architecture.md). `units` is ship fuel;
        each started 100 takes one FUEL unit from the hold, and the tank stops at its capacity.
        """
        room = ship.fuel_capacity - ship.fuel
        units = room if units is None else units
        if room <= 0:
            return _error(400, 4211, "ship is already full")
        market_units = math.ceil(units / 100)
        if ship.cargo.get("FUEL", 0) < market_units:
            return _error(400, 4219, f"the ship does not hold {market_units} FUEL")
        ship.cargo["FUEL"] -= market_units
        if not ship.cargo["FUEL"]:
            del ship.cargo["FUEL"]
        ship.fuel = min(ship.fuel_capacity, ship.fuel + units)
        transaction = {"waypointSymbol": ship.location, "shipSymbol": ship.symbol, "tradeSymbol": "FUEL",
                       "type": "PURCHASE", "units": market_units, "pricePerUnit": 0, "totalPrice": 0,
                       "timestamp": self.clock.now().isoformat()}
        return _ok({"agent": self._agent_json(), "fuel": self._fuel_json(ship), "cargo": self._cargo_json(ship),
                    "transaction": transaction})

    # --- state ------------------------------------------------------------------------------------------------

    def _advance(self) -> None:
        now = self.clock.now()
        self._drift(now)
        for ship in self.ships.values():
            if ship.status == "IN_TRANSIT" and ship.arrival is not None and ship.arrival <= now:
                ship.status, ship.location = "IN_ORBIT", ship.destination

    def _drift(self, now: datetime) -> None:
        if self.drifted_at is None:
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

    # --- JSON -------------------------------------------------------------------------------------------------

    @staticmethod
    def _traits(wp: FakeWaypoint) -> list[str]:
        return (["MARKETPLACE"] if wp.marketplace else []) + (["SHIPYARD"] if wp.shipyard else []) + wp.traits

    def _waypoint_json(self, wp: FakeWaypoint) -> dict:
        return {**self._route_waypoint(wp.symbol), "orbitals": [],
                "traits": [{"symbol": t, "name": t.title(), "description": t} for t in self._traits(wp)]}

    def _route_waypoint(self, symbol: str) -> dict:
        wp = self.waypoints[symbol]
        return {"symbol": symbol, "type": wp.type, "systemSymbol": self.system, "x": wp.x, "y": wp.y}

    def _nav_json(self, ship: FakeShip) -> dict:
        now = self.clock.now().isoformat()
        return {
            "systemSymbol": self.system,
            "waypointSymbol": ship.location,
            "route": {"origin": self._route_waypoint(ship.origin),
                      "destination": self._route_waypoint(ship.destination),
                      "departureTime": (ship.departure.isoformat() if ship.departure else now),
                      "arrival": (ship.arrival.isoformat() if ship.arrival else now)},
            "status": ship.status,
            "flightMode": ship.flight_mode,
        }

    def _fuel_json(self, ship: FakeShip) -> dict:
        return {"current": ship.fuel, "capacity": ship.fuel_capacity}

    def _agent_json(self) -> dict:
        return {"accountId": "acct", "symbol": "TESTER", "headquarters": "X1-TEST-A1", "credits": self.credits,
                "startingFaction": "COSMIC", "shipCount": len(self.ships)}

    def _cargo_json(self, ship: FakeShip) -> dict:
        return {"capacity": ship.cargo_capacity, "units": ship.cargo_units,
                "inventory": [{"symbol": g, "name": g.title(), "description": g, "units": n}
                              for g, n in sorted(ship.cargo.items())]}

    def _contract_json(self, c: FakeContract) -> dict:
        return {"id": c.id, "factionSymbol": "COSMIC", "type": c.type,
                "terms": {"deadline": c.deadline.isoformat(),
                          "payment": {"onAccepted": c.on_accepted, "onFulfilled": c.on_fulfilled},
                          "deliver": [{"tradeSymbol": t.good, "destinationSymbol": t.destination,
                                       "unitsRequired": t.required, "unitsFulfilled": t.fulfilled}
                                      for t in c.terms]},
                "accepted": c.accepted, "fulfilled": c.fulfilled,
                "expiration": c.deadline_to_accept.isoformat(), "deadlineToAccept": c.deadline_to_accept.isoformat()}

    def _ship_json(self, ship: FakeShip) -> dict:
        return {
            "symbol": ship.symbol,
            "registration": {"name": ship.symbol, "factionSymbol": "COSMIC", "role": ship.role},
            "nav": self._nav_json(ship),
            "crew": {"current": 1, "required": 1, "capacity": 1, "rotation": "STRICT", "morale": 100, "wages": 0},
            **_parts_json(ship.frame, ship.reactor, ship.engine, ship.speed, ship.fuel_capacity, ship.mounts,
                          ship.modules),
            "cooldown": self._cooldown_json(ship),
            "cargo": self._cargo_json(ship),
            "fuel": self._fuel_json(ship),
        }


SURVEYOR_STRENGTH = {"MOUNT_SURVEYOR_I": 1, "MOUNT_SURVEYOR_II": 2, "MOUNT_SURVEYOR_III": 3}
SURVEYABLE_TYPES = {"ASTEROID", "ASTEROID_FIELD", "ENGINEERED_ASTEROID", "ASTEROID_BASE"}
LASER_YIELD = {"MOUNT_MINING_LASER_I": 4, "MOUNT_MINING_LASER_II": 7, "MOUNT_MINING_LASER_III": 10}  # units
LASER_COOLDOWN = {"MOUNT_MINING_LASER_I": 60, "MOUNT_MINING_LASER_II": 70, "MOUNT_MINING_LASER_III": 80}  # seconds
LASER_STRENGTH = {"MOUNT_MINING_LASER_I": 3, "MOUNT_MINING_LASER_II": 5, "MOUNT_MINING_LASER_III": 7}  # I, II as live
SURVEY_USES = {"SMALL": 3, "MODERATE": 6, "LARGE": 9}  # extractions before a survey is exhausted


MOUNT_STRENGTH = {**SURVEYOR_STRENGTH, **LASER_STRENGTH}


def _timestamp(when: datetime) -> str:
    """Like the API: milliseconds and a Z, e.g. 2026-01-01T00:01:10.000Z."""
    return when.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parts_json(frame: str, reactor: str, engine: str, speed: int, fuel_capacity: int, mounts: Sequence[str],
                modules: Sequence[str]) -> dict:
    """Frame, reactor, engine, mounts and modules, as a ship and a shipyard's `ships` entry both show them."""
    part = {"name": "p", "description": "d", "condition": 1.0, "integrity": 1.0, "requirements": {}}
    item = {"name": "p", "description": "d", "requirements": {}}
    return {
        "frame": {**part, "symbol": frame, "moduleSlots": 1, "mountingPoints": 1, "fuelCapacity": fuel_capacity},
        "reactor": {**part, "symbol": reactor, "powerOutput": 1},
        "engine": {**part, "symbol": engine, "speed": speed},
        "modules": [{**item, "symbol": m} for m in modules],
        "mounts": [{**item, "symbol": m, **({"strength": MOUNT_STRENGTH[m]} if m in MOUNT_STRENGTH else {})}
                   for m in mounts],
    }


def _ok(data: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"data": data})


def _page(params, items: list) -> httpx.Response:
    """Paginated like the real API: `page` from 1, `limit` 1-20 (default 10)."""
    page, limit = int(params.get("page", 1)), int(params.get("limit", 10))
    if not 1 <= limit <= 20 or page < 1:
        return _error(400, 4000, "invalid page or limit")
    return httpx.Response(200, json={"data": items[(page - 1) * limit:page * limit],
                                     "meta": {"total": len(items), "page": page, "limit": limit}})


def _error(status: int, code: int, message: str, data: dict | None = None) -> httpx.Response:
    error = {"code": code, "message": message, **({"data": data} if data is not None else {})}
    return httpx.Response(status, json={"error": error})
