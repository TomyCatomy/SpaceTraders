"""HQ views for extraction: waypoints by type, surveys, site rankings, survey candidates, earnings per hour."""
from datetime import timedelta

from support.extraction import AST, FAR, GAS, SYSTEM, T0, seed, world
from support.hq import running_hq

from models.fleet.survey import Survey


def survey(signature: str, deposits: list[str]) -> Survey:
    return Survey.model_validate({"signature": signature, "symbol": AST, "deposits": [{"symbol": d} for d in deposits],
                                  "expiration": (T0 + timedelta(days=1)).isoformat(), "size": "LARGE"})


async def test_waypoints_surveys_and_site_rankings():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        gas = (await hq.http.get(f"/systems/{SYSTEM}/waypoints", params={"type": "GAS_GIANT"})).json()
        assert [w["symbol"] for w in gas] == [GAS]
        assert len((await hq.http.get(f"/systems/{SYSTEM}/waypoints")).json()) == 5
        assert (await hq.http.get(f"/systems/{SYSTEM}/survey-candidates")).json() == [AST]
        sites = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites")).json()
        assert [(s["waypoint"], s["value_per_unit"]) for s in sites] == [(AST, None), (FAR, None)]

        hq.cache.store_surveys([survey("S1", ["COPPER_ORE", "IRON_ORE"])], T0)
        listed = (await hq.http.get("/surveys", params={"waypoint": AST})).json()
        assert [(s["signature"], s["deposits"]) for s in listed] == [("S1", ["COPPER_ORE", "IRON_ORE"])]
        best = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params={"yield_units": 4})).json()[0]
        assert best["waypoint"] == AST and best["value_per_unit"] > 50 and best["surveys"] == 1
        siphon = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params={"mode": "siphon"})).json()
        assert [s["waypoint"] for s in siphon] == [GAS] and siphon[0]["value_per_unit"] > 0
        assert (await hq.http.get(f"/systems/{SYSTEM}/survey-candidates")).json() == []


async def test_earnings_per_hour_per_ship():
    async with running_hq(server=world()) as hq:
        now = hq.server.clock.now()
        entries = [("A", "T1", now - timedelta(hours=2), 1_000), ("B", "T1", now - timedelta(hours=1), 3_000),
                   ("C", "M1", now - timedelta(minutes=30), -500)]
        hq.cache.note_ledger([{"key": k, "at": at, "ship": ship, "actor_id": None, "actor_kind": None,
                               "kind": "SELL" if amount > 0 else "PURCHASE", "amount": amount, "waypoint": None,
                               "good": "IRON_ORE", "units": 1} for k, ship, at, amount in entries], now)
        rates = (await hq.http.get("/earnings/rates")).json()
        assert [(r["ship"], r["net"], r["net_per_hour"]) for r in rates] == [("T1", 4_000, 2_000.0),
                                                                              ("M1", -500, -1_000.0)]
        window = (await hq.http.get("/earnings/rates", params={"hours": 1.5})).json()
        assert [(r["ship"], r["net"], r["hours"]) for r in window] == [("T1", 3_000, 1.5), ("M1", -500, 1.5)]


async def test_expected_credits_per_hour_per_extractor():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        hq.cache.store_surveys([survey("S1", ["COPPER_ORE", "IRON_ORE", "ICE_WATER"])], T0)
        params = {"yield_units": 4, "cooldown": 60, "min_value_share": 0.6}
        [best, far] = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params=params)).json()
        assert best["waypoint"] == AST and far["credits_per_hour"] is None  # FAR: not surveyed
        copper = best["values"]["COPPER_ORE"]
        assert best["min_value"] == round(copper * 0.6, 2) and best["values"]["IRON_ORE"] < copper * 0.6
        assert best["kept_value_per_unit"] == round(copper / 3, 2)  # IRON_ORE and ICE_WATER jettisoned
        assert best["credits_per_hour"] == round(copper / 3 * 4 * 60, 1)
        default = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params={"extractor": "M1"})).json()[0]
        assert default["yield_units"] == 4 and default["cooldown_seconds"] == 70  # laser I strength 3 + 1
