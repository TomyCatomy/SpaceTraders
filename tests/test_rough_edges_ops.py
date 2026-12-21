"""Operation rough edges: refused unknown site fields, the site read-back, the actor-kind filter, the offset of a
cut list, buy orders in the operation view, and which markets sell a good."""
from support.buy_and_hand import dispatcher_state, until
from support.drone_world import DIGGER, drone_world
from support.extraction import A1, AST, seed, world
from support.hq import running_hq
from support.mcp import agent_for

from mcp_server.tools.markets import listed_as

CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


async def test_an_unknown_site_field_is_refused_by_name_and_a_known_one_is_read_back():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        site = {"waypoint": AST, "prefer_goods": ["IRON_ORE"], "keepp": ["X"]}
        refused = await hq.http.post("/operations", json={"kind": "extraction", "params": {"sites": [site]},
                                                          "ships": CREW})
        body = refused.json()
        assert refused.status_code == 422 and body["code"] == "bad_arguments" and "keepp" in body["error"]
        site.pop("keepp")
        started = await hq.http.post("/operations", json={"kind": "extraction", "params": {"sites": [site]},
                                                          "ships": CREW})
        assert started.status_code == 201, started.text
        [shown] = started.json()["params"]["sites"]
        assert shown["prefer_goods"] == ["IRON_ORE"] and shown["mode"] == "MINE" and shown["sale"] == "transport"


async def test_the_list_takes_an_actor_kind_and_a_cut_list_says_how_to_page():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        for ship, where in (("M1", A1), ("T1", AST)):
            body = {"kind": "station", "ships": {"ship": [ship]}, "params": {"waypoint": where, "stay": True}}
            started = await hq.http.post("/operations", json=body)
            assert started.status_code == 201, started.text
        assert len(await agent.call("operations", kind="station")) == 2
        assert len(await agent.call("operations", kind="stay")) == 2  # the actor kind
        both = await agent.call("operations", limit=1)
        assert len(both) == 2 and "+1 more" in both[1] and "offset=1" in both[1]
        [second] = await agent.call("operations", limit=1, offset=1)
        assert second["id"] != both[0]["id"]


async def test_the_operation_view_lists_its_orders_with_the_yard_and_the_price_paid():
    server = drone_world()
    async with running_hq(server) as hq:
        seed(hq.cache, server)
        buy = {"type": DIGGER, "count": 1, "site": AST, "mode": "MINE", "shipyard": A1}
        body = {"kind": "extraction", "params": {"sites": [{"waypoint": AST, "mode": "MINE"}]},
                "ships": {"extractor": [{"buy": dict(buy)}]}}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 201, response.text
        operation = response.json()["id"]
        assert [o["id"] for o in response.json()["orders"]] \
            == dispatcher_state(hq.dispatcher).operation_orders[operation]
        await until(lambda: not dispatcher_state(hq.dispatcher).handovers and not hq.dispatcher.orders())
        [order] = (await hq.http.get(f"/operations/{operation}")).json()["orders"]
        [ship] = order["bought"]
        assert ship["shipyard"] == A1 and ship["price"] > 0 and order["yards"] == {DIGGER: A1}


def test_a_market_that_exchanges_or_types_a_good_as_export_counts_as_selling_it():
    market = {"exports": [{"symbol": "A"}], "exchange": [{"symbol": "B"}], "imports": [{"symbol": "C"}],
              "tradeGoods": [{"symbol": "D", "type": "EXPORT"}, {"symbol": "E", "type": "IMPORT"}]}
    assert [listed_as(market, g, "export") for g in "ABCDE"] == ["exports", "exchange", None, "export", None]
    assert [listed_as(market, g, "import") for g in "ABCDE"] == [None, None, "imports", None, "import"]
