"""Surveys in the model, client, fake server and cache."""
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from support.survey import A1, AST, COOLDOWN, SURVEYOR, world

from client.errors import PERMANENT_ERROR_CODES, SURVEY_UNUSABLE_CODES, error_code
from harness.crash import make_api
from models.fleet.survey import CreateSurveyResponse, Survey
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

SURVEY_JSON = {
    "signature": "X1-DG43-B7-5A0C9F", "symbol": "X1-DG43-B7", "size": "MODERATE",
    "deposits": [{"symbol": "IRON_ORE"}, {"symbol": "IRON_ORE"}, {"symbol": "COPPER_ORE"}, {"symbol": "ICE_WATER"}],
    "expiration": "2026-12-07T10:33:07.123Z",
}


def survey_json(signature: str, waypoint: str, deposits: list[str], size: str, expiration: datetime) -> dict:
    return {"signature": signature, "symbol": waypoint, "deposits": [{"symbol": d} for d in deposits], "size": size,
            "expiration": expiration.isoformat(timespec="milliseconds").replace("+00:00", "Z")}


def test_survey_model_keeps_the_raw_object_for_extraction():
    response = CreateSurveyResponse.model_validate({
        "cooldown": {"shipSymbol": "S", "totalSeconds": 70, "remainingSeconds": 69,
                     "expiration": "2026-12-07T09:34:17.000Z"},
        "surveys": [{**SURVEY_JSON, "futureField": 1}]})
    survey = response.surveys[0]
    assert survey.expiration == datetime(2026, 12, 7, 10, 33, 7, 123000, tzinfo=UTC)
    assert survey.goods() == ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "ICE_WATER"] and survey.share("IRON_ORE") == 0.5
    assert survey.to_api() == {**SURVEY_JSON, "futureField": 1}  # verbatim: timestamp text and unknown fields
    assert Survey.model_validate_json(survey.model_copy(deep=True).model_dump_json()).signature == survey.signature
    assert response.cooldown.remainingSeconds == 69


def test_survey_error_codes():
    assert SURVEY_UNUSABLE_CODES == {4220, 4221, 4224}
    assert 4222 in PERMANENT_ERROR_CODES and 4240 in PERMANENT_ERROR_CODES  # not surveyable / no surveyor
    assert 4000 not in PERMANENT_ERROR_CODES  # cooldown: wait and retry


async def test_client_creates_surveys_and_reads_the_cooldown():
    server = world(status="IN_ORBIT")
    server.ships["SHIP-1"].location = AST
    client = make_api(server.transport())
    assert await client.fleet.get_cooldown("SHIP-1") is None  # 204
    result = await client.fleet.create_survey("SHIP-1")
    assert len(result.surveys) == 1 and result.surveys[0].symbol == AST
    assert result.surveys[0].to_api() == server.surveys[result.surveys[0].signature]
    assert result.cooldown.expiration == server.clock.now() + COOLDOWN
    cooldown = await client.fleet.get_cooldown("SHIP-1")
    assert cooldown.remainingSeconds == 70 and cooldown.expiration == result.cooldown.expiration
    with pytest.raises(httpx.HTTPStatusError) as raised:
        await client.fleet.create_survey("SHIP-1")
    assert raised.value.response.status_code == 409 and error_code(raised.value) == 4000
    ship = await client.fleet.get_ship("SHIP-1")
    assert ship.cooldown.remainingSeconds == 70 and [m.symbol for m in ship.mounts] == SURVEYOR
    server.clock.advance(70)
    assert await client.fleet.get_cooldown("SHIP-1") is None


async def test_fake_server_survey_preconditions():
    server = world(mounts=[])
    server.add_ship("S2", AST, status="DOCKED", mounts=["MOUNT_SURVEYOR_II"])
    server.add_ship("S3", A1, status="IN_ORBIT", mounts=SURVEYOR)
    client = make_api(server.transport())
    for ship, code in [("SHIP-1", 4240), ("S2", 4223), ("S3", 4222)]:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            await client.fleet.create_survey(ship)
        assert error_code(raised.value) == code
    await client.fleet.orbit("S2")
    assert len((await client.fleet.create_survey("S2")).surveys) == 2  # strength 2


T0 = datetime(2026, 1, 1, tzinfo=UTC)


HOUR = timedelta(hours=1)


def seeded_cache() -> SqlFetchCache:
    cache = SqlFetchCache(StateStore.in_memory().engine)
    surveys = [
        survey_json("A-1", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "SMALL", T0 + HOUR),
        survey_json("A-2", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "LARGE", T0 + HOUR),
        survey_json("A-3", "X1-AB-A", ["IRON_ORE", "COPPER_ORE", "COPPER_ORE"], "LARGE", T0 + 2 * HOUR),
        survey_json("A-OLD", "X1-AB-A", ["IRON_ORE"], "LARGE", T0 - HOUR),  # expired
        survey_json("B-1", "X1-AB-B", ["IRON_ORE", "IRON_ORE", "IRON_ORE"], "SMALL", T0 + HOUR),
        survey_json("C-1", "X1-CD-C", ["IRON_ORE"], "LARGE", T0 + HOUR),  # another system
    ]
    cache.store_surveys([Survey.model_validate(s) for s in surveys], T0)
    return cache


def test_cache_stores_surveys_idempotently_and_losslessly():
    cache = seeded_cache()
    raw = survey_json("A-1", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "SMALL", T0 + HOUR)
    cache.store_surveys([Survey.model_validate(raw)], T0)  # again: same rows
    reader = cache.reader
    assert len(reader.surveys(valid_at=T0)) == 5
    view = reader.survey("A-1")
    assert view.survey.to_api() == raw and view.system == "X1-AB" and view.created_at == T0
    assert view.deposits == ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"] and view.share("IRON_ORE") == 0.5


def test_cache_survey_queries_ignore_expired_surveys_and_filter():
    reader = seeded_cache().reader
    assert [v.signature for v in reader.surveys(waypoint="X1-AB-A", valid_at=T0)] == ["A-3", "A-2", "A-1"]
    assert [v.signature for v in reader.surveys(system="X1-AB", good="QUARTZ_SAND", valid_at=T0)] == ["A-2", "A-1"]
    assert [v.signature for v in reader.surveys(waypoint="X1-AB-A", valid_at=T0 + HOUR)] == ["A-3"]
    assert reader.survey_count(waypoint="X1-AB-A", valid_at=T0) == 3
    assert reader.survey_count(system="X1-AB", goods=["QUARTZ_SAND", "COPPER_ORE"], valid_at=T0) == 3
    assert reader.survey_count(system="X1-AB", goods=["GOLD_ORE"], valid_at=T0) == 0


def test_best_survey_ranks_by_share_then_size_then_expiration():
    reader = seeded_cache().reader
    assert reader.best_survey("X1-AB-A", "IRON_ORE", T0).signature == "A-2"  # 1/2, LARGE beats SMALL
    assert reader.best_survey("X1-AB-A", "COPPER_ORE", T0).signature == "A-3"  # 2/3
    assert reader.best_survey("X1-AB-A", "IRON_ORE", T0 + HOUR).signature == "A-3"  # the others expired
    assert reader.best_survey("X1-AB-A", "GOLD_ORE", T0) is None


def test_waypoint_yield_aggregates_per_waypoint():
    reader = seeded_cache().reader
    yields = reader.waypoint_yield("X1-AB", "IRON_ORE", T0)
    assert [(y.waypoint, y.surveys, y.deposits, y.best_signature) for y in yields] == [
        ("X1-AB-A", 3, 5, "A-2"), ("X1-AB-B", 1, 3, "B-1")]
    a, b = yields
    assert a.score == pytest.approx(0.5 * 1 + 0.5 * 3 + 1 / 3 * 3) and b.score == 1.0 and b.best_share == 1.0
    assert reader.waypoint_yield("X1-AB", "QUARTZ_SAND", T0)[0].waypoint == "X1-AB-A"
    assert reader.waypoint_yield("X1-AB", "GOLD_ORE", T0) == []


def test_drop_and_prune_surveys():
    cache = seeded_cache()
    assert cache.drop_survey("A-2") is True and cache.drop_survey("A-2") is False
    assert cache.reader.best_survey("X1-AB-A", "IRON_ORE", T0).signature == "A-1"
    assert cache.prune_surveys(T0) == 1  # A-OLD
    assert cache.reader.survey("A-OLD") is None and cache.reader.survey("A-1") is not None
    assert cache.prune_surveys(T0 + 2 * HOUR) == 4  # everything left
    assert cache.reader.waypoint_yield("X1-AB", "IRON_ORE", T0) == []
