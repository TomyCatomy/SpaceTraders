"""A probe is kept at every freighter seller: taken, else bought, one probe per yard, nothing asked twice."""
from datetime import timedelta

from support.growth import CFG, NOW, Hq, look, progress, ship

from scripts.common.api import RunningActor
from scripts.expand.growth import station_probes
from scripts.expand.hq import Member, Operation

YARDS = {"X1-A-Y": 4_000_000, "X1-H-Y": 4_100_000}
EXPLORE = Operation(id="EX", kind="explore", status="running", ships=[Member(ship="E", role="probe")])


def probe(name: str, system: str = "X1-H", **fields):
    return ship(name, cargo=0, system=system, role="SATELLITE", **fields)


def sellers(**fields) -> Hq:
    hq = Hq()
    hq.sellers = YARDS
    for name, value in fields.items():
        setattr(hq, name, value)
    return hq


def see(*ships, leased=(), at=NOW, running=()):
    found = look(*ships, leased=leased, at=at, running=running)
    found.running = EXPLORE
    return found


async def test_each_yard_takes_its_own_probe_and_the_explorers_is_taken_out_first():
    hq, state = sellers(), progress()
    ships = (probe("E", "X1-A"), probe("P"))
    actions = await station_probes(hq, see(*ships, leased=["E"]), state, CFG)
    assert [a.key for a in actions] == ["probe:take:X1-A-Y", "probe:send:X1-H-Y"]
    assert actions[0].command.ships == ["E"] and actions[1].command.ships == {"ship": ["P"]}
    assert actions[1].command.params == {"waypoint": "X1-H-Y", "stay": True, "unique": True}

    again = await station_probes(hq, see(*ships, leased=["E", "P"]), state, CFG)
    assert [a.command for a in again] == [None, None]

    freed = see(probe("E", "X1-A"), probe("P"), leased=["P"])
    freed.running = EXPLORE.model_copy(update={"ships": []})
    sent = [a for a in await station_probes(hq, freed, state, CFG) if a.command]
    assert [a.key for a in sent] == ["probe:send:X1-A-Y"] and sent[0].command.ships == {"ship": ["E"]}


async def test_a_yard_in_another_system_is_reached_by_a_trip_that_ends_in_the_stay():
    hq = sellers(sellers={"X1-A-Y": 1})
    [send] = await station_probes(hq, see(probe("P")), progress(), CFG)
    assert send.command.params["jump"] and send.command.params["then"]["params"]["stay"]


async def test_with_no_probe_to_be_had_one_is_bought_once():
    hq, state = sellers(), progress()
    [order] = await station_probes(hq, see(), state, CFG)
    assert order.command.ship_type == "SHIP_PROBE" and order.command.deliver_to == "X1-A-Y"
    assert order.command.then[0]["params"]["stay"]
    waiting = await station_probes(hq, see(at=NOW + timedelta(minutes=1), running=["buy_ships"]), state, CFG)
    assert [a.command for a in waiting] == [None]


async def test_a_probe_staying_on_its_way_or_being_bought_covers_its_yard():
    stay = RunningActor(kind="stay", actor_id="1", ship="P", at="X1-A-Y")
    going = RunningActor(kind="station", actor_id="2", ship="Q", then={
        "job": "station", "params": {"waypoint": "X1-H-Y", "stay": True}})
    hq = sellers(rules=[{"id": "expand-yard-X1-A-Y", "do": {"start": {"kind": "station", "params": {}}}}])
    hq.observation = _observation(hq, [stay, going])
    actions = await station_probes(hq, see(probe("P"), probe("Q"), probe("R")), progress(), CFG)
    assert [a.key for a in actions] == ["rule:expand-yard-X1-A-Y"]


def _observation(hq: Hq, actors: list):
    plain = hq.observation

    async def read():
        view = await plain()
        view.actors = actors
        return view
    return read
