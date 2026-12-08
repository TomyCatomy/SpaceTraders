"""The fake's survey and extract endpoints."""
import random
from datetime import datetime, timedelta

import httpx

from harness.fake_server.fakes import FakeShip, FakeWaypoint
from harness.fake_server.flight import _Flight
from harness.fake_server.responses import _error, _ok, _refusal, _timestamp
from harness.fake_server.rules import LASER_COOLDOWN, LASER_YIELD, SURVEY_USES, SURVEYABLE_TYPES, SURVEYOR_STRENGTH


class _Mining(_Flight):
    """Surveying and extracting."""

    def _survey(self, ship: FakeShip, body: dict) -> httpx.Response:
        strength = sum(SURVEYOR_STRENGTH.get(m, 0) for m in ship.mounts)
        refused = _refusal((not strength, 400, 4240, "ship has no surveyor mount"),
                           *self._at_deposits(ship, 4223, "ship must be in orbit to survey", 4222,
                                              "this waypoint cannot be surveyed"))
        if refused is not None:
            return refused
        surveys = [self._make_survey(self.waypoints[ship.location]) for _ in range(strength)]
        ship.cooldown_total = self.survey_cooldown
        ship.cooldown_until = self.clock.now() + timedelta(seconds=self.survey_cooldown)
        return _ok({"cooldown": self._cooldown_json(ship), "surveys": surveys}, status=201)

    def _at_deposits(self, ship: FakeShip, orbit_code: int, orbit_message: str, site_code: int,
                     site_message: str) -> list[tuple]:
        """`_refusal` checks shared by survey and extract: in orbit at a waypoint with deposits, off cooldown."""
        wp = self.waypoints[ship.location]
        cooling = ship.cooldown_until is not None and ship.cooldown_until > self.clock.now()
        return [(ship.status == "IN_TRANSIT", 400, 4214, "ship is in transit"),
                (ship.status != "IN_ORBIT", 400, orbit_code, orbit_message),
                (wp.type not in SURVEYABLE_TYPES or not wp.deposits, 400, site_code, site_message),
                (cooling, 409, 4000, "ship is on cooldown", {"cooldown": self._cooldown_json(ship)})]

    def _make_survey(self, wp: FakeWaypoint) -> dict:
        rng = random.Random(f"{wp.symbol}:{wp.surveyed}")
        wp.surveyed += 1
        expiration = self.clock.now() + timedelta(minutes=rng.randint(*self.survey_minutes))
        survey = {"signature": f"{wp.symbol}-{wp.surveyed:03d}{rng.getrandbits(24):06X}", "symbol": wp.symbol,
                  "deposits": [{"symbol": rng.choice(wp.deposits)} for _ in range(rng.randint(3, 6))],
                  "expiration": _timestamp(expiration), "size": rng.choice(["SMALL", "MODERATE", "LARGE"])}
        self.surveys[survey["signature"]] = survey
        return survey

    def _extract(self, ship: FakeShip, body: dict, survey: dict | None = None) -> httpx.Response:
        lasers = [m for m in ship.mounts if m in LASER_YIELD]
        refused = _refusal((not lasers, 400, 4243, "ship has no mining laser"),
                           *self._at_deposits(ship, 4236, "ship must be in orbit to extract", 4205,
                                              "nothing can be extracted here")) or \
            (None if survey is None else self._survey_refusal(ship, survey))
        if refused is not None:
            return refused
        good = self._next_yield(ship, survey)  # used up even when the hold turns out full, as before
        if ship.cargo_units >= ship.cargo_capacity:
            return _error(400, 4228, "the cargo hold is full")
        units = min(ship.cargo_capacity - ship.cargo_units, sum(LASER_YIELD[m] for m in lasers))
        ship.cargo[good] = ship.cargo.get(good, 0) + units
        ship.cooldown_total = max(LASER_COOLDOWN[m] for m in lasers)
        ship.cooldown_until = self.clock.now() + timedelta(seconds=ship.cooldown_total)
        self.extractions.append((ship.symbol, good, units, None if survey is None else survey.get("signature")))
        return _ok({"extraction": {"shipSymbol": ship.symbol, "yield": {"symbol": good, "units": units}},
                    "cooldown": self._cooldown_json(ship), "cargo": self._cargo_json(ship), "modifiers": [],
                    "events": []}, status=201)

    def _survey_refusal(self, ship: FakeShip, survey: dict) -> httpx.Response | None:
        signature = survey.get("signature")
        if signature not in self.surveys or survey != self.surveys[signature]:
            return _error(400, 4220, "the survey failed verification")
        expired = datetime.fromisoformat(survey["expiration"]) <= self.clock.now()
        return _refusal((survey["symbol"] != ship.location, 400, 4270, "the survey is of another waypoint"),
                        (expired, 400, 4221, "the survey has expired"),
                        (self.survey_uses.get(signature, 0) >= SURVEY_USES[survey["size"]], 400, 4224,
                         "the survey is exhausted"))

    def _next_yield(self, ship: FakeShip, survey: dict | None) -> str:
        """The good extracted: the survey's deposits in turn, else the waypoint's (each call uses one)."""
        if survey is None:
            wp = self.waypoints[ship.location]
            wp.extracted += 1
            return wp.deposits[(wp.extracted - 1) % len(wp.deposits)]
        uses = self.survey_uses.get(survey["signature"], 0)
        self.survey_uses[survey["signature"]] = uses + 1
        return survey["deposits"][uses % len(survey["deposits"])]["symbol"]

    def _extract_with_survey(self, ship: FakeShip, body: dict) -> httpx.Response:
        return self._extract(ship, body, survey=body)
