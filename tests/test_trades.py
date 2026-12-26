"""The trade log: lots from the ledger, stages, totals over completed trades, the route and the tool."""
from datetime import timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from support.hq import running_hq
from support.mcp import agent_for
from support.trade import T0

from runtime.cache_tables import LedgerRow
from runtime.db import create_all, sqlite_engine
from runtime.trades import totals, trade_log


def row(at: int, kind: str, units: int, amount: int, *, ship="S-1", good="IRON", waypoint="X1-A-B1",
        source="trade", actor="multi_ship", operation="op", actor_id="op") -> dict:
    return {"key": f"{ship}:{kind}:{good}:{at}", "at": T0 + timedelta(seconds=at), "kind": kind, "amount": amount,
            "good": good, "units": units, "waypoint": waypoint, "ship": ship, "source": source,
            "actor_kind": actor, "actor_id": actor_id, "operation_id": operation}


def rows(*found: dict) -> list[LedgerRow]:
    return [LedgerRow(**r) for r in found]


def test_a_lot_is_bought_in_parts_and_sold_in_parts():
    log = trade_log(rows(row(1, "PURCHASE", 10, -100), row(2, "PURCHASE", 10, -120),
                         row(3, "PURCHASE", 3, -30, good="FUEL", source="navigate"),
                         row(4, "SELL", 15, 300, waypoint="X1-A-C1")), {}, [])
    (lot,) = log
    assert (lot.units, lot.units_sold, lot.buy_cost, lot.sale_revenue, lot.stage, lot.net) == (
        20, 15, 220, 300, "selling", None)
    assert lot.fuel_cost == 30 and totals(log).trades == 0  # not completed: not in the totals


def test_completed_totals_show_travel_apart():
    log = trade_log(rows(row(1, "PURCHASE", 10, -100), row(2, "JUMP", 1, -40, good="ANTIMATTER", source="jump"),
                         row(3, "SELL", 10, 250, waypoint="X1-C-C1"),
                         row(4, "PURCHASE", 5, -500, good="GOLD"), row(5, "SELL", 5, 400, good="GOLD")), {}, [])
    found = totals(log)
    assert [t.stage for t in log] == ["completed", "completed"] and [t.net for t in log] == [-100, 150]
    assert (found.trades, found.net, found.jump_cost, found.net_after_travel, found.winners, found.losers) == (
        2, 50, 40, 10, 1, 1)


def test_other_purchases_take_their_own_sales_and_are_not_trades():
    log = trade_log(rows(row(1, "PURCHASE", 10, -100), row(2, "PURCHASE", 10, -900, source="buy_good"),
                         row(3, "SELL", 10, 50, source="sell_cargo")), {}, [])
    (lot,) = log  # the sale went to the newer, non-trading lot
    assert (lot.units_sold, lot.stage) == (0, "carrying")


def test_rows_without_a_source_count_for_trade_pools_only():
    old = dict(source=None)
    log = trade_log(rows(row(1, "PURCHASE", 10, -100, **old),
                         row(2, "PURCHASE", 10, -100, ship="S-2", actor="contract_plan", **old),
                         row(3, "PURCHASE", 3, -30, good="FUEL", **old),
                         row(4, "PURCHASE", 40, -400, ship="S-3", good="FUEL", **old)), {}, [])
    assert sorted((t.ship, t.good) for t in log) == [("S-1", "IRON"), ("S-3", "FUEL")]


def test_goods_gone_from_the_hold_are_abandoned():
    bought = rows(row(1, "PURCHASE", 10, -100), row(2, "PURCHASE", 10, -100, waypoint="X1-A-B2"))
    later = T0 + timedelta(minutes=1)
    log = trade_log(bought, {"S-1": ({"IRON": 10}, later)}, [])
    assert [(t.stage, t.net) for t in log] == [("carrying", None), ("abandoned", -100)]
    stale = trade_log(bought, {"S-1": ({}, T0)}, [])
    assert [t.stage for t in stale] == ["carrying", "carrying"]


def test_running_actors_tell_planned_buying_and_selling():
    plan = {"good": "IRON", "units": 20, "buy_market": "X1-A-B1", "sell_market": "X1-A-C1"}
    state = {"kind": "trade", "actor_id": "t", "parent_id": "op", "ship": "S-1", "plan": plan, "selling": False}
    (planned,) = trade_log([], {}, [state])
    assert (planned.stage, planned.operation_id, planned.units) == ("planned", "op", 20)
    bought = rows(row(1, "PURCHASE", 10, -100))
    assert [t.stage for t in trade_log(bought, {}, [state])] == ["buying"]
    (selling,) = trade_log(bought, {}, [{**state, "selling": True}])
    assert (selling.stage, selling.sell_waypoint) == ("selling", "X1-A-C1")


async def test_route_and_tool_filter_and_total_completed_trades():
    async with running_hq() as hq, agent_for(hq) as agent:
        hq.cache.note_ledger([row(1, "PURCHASE", 10, -100), row(2, "SELL", 10, 250, waypoint="X1-C-C1"),
                              row(3, "PURCHASE", 5, -500, good="GOLD", operation="other")], T0)
        body = (await hq.http.get("/trades", params={"stage": "carrying"})).json()
        assert [r["good"] for r in body["rows"]] == ["GOLD"]
        assert body["stages"] == {"carrying": 1, "completed": 1} and body["totals"]["net"] == 150
        only = (await hq.http.get("/trades", params={"system": "X1-C", "operation_id": "op"})).json()
        assert [r["good"] for r in only["rows"]] == ["IRON"]
        later = (T0 + timedelta(seconds=3)).isoformat()
        assert (await hq.http.get("/trades", params={"since": later})).json()["totals"]["trades"] == 0
        assert (await hq.http.get("/trades", params={"stage": "done"})).status_code == 422
        assert (await agent.call("trades", limit=0))["totals"]["net"] == 150


def test_an_older_cache_gains_the_source_column(tmp_path):
    engine = sqlite_engine(tmp_path / "state.db")
    create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE cache.ledger DROP COLUMN source"))
    create_all(engine)
    with Session(engine) as session:
        assert session.execute(select(LedgerRow.source)).all() == []
