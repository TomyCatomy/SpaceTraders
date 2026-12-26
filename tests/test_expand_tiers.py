"""The expand script's refresh tiers: pair values, classes, hysteresis, settings and the patch HQ
takes."""
import json
from datetime import UTC, datetime

import pytest
from support.explore import A, H, world
from support.hq import running_hq

from actors.explore import ExploreState
from scripts.common.haul import HaulConfig
from scripts.common.haul.impact import Impact
from scripts.common.haul.model import Quote
from scripts.common.haul.universe import Universe
from scripts.expand import ExpandConfig
from scripts.expand.tier_settings import NEVER, Settings, TierSettings
from scripts.expand.tiers import Hold, Targets, intra_markets, pair_values, targets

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


def test_the_settings_file_is_read_again_and_a_bad_one_keeps_the_last(tmp_path):
    path = tmp_path / "tiers.json"
    settings = Settings({"slow_age": 10_000}, path)
    assert settings.read().slow_age == 10_000
    path.write_text(json.dumps({"enabled": False, "fast_age": 100}))
    assert settings.read().enabled is False and settings.read().fast_age == 100
    for bad in ("{", json.dumps({"nope": 1}), json.dumps({"fast_age": 99_999}), json.dumps({"enabled": 1})):
        path.write_text(bad)
        assert settings.read().fast_age == 100
    path.write_text(json.dumps({"pause_claims": False, "claim_spare": 2}))
    settings.read()
    assert settings.claims == {"pause_claims": False, "claim_spare": 2} and settings.current.fast_age == 3000
    path.write_text(json.dumps({"claim_spare": True}))
    settings.read()
    assert settings.claims["claim_spare"] == 2
    path.unlink()
    assert settings.read().enabled and not settings.claims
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
