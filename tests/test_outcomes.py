"""The opportunity log: the table and its reads, the ledger's operation id, trade rounds, HQ's route and the tool."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import text
from support.contract_plan import plan, world
from support.hq import running_hq
from support.trade import order, seed
from support.trade import world as trade_world

from actors.outcomes import OutcomeLogger
from harness.crash import CrashingTransport, make_api, run_actor
from runtime import db
from runtime.actor import StepContext, current_actor
from runtime.cache import SqlFetchCache
from runtime.ledger import ledger_entries
from runtime.outcomes import close_outcome, note_outcome, summarize
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from runtime.writeback import operation_of

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def row(op: str, amount: int, at: datetime, ship: str = "S1", key: str | None = None) -> dict:
    return {"key": key or f"{op}{at}{amount}", "at": at, "kind": "SELL", "amount": amount, "ship": ship, "good": "X",
            "units": 1, "waypoint": None, "actor_id": "pool", "actor_kind": "multi_ship", "operation_id": op}


def test_a_closed_outcome_takes_its_actual_from_the_ledger_by_operation_and_window():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    cache.note_ledger([row("op1", 700, T0 + timedelta(minutes=1)), row("op1", -200, T0 + timedelta(minutes=2)),
                       row("op2", 999, T0 + timedelta(minutes=2)), row("op1", 50, T0 + timedelta(hours=2))], T0)
    note_outcome(cache, "k1", kind="contract", operation_id="op1", at=T0, expected=400, source="planner",
                 inputs={"a": 1})
    note_outcome(cache, "k1", kind="contract", operation_id="op1", at=T0, expected=600)  # refined while open
    [live] = cache.reader.outcomes(T0 + timedelta(hours=3))
    assert (live.status, live.actual, live.expected, live.source) == ("open", 550, 600, "planner")
    close_outcome(cache, "k1", T0 + timedelta(hours=1))
    close_outcome(cache, "k1", T0 + timedelta(hours=5), "failed")  # a second close changes nothing
    note_outcome(cache, "k1", kind="contract", operation_id="op1", at=T0, expected=1)  # nor does a late estimate
    [done] = cache.reader.outcomes(T0 + timedelta(hours=9))
    assert (done.status, done.actual, done.expected, done.duration_seconds) == ("done", 500, 600, 3_600)
    assert done.error_pct == -16.7


def test_summary_per_kind_and_filters_and_rates_only_estimates():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    cache.note_ledger([row("e1", 1_000, T0 + timedelta(minutes=30)), row("t1", 90, T0)], T0)
    note_outcome(cache, "t", kind="trade", operation_id="t1", at=T0, ship="S1", expected=100)
    close_outcome(cache, "t", T0 + timedelta(minutes=1))
    note_outcome(cache, "e", kind="extraction", operation_id="e1", at=T0, expected_per_hour=1_200, source="model")
    now = T0 + timedelta(hours=1)
    [extraction] = cache.reader.outcomes(now, kind="extraction")
    assert (extraction.expected, extraction.actual) == (1_200, 1_000)  # a rate counts for the time it ran, so far
    close_outcome(cache, "e", now)
    rows = cache.reader.outcomes(now)
    assert {s.kind: (s.count, s.expected, s.actual, s.mean_error_pct) for s in summarize(rows)} == {
        "trade": (1, 100, 90, -10.0), "extraction": (1, 1_200, 1_000, -16.7)}
    assert [r.kind for r in cache.reader.outcomes(now, operation_id="t1")] == ["trade"]
    assert cache.reader.outcomes(now, since=now) == []


def test_a_ledger_table_from_before_gets_the_operation_column(tmp_path):
    engine = db.sqlite_engine(tmp_path / "state.db")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE cache.ledger (id INTEGER PRIMARY KEY, key VARCHAR UNIQUE, at DATETIME, "
                       "kind VARCHAR, amount INTEGER, ship VARCHAR, good VARCHAR, units INTEGER, waypoint VARCHAR, "
                       "actor_id VARCHAR, actor_kind VARCHAR)"))
        c.execute(text("INSERT INTO cache.ledger (key, at, kind, amount, units) VALUES ('old', '2026-01-01', 'SELL', "
                       "5, 1)"))
    store = StateStore(engine)
    cache = SqlFetchCache(store.engine)
    cache.note_ledger([row("op1", 7, T0)], T0)
    assert [(e.amount, e.operation_id) for e in sorted(cache.reader.ledger(), key=lambda e: e.amount)] == [
        (5, None), (7, "op1")]


def test_operation_is_the_root_of_the_actor_running_not_of_the_lender():
    states = {"pool": SimpleNamespace(actor_id="pool", parent_id=None), "plan": SimpleNamespace(actor_id="plan",
                                                                                             parent_id=None),
              "buyer": SimpleNamespace(actor_id="buyer", parent_id="plan")}
    supervisor = SimpleNamespace(get=states.get, leases=SimpleNamespace(holders=lambda _: ["pool"]))
    ctx = SimpleNamespace(supervisor=supervisor)
    token = current_actor.set("buyer")  # a pool ship lent to a contract's buyer: the pool still holds the lease
    try:
        assert operation_of(ctx, "S1") == "plan"
    finally:
        current_actor.reset(token)
    assert operation_of(ctx, "S1") == "pool" and operation_of(SimpleNamespace(supervisor=None), "S1") is None
    assert ledger_entries(None, SimpleNamespace(), None, "plan") == []


async def test_a_contract_run_books_every_movement_to_its_operation():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, plan(contract_id="C1"), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    entries = SqlFetchCache(store.engine).reader.ledger(limit=None)
    assert entries and {e.operation_id for e in entries} == {final.actor_id}


async def test_a_trade_round_is_logged_with_its_plan_and_the_ledgers_actual():
    server, store = trade_world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(burn=False), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    cache = SqlFetchCache(store.engine)
    [trade] = cache.reader.outcomes(server.clock.now())
    assert (trade.kind, trade.status, trade.source, trade.operation_id) == ("trade", "done", "planner",
                                                                           final.actor_id)
    assert trade.expected > 0 and trade.actual is not None
    assert trade.error_pct is not None and "buy_market" in trade.inputs


async def test_hq_serves_the_outcomes_and_the_tool_compacts_them():
    from support.mcp import agent_for
    async with running_hq() as hq, agent_for(hq) as agent:
        now = hq.server.clock.now()
        hq.cache.note_ledger([row("op1", 300, now)], now)
        note_outcome(hq.cache, "k", kind="contract", operation_id="op1", at=now - timedelta(hours=1), expected=400,
                     source="planner")
        close_outcome(hq.cache, "k", now)
        note_outcome(hq.cache, "t", kind="trade", operation_id="op2", at=now, ship="S1", expected=10)
        body = (await hq.http.get("/opportunities/outcomes", params={"kind": "contract"})).json()
        assert [r["key"] for r in body["rows"]] == ["k"] and body["cut"] is False
        assert body["summary"][0]["mean_error_pct"] == -25.0
        assert len((await hq.http.get("/opportunities/outcomes", params={"hours": 24})).json()["rows"]) == 2
        compact = await agent.call("outcomes", operation_id="op1")
        assert compact["cols"][1] == "kind" and compact["rows"][0][1:3] == ["contract", "op1"]
        assert compact["summary"][0]["kind"] == "contract" and compact["rows"][0][5:8] == [400, 300, -25.0]


async def test_the_logger_opens_a_contract_with_its_margin_and_closes_it_with_the_ledgers_net():
    server, store = world(), StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    ctx = StepContext(make_api(CrashingTransport(server, None, "before")), server.clock, cache=cache)
    async with Supervisor(ctx, store) as supervisor:
        OutcomeLogger(supervisor).start()
        state = plan(contract_id="C1")
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    [row_] = cache.reader.outcomes(server.clock.now(), kind="contract")
    assert (row_.operation_id, row_.status, row_.source) == (final.actor_id, "done", "planner")
    assert '"on_fulfilled"' in row_.inputs and row_.expected == final.expected_margin
    assert row_.actual == server.snapshot()["credits"] - 100_000
