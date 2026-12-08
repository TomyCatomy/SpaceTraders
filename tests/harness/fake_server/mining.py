"""The fake's survey and extract endpoints."""
import random
from datetime import datetime, timedelta

import httpx

from harness.fake_server.fakes import FakeShip, FakeWaypoint
from harness.fake_server.flight import _Flight
from harness.fake_server.responses import _error, _ok, _timestamp
from harness.fake_server.rules import LASER_COOLDOWN, LASER_YIELD, SURVEY_USES, SURVEYABLE_TYPES, SURVEYOR_STRENGTH


class _Mining(_Flight):
    """Surveying and extracting."""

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
