"""Jumping: the client call against the FakeServer's rules, the ledger and write-back, JumpTo and its crash replay."""
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from support.jump import FAR_GATE, G1, G2, M1, T0, gate_cache, two_systems

from actors.jump import JumpState
from harness.crash import assert_crash_safe, make_api, run_actor
from models.fleet.actions import JumpResponse
from runtime.ledger import ledger_entries
from runtime.state import Status
from runtime.store import StateStore


def at_gate(status: str = "IN_ORBIT", **kwargs):
    server = two_systems(**kwargs)
    ship = server.ships["SHIP-1"]
    ship.location, ship.status = G1, status
    return server


async def refused(game, gate: str) -> int:
    with pytest.raises(httpx.HTTPStatusError) as error:
        await game.fleet.jump("SHIP-1", gate)
    return error.value.response.json()["error"]["code"]


async def test_a_jump_needs_orbit_at_a_built_gate_and_a_built_connected_destination():
    server = at_gate(status="DOCKED")
    game = make_api(server.transport())
    assert await refused(game, G2) == 4236  # docked
    server.ships["SHIP-1"].status = "IN_ORBIT"
    assert await refused(game, FAR_GATE) == 4262  # connected, still being built
    assert await refused(game, M1) == 4255  # not a connected gate
    server.ships["SHIP-1"].location = "X1-TEST-A1"
    assert await refused(game, G2) == 4254  # not at a gate
    server.ships["SHIP-1"].location = G1
    server.waypoints[G1].materials = {"FAB_MATS": (10, 9)}
    assert await refused(game, G2) == 4256  # our gate is not finished
    assert server.jumps == [] and server.credits == 100_000


async def test_a_jump_moves_the_ship_buys_antimatter_and_starts_a_cooldown():
    server = at_gate()
    game = make_api(server.transport())
    result = await game.fleet.jump("SHIP-1", G2)
    assert isinstance(result, JumpResponse)
    assert (result.nav.systemSymbol, result.nav.waypointSymbol, result.nav.status) == ("X1-NB", G2, "IN_ORBIT")
    t = result.transaction
    assert (t.waypointSymbol, t.tradeSymbol, t.type, t.units, t.totalPrice) == (G1, "ANTIMATTER", "PURCHASE", 1, 5000)
    assert result.agent.credits == 95_000 and result.cooldown.remainingSeconds == 600
    assert await refused(game, G1) == 4000  # cooling down
    server.clock.advance(600)
    assert (await game.fleet.jump("SHIP-1", G1)).nav.waypointSymbol == G1
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G1)]
    with pytest.raises(httpx.HTTPStatusError) as error:
        await game.fleet.navigate("SHIP-1", M1)
    assert error.value.response.json()["error"]["code"] == 4202  # navigate does not leave the system


def test_the_antimatter_is_a_jump_in_the_ledger():
    server = at_gate()
    response = JumpResponse.model_validate(server._jump(server.ships["SHIP-1"], {"waypointSymbol": G2}).json()["data"])
    [entry] = ledger_entries("SHIP-1", response, ("a1", "trade"))
    assert (entry["kind"], entry["amount"], entry["good"], entry["waypoint"]) == ("JUMP", -5000, "ANTIMATTER", G1)
    assert ledger_entries("SHIP-1", SimpleNamespace(transaction=response.transaction))[0]["kind"] == "PURCHASE"


async def test_jump_to_orbits_jumps_and_writes_back():
    server, store = at_gate(status="DOCKED"), StateStore.in_memory()
    cache = gate_cache(store)
    final, calls = await run_actor(server, store, JumpState(ship="SHIP-1", gate=G2), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    assert (final.jumped, final.antimatter, final.location) == (True, 5000, G2)
    assert final.cooldown_until == server.clock.now() + timedelta(seconds=600)
    assert server.calls[-2:] == ["POST /my/ships/SHIP-1/orbit", "POST /my/ships/SHIP-1/jump"] and calls == 3
    assert cache.reader.ship("SHIP-1").value.nav.systemSymbol == "X1-NB"
    [jump] = [e for e in cache.reader.ledger() if e.kind == "JUMP"]
    assert (jump.amount, jump.ship) == (-5000, "SHIP-1")


async def test_jump_to_waits_out_the_cooldown_first():
    server = at_gate()
    server.ships["SHIP-1"].cooldown_until, server.ships["SHIP-1"].cooldown_total = T0 + timedelta(seconds=300), 300
    final, _ = await run_actor(server, StateStore.in_memory(), JumpState(ship="SHIP-1", gate=G2))
    assert final.status is Status.DONE, final.last_error
    assert server.clock.now() >= T0 + timedelta(seconds=300) and server.jumps == [("SHIP-1", G1, G2)]


async def test_jump_to_fails_at_once_where_the_gate_is_not_built():
    final, calls = await run_actor(at_gate(), StateStore.in_memory(), JumpState(ship="SHIP-1", gate=FAR_GATE))
    assert final.status is Status.FAILED and "4262" in final.last_error and calls == 2


async def test_jump_to_is_crash_safe():
    report = await assert_crash_safe(lambda: at_gate(status="DOCKED"), lambda: JumpState(ship="SHIP-1", gate=G2))
    assert report.reference_calls == 3
