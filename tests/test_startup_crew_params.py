"""The startup's extraction crew forwards the config's site params (prefer_goods, goods, ...) and its store and
transport roles to the extraction operation."""
from support.startup import config, hooks, options, world
from support.startup_obs import observation

from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.crew import extraction_crew, start_command

PARAMS = {"MINE": {"prefer_goods": ["QUARTZ_SAND"], "goods": {"QUARTZ_SAND": "keep", "ICE_WATER": "jettison"},
                   "backup": {"QUARTZ_SAND": "transport"}}}


def test_the_start_command_forwards_the_configured_site_params_and_the_store_and_transport_roles():
    cfg = config(extraction_site_params=PARAMS)
    cmd = start_command(extraction_crew(observation("FPMMVSHHH"), cfg), [])
    mine, gas = cmd.params["sites"]
    assert mine["prefer_goods"] == ["QUARTZ_SAND"] and mine["goods"]["ICE_WATER"] == "jettison"
    assert mine["backup"] == {"QUARTZ_SAND": "transport"} and "prefer_goods" not in gas
    assert [e.ship for e in cmd.ships["store"]] == ["A-7", "A-8"] and cmd.ships["transport"] == ["A-9"]


def test_without_config_the_sites_carry_only_waypoint_mode_and_drift():
    cmd = start_command(extraction_crew(observation("FPMMVSHHH"), config()), [])
    assert all(set(s) == {"waypoint", "mode", "drift"} for s in cmd.params["sites"])


async def test_the_params_reach_the_running_extraction(tmp_path):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path, target_credits=600_000, extraction_site_params=PARAMS)
    progress = await run_startup(run, hooks(server, store))
    assert progress.phase is Phase.DONE
    sites = next(s for s in store.load() if s.kind == "extraction").sites
    mine = next(s for s in sites if s.mode == "MINE")
    assert mine.prefer_goods == ["QUARTZ_SAND"] and mine.goods == {"QUARTZ_SAND": "keep", "ICE_WATER": "jettison"}
    assert mine.backup == {"QUARTZ_SAND": "transport"}
