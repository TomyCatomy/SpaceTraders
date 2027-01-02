"""The startup's extraction phase on a pure Observation: named sites, refusals, and a mode with no reachable site."""
from datetime import timedelta

from support.startup import config
from support.startup_obs import NOW, observation, progress

from scripts.startup.crew import extraction_crew
from scripts.startup.phases import decide
from scripts.startup.progress import Decision, Phase
from scripts.startup.sites import SiteChoice, SiteView

CREW = "FPMMVSHHH"
NEAR, OTHER, FAR = "X1-TEST-NEAR", "X1-TEST-OTHER", "X1-TEST-FAR"
GAS = SiteView([SiteChoice("X1-TEST-GAS", False)], ["X1-TEST-GAS"], ["X1-TEST-GAS"])


def seen(mine: SiteView, **kwargs):
    return observation(CREW, **{"surveys": 1, **kwargs}, sites={"MINE": mine, "SIPHON": GAS})


def extracting(obs, run, cfg=None):
    """What the background work decides about the extraction itself."""
    return [a for a in decide(Phase.GATE, obs, run, cfg or config()) if a.key == "extraction"]


def waypoints_of(crew) -> list[tuple[str, bool]]:
    return [(s["waypoint"], s["drift"]) for s in crew.params["sites"]]


def test_the_crew_names_the_best_site_its_ships_reach_and_whether_it_needs_drift():
    mine = SiteView([SiteChoice(NEAR, False), SiteChoice(FAR, True)], [NEAR, FAR], [NEAR, FAR])
    assert waypoints_of(extraction_crew(seen(mine), config())) == [(NEAR, False), ("X1-TEST-GAS", False)]
    only_far = SiteView([SiteChoice(FAR, True)], [FAR], [FAR])
    assert waypoints_of(extraction_crew(seen(only_far), config())) == [(FAR, True), ("X1-TEST-GAS", False)]


def test_a_site_whose_starts_were_refused_twice_makes_way_for_the_next_best():
    mine = SiteView([SiteChoice(NEAR, False), SiteChoice(OTHER, False)], [NEAR, OTHER], [NEAR, OTHER])
    obs = seen(mine)
    assert waypoints_of(extraction_crew(obs, config(), refused={NEAR: 1}))[0] == (NEAR, False)
    assert waypoints_of(extraction_crew(obs, config(), refused={NEAR: 2}))[0] == (OTHER, False)
    assert [s["mode"] for s in extraction_crew(obs, config(), refused={NEAR: 2, OTHER: 2}).params["sites"]] == [
        "SIPHON"]


def test_a_refusal_naming_a_site_counts_against_that_site():
    cfg = config()
    run = progress(Phase.EXTRACTION, **{})
    run.extraction_sites = [NEAR, "X1-TEST-GAS"]
    run.decisions.append(Decision(at=NOW, phase=Phase.EXTRACTION, key="extraction", text="start", ok=False,
                                  error="X1-TEST-GAS has no market that buys what it yields"))
    run.attempts["extraction"] = NOW
    mine = SiteView([SiteChoice(NEAR, False)], [NEAR], [NEAR])
    extracting(seen(mine, now=NOW + timedelta(seconds=cfg.fetch_retry + 1)), run, cfg)
    assert run.refused_sites == {"X1-TEST-GAS": 1}


def test_a_refused_start_is_counted_when_it_is_tried_again_and_the_next_site_follows():
    cfg = config()
    mine = SiteView([SiteChoice(NEAR, False), SiteChoice(OTHER, False)], [NEAR, OTHER], [NEAR, OTHER])
    run = progress(Phase.EXTRACTION)
    obs = seen(mine, now=NOW)
    first = extracting(obs, run, cfg)[-1]
    assert first.command is not None and run.extraction_sites == [NEAR, "X1-TEST-GAS"]
    refusal = Decision(at=NOW, phase=Phase.EXTRACTION, key="extraction", text="start", ok=False, error="declined")
    run.decisions.append(refusal)
    run.attempts["extraction"] = NOW  # ... and it was refused
    later = seen(mine, now=NOW + timedelta(seconds=cfg.fetch_retry + 1))
    extracting(later, run, cfg)
    assert run.refused_sites[NEAR] == 1 and run.extraction_sites == [NEAR, "X1-TEST-GAS"]  # the same site once more
    run.attempts["extraction"] = later.now
    again = seen(mine, now=later.now + timedelta(seconds=cfg.fetch_retry + 1))
    action = extracting(again, run, cfg)[-1]
    assert run.refused_sites == {NEAR: 2} and run.extraction_sites == [OTHER, "X1-TEST-GAS"]
    assert OTHER in action.text


def test_no_reachable_site_at_all_is_waited_on_in_the_background_and_says_why():
    nothing = SiteView([], [], [FAR])
    obs = observation(CREW, surveys=0, sites={"MINE": nothing, "SIPHON": SiteView([], [], ["X1-TEST-GAS"])})
    run = progress(Phase.EXTRACTION)
    action = extracting(obs, run)[-1]
    assert action.waiting and f"no reachable mining site: {FAR} out of reach" in action.text
    assert "no reachable gas giant site" in action.text


def test_an_unsurveyed_mining_site_follows_later_and_never_holds_the_gas_giant_up():
    unsurveyed = SiteView([], [NEAR], [NEAR, FAR])
    action = extracting(seen(unsurveyed, surveys=0), progress(Phase.EXTRACTION))[-1]
    assert [s["mode"] for s in action.command.params["sites"]] == ["SIPHON"]


def test_the_site_yielding_the_plans_inputs_wins_and_its_surveyor_prefers_them():
    from models.systems.supply_chain import SupplyChain
    from scripts.startup.plan import wanted_goods
    from scripts.startup.plan.build import build_plan
    chain = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON", "QUARTZ_SAND"], "IRON": ["IRON_ORE"]})
    wanted = wanted_goods(build_plan(NOW, "G", {"FAB_MATS": 5}, chain, {}, {}), chain)
    assert wanted == ["QUARTZ_SAND", "IRON_ORE"]  # sand is mined; IRON is bought, so its ore is mined for its maker
    mine = SiteView([SiteChoice(NEAR, False, ("COPPER_ORE",)), SiteChoice(OTHER, False, ("QUARTZ_SAND", "ICE"))],
                    [NEAR, OTHER], [NEAR, OTHER])
    site = extraction_crew(seen(mine), config(), inputs=wanted).params["sites"][0]
    assert (site["waypoint"], site["prefer_goods"]) == (OTHER, ["QUARTZ_SAND"])
    plain = extraction_crew(seen(mine), config()).params["sites"][0]  # no plan: the best ranked site, no preference
    assert plain["waypoint"] == NEAR and "prefer_goods" not in plain


def test_a_command_that_went_through_counts_nothing_against_its_site():
    """Seen live: each member that joined the mining site counted as a refusal of it, after an old failure."""
    obs, run = seen(SiteView([SiteChoice(NEAR, False)], [NEAR], [NEAR])), progress(Phase.GATE)
    failed = Decision(at=NOW, phase=Phase.GATE, key="extraction", text="start", ok=False, error="busy")
    run.decisions += [failed, failed.model_copy(update={"ok": True, "error": None})]
    run.extraction_sites = [NEAR]
    run.attempts["extraction"] = NOW - timedelta(seconds=120)
    extracting(obs, run)
    assert run.refused_sites == {}
