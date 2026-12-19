"""The fake's contract endpoints."""
import httpx

from harness.fake_server.fakes import FakeContract, FakeShip, FakeTerm
from harness.fake_server.responses import _error, _ok, _refusal, _unload
from harness.fake_server.siphon import _Siphon


class _Contracts(_Siphon):
    """Negotiating, accepting, delivering and fulfilling contracts."""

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
        term = next((t for t in contract.terms if t.good == symbol), None)
        refused = _refusal((ship is None, 404, 3000, "ship not found"), *self._open_checks(contract)) or \
            _refusal((ship.status != "DOCKED", 400, 4244, "ship is not docked"),
                     (term is None, 400, 4508, f"the contract does not ask for {symbol}")) or \
            _refusal(*_delivery_checks(ship, term, symbol, units))
        if refused is not None:
            return refused
        _unload(ship.cargo, symbol, units)
        term.fulfilled += units
        return _ok({"contract": self._contract_json(contract), "cargo": self._cargo_json(ship)})

    def _open_checks(self, contract: FakeContract) -> list[tuple]:
        """`_refusal` checks: accepted, not fulfilled, before its deadline."""
        return [(not contract.accepted, 400, 4505, "contract not accepted"),
                (contract.fulfilled, 400, 4504, "contract already fulfilled"),
                (self.clock.now() > contract.deadline, 400, 4503, "contract deadline has passed")]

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


def _delivery_checks(ship: FakeShip, term: FakeTerm, symbol: str, units: int) -> list[tuple]:
    """`_refusal` checks of delivering `units` of `symbol` for `term`."""
    return [(ship.location != term.destination, 400, 4510, f"{symbol} is delivered at {term.destination}"),
            (units < 1 or term.fulfilled + units > term.required, 400, 4509, "delivery exceeds the units required"),
            (ship.cargo.get(symbol, 0) < units, 400, 4219, f"the ship does not hold {units} {symbol}")]
