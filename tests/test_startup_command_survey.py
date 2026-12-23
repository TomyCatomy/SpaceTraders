"""The command ship's first survey tour: wanted only until a usable site, once, out of the pool only when empty."""
from support.extraction import AST, B1, T0, seed
from support.extraction import world as extraction_world
from support.startup import A1, AGENT, config, hooks, options, world
from support.startup_obs import NOW, observation, pool, progress

from actors.extraction.candidates import most_promising
from actors.jobs import JOBS, JobContext, ShipInfo
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from scripts.startup import run_startup
from scripts.startup.api import AddMembers, RemoveMembers
from scripts.startup.observe_survey import COMMAND_SURVEY_RULE
from scripts.startup.phases.command import command_ship
from scripts.startup.policy import COMMAND_SURVEYED, SURVEYS_DONE, command_survey_wanted, desired_policy
from scripts.startup.progress import Phase

CFG = config()


def obs(**kwargs):
    return observation("FPH", command_targets=True, **kwargs)


def rule_ids(o, prog, phase=Phase.FLEET):
    return [r.id for r in desired_policy(phase, o, prog, CFG).rules]


def state(phase=Phase.FLEET, mode="contract", **milestones):
    prog = progress(phase, **milestones)
    prog.command_mode, prog.command_mode_at = mode, NOW
    return prog


def test_the_tour_is_wanted_from_fleet_until_surveys_or_one_attempt():
    assert command_survey_wanted(Phase.FLEET, obs(), state(), CFG)
    assert command_survey_wanted(Phase.GATE, obs(), state(Phase.GATE), CFG)
    assert not command_survey_wanted(Phase.TRADE, obs(), state(Phase.TRADE), CFG)
    assert not command_survey_wanted(Phase.FLEET, observation("FP"), state(), CFG)  # nothing to survey
    assert not command_survey_wanted(Phase.FLEET, obs(command_surveyed=True), state(), CFG)
    for done in (SURVEYS_DONE, COMMAND_SURVEYED):
        assert not command_survey_wanted(Phase.FLEET, obs(), state(**{done: NOW}), CFG)


def test_the_tour_rule_comes_before_the_contract_rule_and_goes_after_it_started():
    assert rule_ids(obs(), state())[:2] == [COMMAND_SURVEY_RULE, "startup-contract"]
    rule = desired_policy(Phase.FLEET, obs(), state(), CFG).rules[0]
    assert rule.match.ships == ["A-1"]
    assert rule.do.start.params["limit"] == 3 and rule.do.start.params["empty_hold"]
    assert COMMAND_SURVEY_RULE not in rule_ids(obs(), state(**{COMMAND_SURVEYED: NOW}))


def test_a_trading_command_ship_leaves_the_pool_empty_and_joins_again_after():
    o = obs(running=[pool("A-1", "A-3")])
    leave = command_ship(o, state(mode="trade"), CFG, Phase.FLEET)
    assert [type(a.command) for a in leave if a.command] == [RemoveMembers]
    loaded = obs(running=[pool("A-1", "A-3")])
    loaded.ships["A-1"].cargo_units = 5
    assert not [a for a in command_ship(loaded, state(mode="trade"), CFG, Phase.FLEET) if a.command]
    out = obs(running=[pool("A-3")])
    assert not [a for a in command_ship(out, state(mode="trade"), CFG, Phase.FLEET) if a.command]  # stays out
    after = obs(running=[pool("A-3")], command_surveyed=True)
    actions = command_ship(after, state(mode="trade"), CFG, Phase.FLEET)
    assert [a.milestone for a in actions if a.milestone] == [COMMAND_SURVEYED]
    assert [type(a.command) for a in actions if a.command] == [AddMembers]


def _info(**kwargs) -> ShipInfo:
    return ShipInfo(symbol="SV", role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint=A1,
                    nav_status="DOCKED", mounts=["MOUNT_SURVEYOR_I"], **kwargs)


def test_the_job_takes_the_most_promising_sites_and_no_loaded_hold():
    server = extraction_world()
    server.add_asteroid("X1-TEST-RARE", 50, 0, [], traits=("RARE_METAL_DEPOSITS",))
    server.add_good(B1, "MERITIUM_ORE", "IMPORT", price=1_100, volume=10, sell=1_000)
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), server)
    assert most_promising(cache.reader, "X1-TEST", [AST, "X1-TEST-RARE"], 2) == ["X1-TEST-RARE", AST]
    context = JobContext(now=T0, cache=cache)
    job = JOBS.get("survey_sites")
    tour = job.build(_info(), {"limit": 1}, context)
    assert [s.waypoint for s in tour.steps] == ["X1-TEST-RARE"]
    assert job.build(_info(cargo_units=1), {"empty_hold": True}, context) is None


async def test_a_run_surveys_once_with_the_command_ship_and_then_goes_on(tmp_path):
    server, store = world(), StateStore.in_memory()
    server.ships[f"{AGENT}-1"].mounts = ["MOUNT_SURVEYOR_I"]
    # no bought surveyor: else whether it or the command ship gets to the sites first is a matter of timing
    progress_ = await run_startup(options(tmp_path, surveyors=0), hooks(server, store))

    assert progress_.phase is Phase.DONE and COMMAND_SURVEYED in progress_.milestones
    records = next(s for s in store.load() if s.kind == "dispatcher").operations.values()
    tours = [r for r in records if r.origin.rule_id == COMMAND_SURVEY_RULE]
    assert len(tours) == 1
    assert any(r.origin.rule_id == "startup-contract" and r.started_at > tours[0].started_at for r in records)
    assert not [d for d in progress_.decisions if d.ok is False]
    assert COMMAND_SURVEY_RULE not in [r.id for r in next(s for s in store.load()
                                                          if s.kind == "dispatcher").policy.rules]
