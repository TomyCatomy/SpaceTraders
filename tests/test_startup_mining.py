"""The mining site added to a running extraction, and the surveyors' split tours."""
from support.startup import config
from support.startup_obs import observation, progress

from actors.extraction import ExtractionState, SiteSpec
from scripts.startup.api import AddMembers, SetExtractionSale
from scripts.startup.phases.mining import add_mining
from scripts.startup.policy import MINING_STARTED, SURVEYS_DONE, survey_rules
from scripts.startup.progress import Phase
from scripts.startup.sites import SiteChoice, SiteView

NEAR = "X1-TEST-NEAR"
MINE = SiteView([SiteChoice(NEAR, False, ("IRON_ORE",))], [NEAR], [NEAR])


def gas_only(*sites, **kwargs):
    """A running extraction (the gas giant, plus `sites`) and what the script sees with the mining fleet free."""
    gas = SiteSpec(waypoint="X1-TEST-GAS", mode="SIPHON", extractors=["A-6"], store="A-8")
    op = ExtractionState(sites=[gas, *sites], transports=["A-9"])
    obs = observation("FPMMVSHHH", **{"surveys": 1, "sites": {"MINE": MINE}, **kwargs})
    return obs, op


def added(obs, op, run=None):
    [action] = add_mining(obs, run or progress(Phase.GATE), config(), op)
    return action


def test_mining_waits_for_a_survey_then_joins_the_running_extraction():
    obs, op = gas_only(surveys=0)
    assert added(obs, op).waiting
    obs, op = gas_only()
    order = added(obs, op).command
    assert isinstance(order, AddMembers) and (order.role, order.site, order.mode) == ("extractor", NEAR, "MINE")
    assert order.ships == ["A-3", "A-4"]


def test_a_drone_that_carries_for_the_sites_is_not_waited_for_as_a_miner():
    obs, op = gas_only()
    op.transports = ["A-9", "A-3"]
    assert added(obs, op).command.ships == ["A-4"]


def test_the_surveyor_follows_and_then_it_has_started():
    site = SiteSpec(waypoint=NEAR, mode="MINE", extractors=["A-3", "A-4"])
    obs, op = gas_only(site)
    assert added(obs, op).command.role == "surveyor"
    site.surveyor = "A-5"
    assert added(obs, op).milestone == MINING_STARTED


def test_a_good_the_plan_wants_is_kept_at_the_added_site():
    from scripts.startup.phases import mining
    obs, op = gas_only(SiteSpec(waypoint=NEAR, mode="MINE", extractors=["A-3"], surveyor="A-5"))
    inputs, mining.plan_inputs = mining.plan_inputs, lambda *_: ["IRON_ORE", "QUARTZ_SAND"]
    try:
        order = added(obs, op).command
    finally:
        mining.plan_inputs = inputs
    assert isinstance(order, SetExtractionSale) and order.prefer_goods == ["IRON_ORE"]
    assert order.goods == {"IRON_ORE": "keep"}


def test_the_configured_params_are_set_on_the_added_site():
    site = SiteSpec(waypoint=NEAR, mode="MINE", extractors=["A-3", "A-4"], surveyor="A-5")
    obs, op = gas_only(site)
    params = {"prefer_goods": ["IRON_ORE"], "goods": {"IRON_ORE": "keep"}, "backup": {"IRON_ORE": "transport"}}
    cfg = config(extraction_site_params={"MINE": params})
    [action] = add_mining(obs, progress(Phase.GATE), cfg, op)
    order = action.command
    assert isinstance(order, SetExtractionSale)
    assert (order.prefer_goods, order.goods, order.backup) == tuple(params.values())
    site.prefer_goods, site.goods, site.backup = params.values()
    [action] = add_mining(obs, progress(Phase.GATE), cfg, op)
    assert action.milestone == MINING_STARTED


def test_each_surveyor_tours_its_own_share_and_the_extra_ones_go_on_until_mining_starts():
    obs, run = observation("FPVVV"), progress(Phase.GATE)
    rules = survey_rules(obs, run, config(surveyors=3))
    assert [r.do.start.params["share"] for r in rules] == [[0, 3], [1, 3], [2, 3]]
    run.milestones[SURVEYS_DONE] = obs.now
    assert [r.id for r in survey_rules(obs, run, config(surveyors=3))] == ["startup-survey-2", "startup-survey-3"]
    run.milestones[MINING_STARTED] = obs.now
    assert survey_rules(obs, run, config(surveyors=3)) == []


def test_surveys_of_sites_not_worth_working_keep_the_first_surveyor_surveying():
    """Seen live: two far asteroids surveyed, both losing money to work; the surveyor was stopped, so no mine ever."""
    from scripts.startup.phases import decide

    def ended(view: SiteView) -> bool:
        obs = observation("FPMMVSHHH", surveys=2, sites={"MINE": view})
        return any(a.milestone == SURVEYS_DONE for a in decide(Phase.GATE, obs, progress(Phase.GATE), config()))

    assert not ended(SiteView([], [NEAR], [NEAR])) and ended(MINE)


def two_goods(mine: SiteView, *sites):
    """The plan wants iron and quartz."""
    from scripts.startup.phases import mining
    obs, op = gas_only(*sites, sites={"MINE": mine})
    mining.plan_inputs = lambda *_: ["QUARTZ_SAND", "IRON_ORE"]
    return obs, op


def test_goods_no_one_asteroid_yields_get_a_second_site(monkeypatch):
    from scripts.startup.api import RemoveMembers
    from scripts.startup.phases import mining
    monkeypatch.setattr(mining, "plan_inputs", mining.plan_inputs)
    quartz, iron = SiteChoice(NEAR, False, ("QUARTZ_SAND",)), SiteChoice("X1-TEST-ORE", False, ("IRON_ORE",))
    both = SiteView([quartz, iron], [NEAR], [NEAR])
    obs, op = two_goods(both)
    assert added(obs, op).command.ships == ["A-3"]  # half the miners; the rest wait for the second site
    done = dict(mode="MINE", surveyor="A-5", prefer_goods=["QUARTZ_SAND"], goods={"QUARTZ_SAND": "keep"})
    obs, op = two_goods(both, SiteSpec(waypoint=NEAR, extractors=["A-3"], **done))
    order = added(obs, op).command
    assert (order.role, order.site, order.ships) == ("extractor", "X1-TEST-ORE", ["A-4"])
    obs, op = two_goods(both, SiteSpec(waypoint=NEAR, extractors=["A-3", "A-4"], **done))
    moved = added(obs, op).command
    assert isinstance(moved, RemoveMembers) and moved.ships == ["A-4"]
    obs, op = two_goods(SiteView([quartz], [NEAR], [NEAR]),
                        SiteSpec(waypoint=NEAR, extractors=["A-3", "A-4"], **done))
    assert "no surveyed one yields IRON_ORE" in added(obs, op).text  # no miner free: wait for a survey
    obs, op = two_goods(SiteView([quartz], [NEAR], [NEAR]), SiteSpec(waypoint=NEAR, extractors=["A-3"], **done))
    order = added(obs, op).command
    assert (order.site, order.ships) == (NEAR, ["A-4"])  # a free miner does not idle meanwhile


def test_a_site_too_long_a_flight_away_is_not_used():
    from scripts.startup.sites import usable_choice
    far = SiteChoice("X1-TEST-FAR", False, ("IRON_ORE", "QUARTZ_SAND"))
    close = SiteChoice(NEAR, False, ("QUARTZ_SAND",))
    wanted = ("IRON_ORE", "QUARTZ_SAND")
    view = SiteView([far, close], crew=("A-3", "A-5"), far={far.waypoint: ("A-5",)})
    assert usable_choice(view, {}, wanted) == close
    assert usable_choice(view, {}, wanted, ["A-3"]) == far  # the ship too far from it would not work it
    assert usable_choice(SiteView([far], crew=("A-3",), far={far.waypoint: ("A-3",)}), {}) is None
