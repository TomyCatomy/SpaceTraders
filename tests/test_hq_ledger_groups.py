"""HQ /ledger?group=...: credits summed per key combination, in SQL; the plain /ledger stays as it was."""
from datetime import UTC, datetime, timedelta

from support.hq import running_hq

from runtime.cache.ledger_groups import hour_bucket

T0 = datetime(2026, 1, 1, 10, 15, tzinfo=UTC)
ROWS = [  # key, minutes after T0, actor_kind, actor_id, kind, ship, good, units, amount
    ("a", 0, "trade", "t1", "PURCHASE", "S1", "IRON", 10, -400),
    ("b", 10, "trade", "t1", "SELL", "S1", "IRON", 10, 900),
    ("c", 50, "contract", "c1", "SELL", "S2", "COPPER", 5, 300),
    ("d", 70, "trade", "t2", "SELL", "S3", "IRON", 4, 200),
    ("e", 80, None, None, "SHIP_PURCHASE", None, "SHIP_PROBE", 1, -1000),
]


def _stamp(minutes: int) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


async def seeded(hq) -> None:
    hq.cache.note_ledger([{"key": k, "at": T0 + timedelta(minutes=m), "actor_kind": ak, "actor_id": ai, "kind": kind,
                           "ship": ship, "good": good, "units": units, "amount": amount, "waypoint": None}
                          for k, m, ak, ai, kind, ship, good, units, amount in ROWS], T0)


async def groups(hq, *group: str, **params):
    response = await hq.http.get("/ledger", params={"group": list(group), **params})
    assert response.status_code == 200, response.text
    return response.json()


def table(body) -> dict:
    return {tuple(r["keys"].values()): (r["count"], r["units"], r["income"], r["spending"], r["net"])
            for r in body["rows"]}


async def test_each_key_groups_and_totals():
    async with running_hq() as hq:
        await seeded(hq)
        body = await groups(hq, "actor_kind")
        assert table(body) == {("trade",): (3, 24, 1100, 400, 700), ("contract",): (1, 5, 300, 0, 300),
                               (None,): (1, 1, 0, 1000, -1000)}
        assert [r["net"] for r in body["rows"]] == [700, 300, -1000]  # highest net first
        assert body["total"] == {"keys": {}, "count": 5, "units": 30, "income": 1400, "spending": 1400, "net": 0,
                                 "first_at": _stamp(0), "last_at": _stamp(80)}
        trade = next(r for r in body["rows"] if r["keys"] == {"actor_kind": "trade"})
        assert (trade["first_at"], trade["last_at"]) == (_stamp(0), _stamp(70))
        assert table(await groups(hq, "kind"))[("SELL",)] == (3, 19, 1400, 0, 1400)
        assert table(await groups(hq, "good"))[("IRON",)] == (3, 24, 1100, 400, 700)
        assert table(await groups(hq, "ship"))[("S1",)] == (2, 20, 900, 400, 500)
        assert table(await groups(hq, "actor_id"))[("t1",)] == (2, 20, 900, 400, 500)


async def test_combinations_and_repeated_keys():
    async with running_hq() as hq:
        await seeded(hq)
        body = await groups(hq, "actor_kind", "kind")
        assert body["group"] == ["actor_kind", "kind"]
        assert table(body)[("trade", "SELL")] == (2, 14, 1100, 0, 1100)
        assert table(body)[("trade", "PURCHASE")] == (1, 10, 0, 400, -400)
        assert len(body["rows"]) == 4
        assert (await groups(hq, "kind", "kind"))["group"] == ["kind"]


async def test_since_until_and_hours_buckets():
    async with running_hq() as hq:
        await seeded(hq)
        since, until = (T0 + timedelta(minutes=10)).isoformat(), (T0 + timedelta(minutes=70)).isoformat()
        body = await groups(hq, "kind", since=since, until=until)  # until is exclusive
        assert table(body) == {("SELL",): (2, 15, 1200, 0, 1200)}
        assert body["total"]["count"] == 2
        hours = table(await groups(hq, "hour"))
        assert hours == {("2026-01-01T10:00:00Z",): (2, 20, 900, 400, 500),
                         ("2026-01-01T11:00:00Z",): (3, 10, 500, 1000, -500)}
        assert table(await groups(hq, "hour", "actor_kind"))[("2026-01-01T11:00:00Z", "trade")] == (
            1, 4, 200, 0, 200)


async def test_empty_window_and_bad_group():
    async with running_hq() as hq:
        await seeded(hq)
        body = await groups(hq, "kind", since=(T0 + timedelta(days=1)).isoformat())
        assert body["rows"] == [] and body["total"]["count"] == 0 and body["total"]["net"] == 0
        bad = await hq.http.get("/ledger", params={"group": ["kind", "colour"]})
        assert bad.status_code == 422


async def test_without_group_the_ledger_is_unchanged():
    async with running_hq() as hq:
        await seeded(hq)
        plain = (await hq.http.get("/ledger")).json()
        assert [e["at"][:16] for e in plain] == ["2026-01-01T11:35", "2026-01-01T11:25", "2026-01-01T11:05",
                                                  "2026-01-01T10:25", "2026-01-01T10:15"]
        assert set(plain[0]) == {"at", "kind", "amount", "ship", "good", "units", "waypoint", "actor_id", "actor_kind",
                              "operation_id"}
        assert len((await hq.http.get("/ledger", params={"limit": 2})).json()) == 2


def test_hour_bucket_is_pure():
    assert hour_bucket(T0) == "2026-01-01T10:00:00Z"
    assert hour_bucket("2026-01-01 23:59:59") == "2026-01-01T23:00:00Z"


async def test_a_filtered_grouping_is_summed_in_sql_not_from_the_rows(monkeypatch):
    def no_rows(*_args, **_kwargs):
        raise AssertionError("the filtered groups must not read the ledger rows")

    async with running_hq() as hq:
        await seeded(hq)
        monkeypatch.setattr("hq.ledger_query.entries", no_rows)
        body = await groups(hq, "kind", "hour", ship="S1", good="IRON")
        assert table(body) == {("PURCHASE", hour_bucket(T0)): (1, 10, 0, 400, -400),
                               ("SELL", hour_bucket(T0)): (1, 10, 900, 0, 900)}
        assert body["total"]["net"] == 500
        assert table(await groups(hq, "ship", kind="SELL", since=(T0 + timedelta(minutes=45)).isoformat())) == {
            ("S2",): (1, 5, 300, 0, 300), ("S3",): (1, 4, 200, 0, 200)}
