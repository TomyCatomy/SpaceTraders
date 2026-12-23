"""How many probes the startup script keeps: scouts follow the system's market tour, one parked per yard, top-ups."""
from support.startup import A1, Y1, Y2, config
from support.startup_obs import observation as unscouted
from support.startup_obs import parked, progress, scouted

from models.systems.waypoint import Waypoint, WaypointTrait
from scripts.startup.api import StartActor
from scripts.startup.buying import park_yards, probes_base, probes_wanted
from scripts.startup.phases import decide
from scripts.startup.phases.topup import topup
from scripts.startup.progress import Phase
from scripts.startup.scouting import scouting_note


def observation(*args, **kwargs):
    return scouted(unscouted(*args, **kwargs), config())


def _trait(symbol: str) -> WaypointTrait:
    return WaypointTrait(symbol=symbol, name=symbol, description=symbol)


def system(markets: int, spacing: int = 60, yards: tuple[str, ...] = (Y1, Y2)) -> list[Waypoint]:
    """`markets` marketplaces on a line `spacing` apart (the yards are two of the first), plus the home planet."""
    out = [Waypoint(symbol=A1, type="PLANET", x=0, y=0, traits=[])]
    for n in range(markets):
        symbol = yards[n] if n < len(yards) else f"X1-TEST-M{n}"
        traits = [_trait("MARKETPLACE")] + ([_trait("SHIPYARD")] if symbol in yards else [])
        out.append(Waypoint(symbol=symbol, type="PLANET", x=10 + n * spacing, y=(n % 3) * spacing, traits=traits))
    return out


def test_scouts_follow_the_tour_more_markets_need_more_probes():
    cfg = config(scout_probes=1)
    counts = [probes_wanted(scouted(observation(waypoints=system(n)), cfg), cfg) - len(park_yards(observation(), cfg))
              for n in (2, 8, 16, 30)]
    assert counts == sorted(counts) and counts[0] == 1 and counts[-1] > counts[1] > 1
    obs = scouted(observation(waypoints=system(30)), cfg)
    count, longest = obs.scouting.probes, obs.scouting.rotation_seconds
    assert longest <= cfg.scout_refresh
    fewer = scouted(observation(waypoints=system(30)), config(scout_probes=1, scout_probes_max=count - 1))
    assert fewer.scouting.rotation_seconds > longest
    assert f"30 markets: {count} scouting probes" in scouting_note(obs, cfg)


def test_a_shorter_refresh_needs_more_probes_and_the_maximum_caps_them():
    obs = observation(waypoints=system(30))
    slow, fast = config(scout_refresh=7200.0), config(scout_refresh=600.0)

    def wanted(cfg) -> int:
        return probes_wanted(scouted(obs, cfg), cfg)

    assert wanted(slow) < wanted(config()) < wanted(fast)
    capped = config(scout_refresh=60.0, scout_probes_max=3)
    assert wanted(capped) == len(park_yards(obs, capped)) + 3
    assert "capped" in scouting_note(obs, capped)


def test_one_parked_probe_per_yard_we_buy_from_up_to_the_maximum():
    obs = observation()
    assert park_yards(obs, config()) == [Y1, Y2]
    assert len(park_yards(obs, config(parked_probes_max=1))) == 1


def test_probes_phase_buys_the_base_first_then_one_at_a_time_while_credits_allow():
    cfg, obs = config(), observation("FP", waypoints=system(30))
    assert probes_base(obs, cfg) == 3 < probes_wanted(obs, cfg)
    first = decide(Phase.PROBES, obs, progress(Phase.PROBES), cfg)[-1]
    assert first.waiting and "no probe parked" in first.text
    ready = observation("FPPP", waypoints=system(30), running=parked(("A-2", Y1)), credits=200_000)
    more = decide(Phase.PROBES, ready, progress(Phase.PROBES), cfg)[-1]
    assert isinstance(more.command, StartActor) and more.command.state["order"] == {"SHIP_PROBE": 4}
    poor = observation("FPPP", waypoints=system(30), running=parked(("A-2", Y1)), credits=10_000)
    advance = decide(Phase.PROBES, poor, progress(Phase.PROBES), cfg)[-1]
    assert advance.advance is Phase.PLAN and "as credits allow" in advance.text


def _buys(actions):
    return [a for a in actions if isinstance(a.command, StartActor) and "SHIP_PROBE" in str(a.command.state)]


def test_a_run_past_probes_tops_up_the_missing_probes_as_credits_cover_them():
    cfg = config(trade_ships=0)
    busy = dict(waypoints=system(30), running=parked(("A-2", Y1)))
    for phase in (Phase.EXTRACTION, Phase.GATE, Phase.EARN):
        actions = decide(phase, observation("FPP", credits=300_000, gate_complete=phase is Phase.GATE, **busy),
                         progress(phase), cfg)
        buys = [a for a in actions if isinstance(a.command, StartActor) and "SHIP_PROBE" in str(a.command.state)]
        assert buys and "scouting probes" in buys[0].text and buys[0].command.state["order"] == {"SHIP_PROBE": 3}, phase
    fleet = decide(Phase.FLEET, observation("FPP", credits=300_000, **busy), progress(Phase.FLEET), cfg)
    assert not _buys(fleet)  # the fleet comes first
    gate = topup(observation("FPP", credits=10_000, **busy), progress(Phase.GATE), cfg, Phase.GATE)
    assert gate[-1].waiting and "credits 10000 < price" in gate[-1].text
    assert not _buys(decide(Phase.DONE, observation("FPP", credits=300_000, **busy), progress(Phase.DONE), cfg))
    enough = observation("F" + "P" * probes_wanted(observation(**busy), cfg), credits=300_000, **busy)
    assert not _buys(decide(Phase.GATE, enough, progress(Phase.GATE), cfg))
