"""The startup controller's decisions, as pure functions of an Observation: where probes park, when ships are bought,
the policy of each phase, the extraction crew, the gate and the end."""
from datetime import timedelta

from support.startup import A1, GATE, Y1, Y2, config

from actors.buy_ships import BuyShipsState
from actors.jobs import ShipInfo
from actors.stay import StayState
from models.systems.waypoint import Waypoint
from runtime.clock import FakeClock
from runtime.control import AssignJob, StartActor, StartPool
from scripts.startup.buying import park_yards, probes_wanted, purchase
from scripts.startup.crew import extraction_crew
from scripts.startup.observe import Observation
from scripts.startup.phases import decide
from scripts.startup.policy import EXTRACTION_STARTED, desired_policy
from scripts.startup.progress import Phase, Progress

NOW = FakeClock().now()
Y3 = "X1-TEST-Y3"
DRONE = dict(frame="FRAME_DRONE", fuel_capacity=80, cargo_capacity=15)
KINDS = {"F": dict(role="COMMAND", frame="FRAME_FRIGATE", fuel_capacity=400, cargo_capacity=40),
         "P": dict(role="SATELLITE", frame="FRAME_PROBE"),
         "M": dict(role="EXCAVATOR", mounts=["MOUNT_MINING_LASER_I"], **DRONE),
         "S": dict(role="EXCAVATOR", mounts=["MOUNT_GAS_SIPHON_I"], **DRONE),
         "V": dict(role="SURVEYOR", frame="FRAME_DRONE", mounts=["MOUNT_SURVEYOR_I"], fuel_capacity=80),
         "H": dict(role="TRANSPORT", frame="FRAME_SHUTTLE", fuel_capacity=400, cargo_capacity=40)}


def ships(spec: str) -> dict[str, ShipInfo]:
    """One ship per letter (F frigate, P probe, M miner, S siphon, V surveyor, H hauler), named A-1, A-2, ..."""
    return {f"A-{n}": ShipInfo(symbol=f"A-{n}", system="X1-TEST", waypoint=A1, nav_status="DOCKED", **KINDS[c])
            for n, c in enumerate(spec, start=1)}


def observation(spec: str = "FP", credits: int = 200_000, **kwargs) -> Observation:
    waypoints = [Waypoint(symbol=s, type=t, x=x, y=y, traits=[]) for s, t, x, y in
                 [(A1, "PLANET", 0, 0), (Y1, "PLANET", 10, 0), (Y2, "PLANET", 0, 10), (Y3, "PLANET", 50, 50),
                  ("X1-TEST-GAS", "GAS_GIANT", 20, 10), (GATE, "JUMP_GATE", 20, 20)]]
    yards = {Y2: ["SHIP_MINING_DRONE", "SHIP_SURVEYOR", "SHIP_SIPHON_DRONE"], Y1: ["SHIP_PROBE", "SHIP_LIGHT_SHUTTLE"],
             Y3: ["SHIP_EXPLORER"]}
    defaults = dict(now=NOW, credits=credits, system="X1-TEST", hq=A1, waypoints=waypoints, yards=yards,
                    ships=ships(spec), gate=GATE, gate_complete=False)
    return Observation(**{**defaults, **kwargs})


def progress(phase: Phase = Phase.BOOT, **milestones) -> Progress:
    return Progress(agent="A", target_credits=300_000, phase=phase, milestones={phase: NOW, **milestones})


def parked(*pairs: tuple[str, str]) -> list[StayState]:
    return [StayState(ship=ship, at=yard, since=NOW) for ship, yard in pairs]


def test_probes_park_first_where_probes_are_sold_then_where_more_of_what_we_buy_is_sold():
    obs = observation()
    assert park_yards(obs, config()) == [Y1, Y2]  # Y3 sells nothing we buy
    assert park_yards(obs, config(parked_probes_max=1)) == [Y1]
    assert probes_wanted(obs, config(scout_probes=2)) == 4


def test_a_purchase_waits_for_a_parked_probe_the_credits_the_running_order_and_the_retry_pace():
    cfg, first = config(), progress(Phase.PROBES)
    assert "no probe parked" in purchase(observation(), first, cfg, "SHIP_PROBE", 3).text
    ready = observation(running=parked(("A-2", Y1)))
    assert "reserve" in purchase(observation(credits=110_000, running=ready.running), first, cfg, "SHIP_PROBE",
                                 3).text
    busy = observation(running=ready.running + [BuyShipsState(order={"SHIP_PROBE": 3})])
    assert purchase(busy, first, cfg, "SHIP_PROBE", 3).waiting
    action = purchase(ready, first, cfg, "SHIP_PROBE", 3)
    assert isinstance(action.command, StartActor)
    order = BuyShipsState.model_validate(action.command.state)
    assert (order.order, order.fleet_target, order.shipyard, order.credit_reserve) == ({"SHIP_PROBE": 3}, True, Y1,
                                                                                       100_000)
    first.attempts[action.key] = NOW - timedelta(seconds=10)
    assert purchase(ready, first, cfg, "SHIP_PROBE", 3).waiting


def test_the_policy_of_each_phase():
    cfg = config()
    jobs = lambda phase, obs, p=None: [r.job for r in desired_policy(phase, obs, p or progress(phase), cfg).rules]  # noqa: E731
    assert jobs(Phase.BOOT, observation()) == ["contract"]
    assert jobs(Phase.PROBES, observation()) == ["contract", "stay", "stay", "scout"]
    assert jobs(Phase.FLEET, observation("FPV", surveys=5))[-1] == "survey_sites"
    assert jobs(Phase.EXTRACTION, observation("FPV", surveys=5))[-1] == "scout"  # enough surveys: none more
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
    assert isinstance(action.command, AssignJob) and action.milestone == EXTRACTION_STARTED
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
    pool = next(a.command for a in actions if isinstance(a.command, StartPool))
    assert pool.ships == ["A-3", "A-4"] and pool.template["kind"] == "trade" and pool.template["rounds"] is None
    quiet = decide(Phase.EARN, observation("FPHH"), progress(Phase.EARN), config(earn_trade=False))
    assert not [a for a in quiet if isinstance(a.command, StartPool)]
