"""Price history: every priced market read kept, one point per good; the HQ view."""
from support.cache import HOUR, T0, market, new_cache, store_market
from support.hq import running_hq


def test_every_priced_read_adds_points_and_replays_do_not():
    cache = new_cache()
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], imports=["FOOD"], prices={"IRON": (10, 8),
                                                                                      "FOOD": (30, 25)}), T0)
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], imports=["FOOD"]), T0 + HOUR)  # price-less: no point
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], prices={"IRON": (12, 9)}), T0 + 2 * HOUR)
    store_market(cache, market("X1-TEST-A1", exports=["IRON"], prices={"IRON": (12, 9)}), T0 + 2 * HOUR)  # replay
    iron = cache.reader.price_history("X1-TEST-A1", "IRON")
    assert [(p.at, p.purchase_price, p.sell_price) for p in iron] == [(T0, 10, 8), (T0 + 2 * HOUR, 12, 9)]
    assert [p.good for p in cache.reader.price_history(since=T0 + HOUR)] == ["IRON"]
    assert len(cache.reader.price_history(system="X1-TEST")) == 3
    assert cache.reader.price_history(system="X1-OTHER") == []
    assert [p.at for p in cache.reader.price_history(good="IRON", limit=1)] == [T0 + 2 * HOUR]  # the newest


async def test_hq_lists_the_history():
    async with running_hq() as hq:
        now = hq.server.clock.now()
        store_market(hq.cache, market("X1-TEST-A1", exports=["IRON"], prices={"IRON": (10, 8)}), now - 3 * HOUR)
        store_market(hq.cache, market("X1-TEST-A1", exports=["IRON"], prices={"IRON": (11, 9)}), now)
        body = (await hq.http.get("/price-history", params={"market": "X1-TEST-A1", "good": "IRON"})).json()
        assert [p["purchase_price"] for p in body] == [10, 11]
        recent = (await hq.http.get("/price-history", params={"hours": 1})).json()
        assert [p["purchase_price"] for p in recent] == [11]
