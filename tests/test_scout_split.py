"""Scouting shares: the balanced tour split, the matching that keeps probes on their markets, first-read order."""
from types import SimpleNamespace

from support.cache import T0, market, store_market
from support.scout import GRID, grid_coords

from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState, Seat, balanced_shares, rotation_cost, split_tour, system_shares
from actors.scout.rotation import next_market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.state import state_from_dict
from runtime.store import StateStore

COORDS = grid_coords()
MARKETS = sorted(COORDS)
LINE = {"M1": (0, 0), "M2": (40, 0), "M3": (80, 0), "M4": (0, 300)}


def test_split_covers_every_market_once_in_compact_pieces_of_about_equal_work():
    for k in (1, 2, 3, 4):
        pieces = split_tour(MARKETS, COORDS, k)
        assert len(pieces) == k and sorted(m for p in pieces for m in p) == MARKETS
        costs = [rotation_cost(p, COORDS) for p in pieces]
        assert max(costs) <= 1.5 * min(costs)
        assert split_tour(list(reversed(MARKETS)), COORDS, k) == pieces  # deterministic, whatever the input order
    assert split_tour(MARKETS, COORDS, 20) == [[m] for m in split_tour(MARKETS, COORDS, 1)[0]]  # one each, at most
    assert split_tour([], COORDS, 3) == [] and split_tour(MARKETS, COORDS, 0) == []
    # An outlying market is a piece of its own rather than half of the work of the others.
    assert split_tour(list(LINE), LINE, 2) == [["M4"], ["M1", "M2", "M3"]]


def test_a_newcomer_gets_a_piece_and_running_probes_keep_theirs():
    alone = balanced_shares(MARKETS, COORDS, {"P1": Seat(f"{GRID}-G00")})
    assert list(alone) == ["P1"] and sorted(alone["P1"]) == MARKETS
    # P1 scouts everything; P2 joins at the far corner: P1 keeps the half near itself, P2 gets the other.
    two = balanced_shares(MARKETS, COORDS, {"P1": Seat(f"{GRID}-G00", MARKETS), "P2": Seat(f"{GRID}-G32")})
    assert f"{GRID}-G00" in two["P1"] and f"{GRID}-G32" in two["P2"]
    assert sorted(two["P1"] + two["P2"]) == MARKETS and abs(len(two["P1"]) - len(two["P2"])) <= 2
    assert two["P2"][0] == f"{GRID}-G32" and two["P1"][0] == f"{GRID}-G00"  # each starts where it is
    # Once both scout their shares, wherever they are, the split stays the same: a fixed point.
    moved = {"P1": Seat(f"{GRID}-G32", two["P1"]), "P2": Seat(f"{GRID}-G00", two["P2"])}
    assert {s: sorted(m) for s, m in balanced_shares(MARKETS, COORDS, moved).items()} == \
        {s: sorted(m) for s, m in two.items()}
    # More probes than markets: the spare ones get nothing.
    spare = balanced_shares(["M1", "M2"], LINE, {"P1": Seat("M1"), "P2": Seat("M2"), "P3": Seat("M3")})
    assert spare == {"P1": ["M1"], "P2": ["M2"]}


def test_probes_adopting_the_split_one_after_the_other_converge():
    """Each probe re-cuts at its own time, seeing the others' rotations as they are then; they end disjoint."""
    seats = {"P1": Seat(f"{GRID}-G00", MARKETS), "P2": Seat(f"{GRID}-G32"), "P3": Seat(f"{GRID}-G12")}
    for ship in ["P2", "P3", "P1", "P2", "P3", "P1"]:
        share = balanced_shares(MARKETS, COORDS, seats)[ship]
        seats[ship] = Seat(share[0], share)
    final = {ship: seat.rotation for ship, seat in seats.items()}
    assert sorted(m for r in final.values() for m in r) == MARKETS
    assert sorted(len(r) for r in final.values()) == [4, 4, 4]


def waypoints(coords: dict[str, tuple[int, int]], shipyards=()) -> list[Waypoint]:
    traits = lambda w: [{"symbol": t, "name": t, "description": t}  # noqa: E731
                        for t in ["MARKETPLACE", *(["SHIPYARD"] if w in shipyards else [])]]
    return [Waypoint.model_validate({"symbol": w, "type": "PLANET", "systemSymbol": GRID, "x": x, "y": y,
                                     "orbitals": [], "traits": traits(w), "isUnderConstruction": False})
            for w, (x, y) in coords.items()]


def test_system_shares_leave_out_what_unbalanced_probes_scout():
    fixed = ScoutProbeState(ship="F1", system=GRID, markets=[f"{GRID}-G00"])  # e.g. an allow-list job
    running = ScoutProbeState(ship="P1", system=GRID, markets=MARKETS[1:], balanced=True, current=MARKETS[1])
    shares = system_shares(GRID, waypoints(COORDS), [fixed, running], {"P2": f"{GRID}-G32"})
    assert set(shares) == {"P1", "P2"} and sorted(shares["P1"] + shares["P2"]) == MARKETS[1:]
    finished = running.model_copy(update={"status": "DONE"})
    assert system_shares(GRID, waypoints(COORDS), [finished], {}) == {}


def test_never_read_markets_come_first():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    for symbol in ["M1", "M3"]:
        store_market(cache, market(symbol, exports=["IRON_ORE"], prices={"IRON_ORE": (100, 90)}), T0, system=GRID)
    store_market(cache, market("M2", exports=["IRON_ORE"]), T0, system=GRID)  # listings only: never priced
    probe = ScoutProbeState(ship="P1", system=GRID, markets=["M1", "M2", "M3", "M4"])
    ctx = SimpleNamespace(cache=cache)
    assert next_market(probe, ctx) == "M2"
    assert next_market(probe.model_copy(update={"visited": ["M2"]}), ctx) == "M4"
    assert next_market(probe.model_copy(update={"visited": ["M2", "M4"]}), ctx) == "M1"
    assert next_market(probe, SimpleNamespace(cache=None)) == "M1"  # no cache: rotation order
    # A shipyard market counts as read only once its shipyard was read with prices too.
    yard = probe.model_copy(update={"shipyards": ["M1"], "visited": ["M2", "M4"]})
    assert next_market(yard, ctx) == "M1"
    # Never-read shipyards come before never-read markets; the waypoint the probe is at comes before everything.
    assert next_market(probe.model_copy(update={"shipyards": ["M3"]}), ctx) == "M3"
    assert next_market(probe.model_copy(update={"shipyards": ["M3"], "position": "M1"}), ctx) == "M1"
    assert next_market(probe.model_copy(update={"position": "M3"}), SimpleNamespace(cache=None)) == "M3"


def test_first_read_progress():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    assert cache.reader.first_read(GRID) is None  # the waypoints are not cached
    coords = {"M1": (0, 0), "M2": (10, 0)}
    cache.store(FetchWaypointsState(system=GRID, result=waypoints(coords, shipyards=["M2"]), fetched_at=T0,
                                    complete=True, total=2))
    progress = cache.reader.first_read(GRID)
    assert (progress.markets, progress.markets_priced, progress.shipyards) == (2, 0, 1) and not progress.complete
    for symbol in coords:
        store_market(cache, market(symbol, exports=["IRON_ORE"], prices={"IRON_ORE": (100, 90)}), T0, system=GRID)
    progress = cache.reader.first_read(GRID)
    assert progress.unread_markets == [] and progress.unread_shipyards == ["M2"] and not progress.complete


def test_probes_stored_before_the_split_resume_at_the_same_market():
    old = {"kind": "scout_probe", "ship": "P1", "system": GRID, "markets": ["M1", "M2", "M3"], "cursor": 2,
           "status": "RUNNING", "phase": "READ", "parent_id": None}
    probe = state_from_dict(old)
    assert (probe.current, probe.visited, probe.balanced) == ("M3", ["M1", "M2"], True)
    child = state_from_dict({**old, "parent_id": "abc", "cursor": 0})  # ScoutMarkets' probe: keeps its rotation
    assert (child.current, child.visited, child.balanced) == ("M1", [], False)
    assert state_from_dict(probe.model_dump(mode="json")).visited == ["M1", "M2"]  # new states load as stored
