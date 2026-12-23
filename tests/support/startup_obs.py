"""Shared helpers of the startup decision tests: a pure Observation and Progress, no server."""
from pydantic_core import to_jsonable_python

from actors.jobs import ShipInfo
from actors.multi_ship import MultiShipState
from actors.operations import actor_view
from actors.scout.plan import probes_for
from actors.stay import StayState
from actors.trade import TradeState
from models.systems.waypoint import Waypoint
from runtime.clock import FakeClock
from runtime.state import BaseState
from scripts.startup.api import RunningActor, ScoutPlan
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress
from support.startup import A1, GATE, Y1, Y2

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


def scouted(obs: Observation, cfg) -> Observation:
    """`obs` with the scout plan HQ would answer for its waypoints (`GET /systems/{s}/scout-plan`)."""
    coords = {w.symbol: (w.x, w.y) for w in sorted(obs.waypoints or [], key=lambda w: w.symbol)
              if any(t.symbol == "MARKETPLACE" for t in w.traits or [])}
    probes, longest = probes_for(coords, cfg.scout_refresh, cfg.scout_probes, cfg.scout_probes_max)
    obs.scouting = ScoutPlan(markets=len(coords), probes=probes, rotation_seconds=longest)
    return obs


def views(*states) -> list:
    """Actor states as the script sees them: through HQ's view and JSON. Anything else (a fake) is kept as is."""
    return [RunningActor.model_validate(to_jsonable_python(actor_view(s))) if isinstance(s, BaseState) else s
            for s in states]


def observation(spec: str = "FP", credits: int = 200_000, **kwargs) -> Observation:
    waypoints = [Waypoint(symbol=s, type=t, x=x, y=y, traits=[]) for s, t, x, y in
                 [(A1, "PLANET", 0, 0), (Y1, "PLANET", 10, 0), (Y2, "PLANET", 0, 10), (Y3, "PLANET", 50, 50),
                  ("X1-TEST-GAS", "GAS_GIANT", 20, 10), (GATE, "JUMP_GATE", 20, 20)]]
    yards = {Y2: ["SHIP_MINING_DRONE", "SHIP_SURVEYOR", "SHIP_SIPHON_DRONE"], Y1: ["SHIP_PROBE", "SHIP_LIGHT_SHUTTLE"],
             Y3: ["SHIP_EXPLORER"]}
    defaults = dict(now=NOW, credits=credits, system="X1-TEST", hq=A1, waypoints=waypoints, yards=yards,
                    ships=ships(spec), gate=GATE, gate_complete=False)
    kwargs["running"] = views(*kwargs.get("running", ()))
    return Observation(**{**defaults, **kwargs})


def progress(phase: Phase = Phase.BOOT, **milestones) -> Progress:
    return Progress(agent="A", target_credits=300_000, phase=phase, milestones={phase: NOW, **milestones})


def parked(*pairs: tuple[str, str]) -> list[StayState]:
    return [StayState(ship=ship, at=yard, since=NOW) for ship, yard in pairs]


def pool(*ships: str) -> MultiShipState:
    """A running trade pool of these ships."""
    return MultiShipState(template=TradeState(ship=ships[0], rounds=None), ships=list(ships))
