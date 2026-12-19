"""The startup's extraction never picks a site its ships cannot reach and leave (the live NoRouteError loop)."""
from support.startup import hooks, options
from support.startup_far import FAR_AST, NEAR_AST, far_world

from runtime.store import StateStore
from scripts.startup import Phase, run_startup


def _extraction_sites(store) -> list[tuple[str, str, bool]]:
    state = next(s for s in store.load() if s.kind == "extraction")
    return [(s.waypoint, s.mode, s.drift) for s in state.sites]


async def test_the_survey_tour_and_the_site_choice_skip_the_far_asteroid_for_the_reachable_one(tmp_path):
    server, store = far_world(), StateStore.in_memory()
    progress = await run_startup(options(tmp_path), hooks(server, store))
    assert progress.phase is Phase.DONE and "extraction_started" in progress.milestones
    assert "extraction_skipped" not in progress.milestones
    mining = [site for site in _extraction_sites(store) if site[1] == "MINE"]
    assert mining == [(NEAR_AST, "MINE", False)]
    assert not [d for d in progress.decisions if d.ok is False]


async def test_a_world_with_only_a_far_asteroid_mines_it_by_drifting(tmp_path):
    server, store = far_world(reachable=False), StateStore.in_memory()
    progress = await run_startup(options(tmp_path), hooks(server, store))
    assert "extraction_started" in progress.milestones and "extraction_skipped" not in progress.milestones
    assert (FAR_AST, "MINE", True) in _extraction_sites(store)


async def test_without_drift_a_world_with_only_a_far_asteroid_says_so_at_once_and_mines_nothing(tmp_path):
    server, store = far_world(reachable=False), StateStore.in_memory()
    progress = await run_startup(options(tmp_path, extraction_drift=False), hooks(server, store))
    entered = progress.milestones["EXTRACTION"]
    said = next(d for d in progress.decisions if "no reachable mining site" in d.text)
    assert (said.at - entered).total_seconds() < 3600 and FAR_AST in said.text
    assert [mode for _, mode, _ in _extraction_sites(store)] == ["SIPHON"]  # the gas giant still runs
