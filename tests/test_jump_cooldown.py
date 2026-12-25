"""The jump cooldown planners use: the one our jumps reported, the guess only where none was observed."""
from support.jump import G1, G2, HOME, NB, gate_cache, two_systems

from actors.jump import DEFAULT_JUMP_COOLDOWN, JumpState, cached_links, gate_view, jump_cooldown
from actors.prospect.opportunities import trade_links as prospect_links
from actors.trade.systems import trade_reach
from harness.crash import run_actor
from runtime.state import Status
from runtime.store import StateStore


async def jumped(cooldown: int):
    """A cache after JumpTo took a ship from G1 to G2 in a world whose jumps cool down `cooldown` seconds."""
    server, store = two_systems(), StateStore.in_memory()
    server.jump_cooldown = cooldown
    server.ships["SHIP-1"].location, server.ships["SHIP-1"].status = G1, "IN_ORBIT"
    cache = gate_cache(store)
    final, _ = await run_actor(server, store, JumpState(ship="SHIP-1", gate=G2), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    return cache.reader


async def test_the_reader_returns_the_cooldown_a_jump_reported():
    reader = gate_cache(StateStore.in_memory()).reader
    assert reader.jump_cooldown(HOME, NB) is None
    reader = await jumped(240)
    assert reader.jump_cooldown(HOME, NB) == 240
    assert reader.jump_cooldown(NB, HOME) == 240  # the pair never jumped: the latest of any jump
    assert jump_cooldown(reader, G1, G2) == 240 and jump_cooldown(reader) == 240


async def test_the_latest_observation_wins():
    server, store = two_systems(), StateStore.in_memory()
    cache = gate_cache(store)
    cache.note_jump_cooldown(HOME, NB, 240, server.clock.now())
    cache.note_jump_cooldown(HOME, NB, 90, server.clock.now())
    cache.note_jump_cooldown(HOME, NB, 500, server.clock.now().replace(year=2000))  # an older report: ignored
    assert cache.reader.jump_cooldown(HOME, NB) == 90


async def test_without_an_observation_the_default_is_planned():
    reader = gate_cache(StateStore.in_memory()).reader
    assert jump_cooldown(reader, G1, G2) == DEFAULT_JUMP_COOLDOWN
    assert {link.cooldown for link in cached_links(reader, HOME)} == {DEFAULT_JUMP_COOLDOWN}


async def test_planners_use_the_observed_cooldown():
    reader = await jumped(240)
    assert {link.cooldown for link in cached_links(reader, HOME)} == {240}
    assert {link.cooldown for link in trade_reach(reader, HOME, True).links} == {240}
    assert {link.cooldown for link in prospect_links(reader)} == {240}
    assert {c.cooldown for c in gate_view(reader, HOME).connections} == {240}
    assert {link.cooldown for link in trade_reach(reader, HOME, True, cooldown=77).links} == {77}  # explicit wins
