"""The startup controller's decisions, as pure functions of an Observation: where probes park, when ships are bought,
the policy of each phase, the extraction crew, the gate and the end."""
from datetime import timedelta

from support.startup import Y1, Y2, config
from support.startup_obs import NOW, observation, parked, progress

from actors.buy_ships import BuyShipsState
from runtime.control import StartActor, StartOperation
from scripts.startup.buying import park_yards, probes_base, probes_wanted, purchase
from scripts.startup.crew import extraction_crew
from scripts.startup.phases import decide
from scripts.startup.policy import EXTRACTION_STARTED, desired_policy
from scripts.startup.progress import Phase


def test_probes_park_first_where_probes_are_sold_then_where_more_of_what_we_buy_is_sold():
    obs = observation()
    assert park_yards(obs, config()) == [Y1, Y2]  # Y3 sells nothing we buy
    assert park_yards(obs, config(parked_probes_max=1)) == [Y1]
    assert probes_base(obs, config(scout_probes=2)) == 4 and probes_wanted(obs, config()) == 2  # no market known


def test_a_purchase_waits_for_a_parked_probe_the_credits_the_running_order_and_the_retry_pace():
    cfg, first = config(), progress(Phase.PROBES)
    assert "no probe parked" in purchase(observation(), first, cfg, "SHIP_PROBE", 3).text
    ready = observation(running=parked(("A-2", Y1)))
    assert "reserve" in purchase(observation(credits=50_000, running=ready.running), first, cfg, "SHIP_PROBE",
                                 3).text
    busy = observation(running=ready.running + [BuyShipsState(order={"SHIP_PROBE": 3})])
    assert purchase(busy, first, cfg, "SHIP_PROBE", 3).waiting
    action = purchase(ready, first, cfg, "SHIP_PROBE", 3)
    assert isinstance(action.command, StartActor)
    order = BuyShipsState.model_validate(action.command.state)
    assert (order.order, order.fleet_target, order.shipyard, order.credit_reserve) == ({"SHIP_PROBE": 3}, True, Y1,
                                                                                       40_000)
    first.attempts[action.key] = NOW - timedelta(seconds=10)
    assert purchase(ready, first, cfg, "SHIP_PROBE", 3).waiting


def test_the_policy_of_each_phase():
    cfg = config()
    jobs = lambda phase, obs, p=None: [r.job for r in desired_policy(phase, obs, p or progress(phase), cfg).rules]  # noqa: E731
    assert jobs(Phase.BOOT, observation()) == ["contract"]
    assert jobs(Phase.PROBES, observation()) == ["contract", "station", "station", "scout"]
    assert jobs(Phase.FLEET, observation("FPV", surveys=5))[-1] == "survey_sites"
    assert jobs(Phase.EXTRACTION, observation("FPV", surveys=5))[-1] == "survey_sites"  # milestones decide, not counts
    enough = progress(Phase.EXTRACTION, surveys_done=NOW)
    assert jobs(Phase.EXTRACTION, observation("FPV", surveys=0), enough)[-1] == "scout"  # enough surveys seen: none more
    started = progress(Phase.GATE, **{EXTRACTION_STARTED: NOW})
    assert jobs(Phase.GATE, observation("FPV"), started)[-1] == "scout"


def test_the_extraction_crew_mines_with_both_miners_and_siphons_at_the_gas_giant():
    crew = extraction_crew(observation("FPMMVSHHH"), config())
    mine, gas = crew.params["sites"]
    assert (mine["extractors"], mine["store"], mine["surveyor"], mine["mode"]) == (["A-3", "A-4"], "A-7", "A-5",
                                                                                  "MINE")
    assert (gas["extractors"], gas["store"], gas["mode"], gas["waypoint"]) == (["A-6"], "A-8", "SIPHON", "auto")
    assert crew.params["transports"] == ["A-9"] and crew.first == "A-3"
    no_gas = observation("FPMMVSHHH", waypoints=[w for w in observation().waypoints if w.type != "GAS_GIANT"])
    assert [s["mode"] for s in extraction_crew(no_gas, config()).params["sites"]] == ["MINE"]
    assert extraction_crew(observation("FP"), config()) is None


def test_the_extraction_starts_once_surveys_are_cached_and_gives_up_after_its_wait():
    cfg, obs = config(), observation("FPMMVSHHH", surveys=0)
    assert decide(Phase.EXTRACTION, obs, progress(Phase.EXTRACTION), cfg)[-1].waiting
    action = decide(Phase.EXTRACTION, observation("FPMMVSHHH", surveys=2), progress(Phase.EXTRACTION), cfg)[-1]
    start = action.command
    assert isinstance(start, StartOperation) and start.kind == "extraction" and action.milestone == EXTRACTION_STARTED
    assert start.labels == ["startup", "startup:EXTRACTION"] and start.params["sites"][0]["waypoint"] == "auto"
    assert {r: [(e.ship, e.site, e.mode) if not isinstance(e, str) else e for e in es]
            for r, es in start.ships.items()} == {
        "extractor": [("A-3", "auto", "MINE"), ("A-4", "auto", "MINE"), ("A-6", "auto", "SIPHON")],
        "store": [("A-7", "auto", "MINE"), ("A-8", "auto", "SIPHON")], "surveyor": [("A-5", "auto", "MINE")],
        "transport": ["A-9"]}
    late = progress(Phase.EXTRACTION)
    late.milestones[Phase.EXTRACTION] = NOW - timedelta(seconds=cfg.extraction_wait + 1)
    assert decide(Phase.EXTRACTION, obs, late, cfg)[-1].advance is Phase.GATE


def test_the_gate_waits_for_its_buyers_and_credits_then_ends_when_complete():
    cfg = config(stores=0, transports=0, gate_buyers=2)
    assert "credits" in decide(Phase.GATE, observation("FPHH", credits=100_000), progress(Phase.GATE), cfg)[-1].text
    action = decide(Phase.GATE, observation("FPHH", credits=200_000), progress(Phase.GATE), cfg)[-1]
    assert action.command.state["kind"] == "build_gate" and action.command.state["buyers"] == ["A-3", "A-4"]
    done = decide(Phase.GATE, observation("FPHH", gate_complete=True), progress(Phase.GATE), cfg)[-1]
    assert (done.advance, done.milestone) == (Phase.EARN, "gate_complete")


def test_the_run_ends_at_the_target():
    assert decide(Phase.EARN, observation(credits=299_999), progress(Phase.EARN), config())[-1].waiting
    assert decide(Phase.EARN, observation(credits=300_000), progress(Phase.EARN), config())[-1].advance is Phase.DONE


def test_without_surveys_the_mining_site_is_left_out_after_half_the_wait():
    cfg, half = config(), progress(Phase.EXTRACTION)
    half.milestones[Phase.EXTRACTION] = NOW - timedelta(seconds=cfg.extraction_wait / 2 + 1)
    action = decide(Phase.EXTRACTION, observation("FPMMVSHHH", surveys=0), half, cfg)[-1]
    assert [s["mode"] for s in action.command.params["sites"]] == ["SIPHON"] and "without the mining" in action.text


def test_after_the_gate_free_haulers_trade_in_a_pool_contracts_can_borrow_from():
    actions = decide(Phase.EARN, observation("FPHH", credits=200_000), progress(Phase.EARN), config())
    pool = next(a.command for a in actions if isinstance(a.command, StartOperation))
    assert pool.kind == "trade" and [e.ship for e in pool.ships["ship"]] == ["A-3", "A-4"]
    assert pool.params == {"credit_reserve": 40_000} and pool.labels == ["startup", "startup:EARN"]
    quiet = decide(Phase.EARN, observation("FPHH"), progress(Phase.EARN), config(earn_trade=False))
    assert not [a for a in quiet if isinstance(a.command, StartOperation)]
