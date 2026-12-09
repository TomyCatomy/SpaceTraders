"""The fake's agent registration (`POST /register`), for the startup script."""
import httpx

from harness.fake_server.jumps import _Jumps
from harness.fake_server.responses import _error, _ok


class _Register(_Jumps):
    """Registering the agent: the world's ships become its ships, the first offer its starting contract."""

    def _register(self, request: httpx.Request, body: dict) -> httpx.Response:
        """Like the API: needs the account token as Bearer; answers agent, contract, faction, ships and a token."""
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return _error(401, 4100, "registering needs an account token")
        symbol, faction = str(body.get("symbol", "")).upper(), body.get("faction", "COSMIC")
        if symbol in self.registered:
            return _error(409, 4111, f"agent symbol {symbol} has already been claimed")
        if not self.offers:
            return _error(500, 0, "the fake world needs a contract offer to register (the starting contract)")
        self.registered.append(symbol)
        self.account_tokens.append(auth.removeprefix("Bearer "))
        self.agent_symbol, self.faction = symbol, faction
        contract = self.offers.pop(0)
        self.contracts[contract.id] = contract
        faction_json = {"symbol": faction, "name": faction.title(), "description": faction,
                        "headquarters": "X1-TEST-A1", "traits": [], "isRecruiting": True}
        return _ok({"agent": self._agent_json(), "contract": self._contract_json(contract), "faction": faction_json,
                    "ships": [self._ship_json(s) for s in self.ships.values()], "token": f"token-{symbol}"},
                   status=201)
