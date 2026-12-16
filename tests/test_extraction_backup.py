"""Kept goods without a store (held in the extractor's own hold) and their backup where there is no room."""
from support.extraction import extraction, mine_site, seed, seeded_cache, world
from support.extraction_diversion import OP, claim, contract_world
from support.sell_here import GM, sell_here_world, selling_here

from actors.extraction import SiteSpec
from actors.holdroom import excess_units
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

GAS_HOLD = 40


def test_the_hold_keeps_what_it_has_room_for_in_priority_order():
    cargo = {"A": 5, "B": 6, "C": 3}
    assert excess_units(cargo, ["A", "B"], 12, 2) == {"B": 1} and excess_units(cargo, ["B", "A"], 12, 2) == {"A": 1}
    assert excess_units(cargo, ["A", "B", "C"], 100, 5) == {} and excess_units(cargo, ["A"], 4, 4) == {"A": 5}
    assert excess_units({}, ["A"], 0, 0) == {}


def keeping(**site) -> SiteSpec:
    """AST without a store: M1 keeps IRON_ORE in its own hold (a bigger one, below)."""
    return mine_site(store=None, want_store=False, goods={"IRON_ORE": "keep"}, **site)


def big_hold(server, ship: str = "M1", capacity: int = 20):
    server.ships[ship].cargo_capacity = capacity
    return server


async def run(server, state, cache=seeded_cache):
    final, _ = await run_actor(server, StateStore.in_memory(), state, cache=cache)
    assert final.status is Status.DONE, final.last_error
    return final


def aboard(server, ship="M1") -> dict[str, int]:
    return dict(server.ships[ship].cargo)


def spy_on_jettison(server) -> set[tuple[str, str]]:
    """The (ship, good) pairs the server saw jettisoned."""
    seen, original = set(), server._jettison

    def jettison(ship, body):
        seen.add((ship.symbol, body.get("symbol")))
        return original(ship, body)
    server._jettison = jettison
    return seen


async def test_an_extractor_keeps_kept_goods_in_its_hold_and_never_stalls():
    server = big_hold(world(), capacity=40)
    final = await run(server, extraction(sites=[keeping()], max_trips=1))
    held = aboard(server).get("IRON_ORE", 0)
    assert held > 0 and "IRON_ORE" not in final.sold  # what it keeps is never sold: it had room for it
    assert final.carried["M1"].get("IRON_ORE") == held
    assert held <= 40 - final.max_yield["M1"] and final.sold.get("COPPER_ORE")  # room left for another extraction


async def test_what_the_hold_has_no_room_for_goes_by_the_backup():
    for backup, jettisoned, sold in (("jettison", True, False), ("best", False, True), ("transport", False, True)):
        server = big_hold(world(), capacity=8)
        dumped = spy_on_jettison(server)
        final = await run(server, extraction(sites=[keeping(backup={"IRON_ORE": backup})], max_trips=3))
        assert aboard(server).get("IRON_ORE", 0) <= 8 - final.max_yield["M1"], backup
        assert (("M1", "IRON_ORE") in dumped) == jettisoned, backup
        assert bool(final.sold.get("IRON_ORE")) == sold, (backup, final.sold)


async def test_the_default_backup_is_the_sites_sale_mode():
    server = big_hold(sell_here_world(), "D1", GAS_HOLD)
    site = SiteSpec(waypoint="X1-TEST-GAS", mode="SIPHON", extractors=["D1"], want_store=False, sale="here",
                    sell_at=[GM], goods={"HYDROCARBON": "keep"})
    final = await run(server, selling_here([site], max_trips=2), cache=lambda s: seed(
        SqlFetchCache(s.engine), sell_here_world()))
    assert aboard(server, "D1").get("HYDROCARBON", 0) > 0 and final.sold.get("LIQUID_HYDROGEN")


async def test_a_diversion_collects_the_goods_an_extractor_holds_itself():
    server = big_hold(contract_world(units=8), capacity=40)
    state = extraction(actor_id=OP, sites=[keeping()], max_trips=3, diversions=[claim(units=8)])
    final = await run(server, state)
    assert server.contracts["C1"].terms[0].fulfilled > 0 and final.diversions[0].delivered > 0


async def test_an_extraction_keeping_in_the_extractors_hold_is_crash_safe():
    def state():
        return extraction(sites=[keeping(backup={"IRON_ORE": "best"})], max_trips=1)
    report = await assert_crash_safe(lambda: big_hold(world(), capacity=8), state, cache=seeded_cache, extra_actors=1)
    assert report.scenarios == report.expected_scenarios
