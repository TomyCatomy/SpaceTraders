"""The expand script's refresh tiers and claim rule: pair values, classes, hysteresis, settings and the patch HQ
takes."""
import json
from datetime import UTC, datetime

import pytest
from support.explore import A, H, world
from support.hq import running_hq

from actors.explore import ExploreState
from scripts.common.api import ShipInfo
from scripts.common.haul import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote
from scripts.common.haul.universe import Universe
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.decide import decide
from scripts.expand.hq import ExploreView, Operation, SystemView
from scripts.expand.look import Look
from scripts.expand.progress import Found, SystemMarket
from scripts.expand.tier_settings import NEVER, Settings, TierSettings
from scripts.expand.tiers import Hold, Targets, harvest, intra_markets, pair_values, targets

NOW = datetime(2026, 12, 26, tzinfo=UTC)
CFG = TierSettings()


def quote(market: str, good: str, listing: str, price: int, volume: int = 100) -> Quote:
    return Quote(market, good, listing, price, price, volume, NOW.timestamp())


def universe() -> Universe:
    """X1-A sells IRON at 100; X1-B (one jump) buys it at 800, and has an intra pair of COPPER (100 apart)."""
    u = Universe()
    u.set_gate("X1-A", "X1-A-G", {"X1-B": ("X1-B-G", 0)})
    u.set_gate("X1-B", "X1-B-G", {"X1-A": ("X1-A-G", 0)})
    u.set_market("X1-A-M", [quote("X1-A-M", "IRON", "EXPORT", 100)])
    u.set_market("X1-B-M", [quote("X1-B-M", "IRON", "IMPORT", 800), quote("X1-B-M", "COPPER", "EXPORT", 100)])
    u.set_market("X1-B-N", [quote("X1-B-N", "COPPER", "IMPORT", 200)])
    u.set_market("X1-C-M", [quote("X1-C-M", "IRON", "IMPORT", 900)])  # no gate leads there
    return u


def test_a_pair_is_worth_the_hold_it_fills_less_the_jumps_and_only_within_reach():
    values = pair_values(universe(), Impact(HaulConfig()), 490, 60_000)
    assert values["X1-A-M"] == values["X1-B-M"] > 150_000 and "X1-C-M" not in values
    assert 0 < values["X1-B-N"] < 60_000  # the pair inside X1-B


def test_a_market_is_a_shuttle_market_only_in_the_systems_asked():
    assert intra_markets(universe(), {"X1-B"}, 2000) == {"X1-B-M", "X1-B-N"}
    assert intra_markets(universe(), {"X1-A"}, 2000) == set()
    assert intra_markets(universe(), {"X1-B"}, 5000) == set()


@pytest.mark.parametrize("hours,expected", [
    (72, Targets(14400, {"rich": 3000, "used": 3000, "mid": 7200})),
    (2, Targets(NEVER, {"rich": 3000, "used": 3000})),
    (0.5, Targets(NEVER))])
def test_tiers_by_value_and_use_and_near_the_reset(hours, expected):
    values = {"rich": 200_000, "mid": 80_000, "poor": 1_000}
    assert targets(values, {"used"}, hours, CFG) == expected


def test_a_market_is_promoted_at_once_and_demoted_only_after_a_while():
    hold, slow = Hold(), Targets(14400, {})
    hold.apply(Targets(14400, {"m": 3000}), 0, CFG)
    assert hold.apply(slow, 100, CFG).ages == {"m": 3000}
    assert hold.apply(slow, 1200, CFG).ages == {}
    assert hold.apply(Targets(14400, {"m": 3000}), 1300, CFG).ages == {"m": 3000}
    assert hold.apply(Targets(NEVER), 1400, CFG) == Targets(NEVER)


def shuttle(name: str, system: str) -> ShipInfo:
    return ShipInfo(symbol=name, role="HAULER", frame="FRAME_LIGHT_FREIGHTER", system=system,
                    waypoint=f"{system}-M", nav_status="DOCKED")


def claim_case(systems: int, hours: float, shuttles: list[ShipInfo], sellers: set[str]):
    progress = ExpandProgress(agent="A")
    for i in range(systems):
        progress.systems[f"X1-{i}"] = Found(depth=1, read=True)
        progress.markets[f"X1-{i}"] = SystemMarket(quote=200_000 + i)
    return harvest(shuttles, sellers, Look(NOW, "X1-H", 0), progress, hours, CFG)


def test_claim_only_while_good_systems_do_not_cover_the_idle_shuttles_and_time_remains():
    idle = [shuttle("S1", "X1-H"), shuttle("S2", "X1-H")]
    assert claim_case(6, 72, idle, set()).open  # 6 good, 2 idle + 5
    found = claim_case(7, 72, idle, set())
    assert not found.open and found.backlog[:2] == ["X1-6", "X1-5"]  # best first
    assert not claim_case(5, 72, idle, {"S1", "S2"}).open  # nobody idle: 5 spare is enough
    assert not claim_case(0, 11, idle, set()).open  # too near the reset
    assert claim_case(8, 72, [shuttle(f"S{i}", "X1-0") for i in range(9)], set()).open
    assert claim_case(8, 72, idle, set()).backlog[-1] == "X1-0"
    assert "X1-0" not in claim_case(8, 72, [shuttle("S", "X1-0")], set()).backlog  # it has a ship


def running(limit: int, systems: int, progress: ExpandProgress) -> list:
    view = ExploreView(actor_id="e1", frontier=["X1-9"], probes=[], systems=[
        SystemView(system=f"X1-{n}", claimed_by="P", depth=n, reached=True) for n in range(systems)])
    op = Operation(id="e1", kind="explore", status="running", params={"max_systems": limit})
    look = Look(NOW, "X1-H", 100_000, gate="X1-H-G", gate_complete=True, running=op, operations=[op], view=view)
    return [a.command.params for a in decide(look, progress, ExpandConfig()) if a.key == "cap"]


def test_paused_claims_hold_the_limit_at_what_is_claimed_and_open_ones_lift_it():
    closed, open_ = ExpandProgress(agent="A", claims_open=False), ExpandProgress(agent="A")
    assert running(1_000_000, 3, closed)[0]["max_systems"] == 3
    assert not running(3, 3, closed) or "max_systems" not in running(3, 3, closed)[0]
    assert running(3, 3, open_)[0]["max_systems"] == 1_000_000


def test_the_settings_file_is_read_again_and_a_bad_one_keeps_the_last(tmp_path):
    path = tmp_path / "tiers.json"
    settings = Settings({"slow_age": 10_000}, path)
    assert settings.read().slow_age == 10_000
    path.write_text(json.dumps({"enabled": False, "fast_age": 100}))
    assert settings.read().enabled is False and settings.read().fast_age == 100
    for bad in ("{", json.dumps({"nope": 1}), json.dumps({"fast_age": 99_999}), json.dumps({"enabled": 1})):
        path.write_text(bad)
        assert settings.read().fast_age == 100
    path.unlink()
    assert settings.read().enabled
    assert ExpandConfig.from_dict({"tiers": {"slow_age": 9000}}).tiers == {"slow_age": 9000}
    with pytest.raises(ValueError):
        ExpandConfig.from_dict({"tiers": {"nope": 1}})


def test_an_explore_state_saved_without_tiers_has_none():
    old = ExploreState(probes=["P1"]).model_dump(mode="json")
    for name in ("market_ages", "market_age_default"):
        old.pop(name)
    assert ExploreState.model_validate(old).refresh_tiers() is None


async def test_hq_takes_the_tiers_live_and_keeps_the_map_out_of_the_record():
    async with running_hq(server=world({H: [A], A: [H]})) as hq:
        body = {"kind": "explore", "ships": {"probe": ["P1"]}}
        started = await hq.http.post("/operations", json=body)
        assert started.status_code == 201, started.text
        operation = started.json()["id"]
        params = {"market_ages": {"X1-A-M": 3000}, "market_age_default": 14400}
        response = await hq.http.patch(f"/operations/{operation}", json={"params": params})
        assert response.status_code == 200, response.text
        state = next(a for a in hq.dispatcher.actors() if a["kind"] == "explore")
        assert state["market_ages"] == params["market_ages"]
        found = (await hq.http.get(f"/operations/{operation}")).json()["params"]
        assert found["market_age_default"] == 14400 and "market_ages" not in found
        off = {"market_ages": {}, "market_age_default": 0}
        assert (await hq.http.patch(f"/operations/{operation}", json={"params": off})).status_code == 200
