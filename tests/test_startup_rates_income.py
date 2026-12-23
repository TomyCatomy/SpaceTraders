"""TradeRate and FeedRate from the ledger: whole cycles per pool ship, net cost per unit fed."""
from datetime import timedelta

from support.history import hq_over, ledger_cache
from support.startup_obs import NOW

from runtime.cache.reader_ledger import LedgerEntry
from scripts.startup.api import history
from scripts.startup.plan import BUY, EXTRACT, Feed
from scripts.startup.rates.feed import estimate_feeding, feed_rates
from scripts.startup.rates.trade import estimate_trade, trade_rate


def entry(minutes, amount, kind=None, ship="S1", actor="multi_ship", good="G", units=10, waypoint="M",
          operation="pool"):
    return LedgerEntry(at=NOW + timedelta(minutes=minutes), kind=kind or ("SELL" if amount > 0 else "PURCHASE"),
                       amount=amount, ship=ship, good=good, units=units, waypoint=waypoint, actor_id=operation,
                       actor_kind=actor, operation_id=operation)


def test_trade_counts_whole_cycles_from_sale_to_sale():
    entries = [entry(0, 500),  # its purchase was before the window: not counted
               entry(30, -100), entry(30, -10, good="FUEL", kind="PURCHASE"), entry(60, 400), entry(60, 100),
               entry(70, -100), entry(120, 300),
               entry(130, -999)]  # still aboard
    got = estimate_trade(entries, 4)
    assert (got.ships, got.samples) == (4, 2)
    assert got.per_ship_hour == (400 + 100 - 110 + 200) / 2  # two hours: minute 0 to 120


def test_the_least_profitable_pool_ship_is_reported_apart_from_the_average():
    def cycle(ship, net):
        return [entry(0, 1, ship=ship), entry(30, -100, ship=ship), entry(60, 100 + net, ship=ship)]

    entries = cycle("S1", 900) + cycle("S2", 100) + cycle("GONE", -50)
    got = estimate_trade(entries, 2, members=["S1", "S2"])
    assert got.least_ship_hour == 100 and got.per_ship_hour > got.least_ship_hour
    assert estimate_trade(entries, 2).least_ship_hour == -50


def test_trade_leaves_out_time_lent_to_others():
    entries = [entry(0, 500), entry(10, -100), entry(40, 300),
               entry(100, -5000, actor="contract_plan"),  # borrowed: its money and time are not the pool's
               entry(110, -100), entry(130, 300)]
    got = estimate_trade(entries, 1)
    assert got.samples == 2 and got.per_ship_hour == 400 / (70 / 60)  # 0..40 and 100..130


def test_trade_needs_enough_ship_time():
    assert estimate_trade([entry(0, 1), entry(1, -1), entry(20, 5)], 1) is None
    assert estimate_trade([entry(0, -100), entry(90, 300)], 1) is None  # nothing anchors the only sale
    assert estimate_trade([], 3) is None


TARGETS = [Feed("F", "IRON", BUY, "FAB_MATS"), Feed("H", "IRON_ORE", EXTRACT, "FAB_MATS")]


def _fed(amount, good, units, waypoint, operation, kind=None):
    return entry(0, amount, kind, actor="supply_plan", good=good, units=units, waypoint=waypoint, operation=operation)


def test_feed_cost_is_the_net_loss_per_unit_delivered():
    entries = [_fed(-400, "IRON", 40, "B", "a"), _fed(200, "IRON", 40, "F", "a"),
               _fed(-30, "FUEL", 1, "B", "a", "PURCHASE"),
               _fed(-999, "IRON", 40, "B", "open"),  # bought, not delivered yet: only its price counts
               _fed(90, "IRON_ORE", 20, "H", "b"),  # mined: nothing paid
               _fed(50, "OTHER", 5, "F", "c"), entry(0, 10_000, good="IRON", waypoint="F")]  # not feeding
    got = estimate_feeding(entries, TARGETS)
    assert list(got) == ["FAB_MATS"]
    paid = (400 + 999) / 80 * 40
    assert got["FAB_MATS"].cost_per_unit == (paid + 30 - 200 - 90) / 60
    assert (got["FAB_MATS"].recovery_gain, got["FAB_MATS"].samples) == (0.0, 0)


def test_nothing_delivered_gives_no_rate():
    assert estimate_feeding([_fed(-400, "IRON", 40, "B", "a")], TARGETS) == {}


async def test_hq_is_asked_for_the_whole_window_only():
    sold = [entry(-400, 500), entry(-50, -100), entry(-10, 4000)]  # the first one is older than any window
    hq = hq_over(ledger_cache(sold))
    assert len(await hq.ledger(since=NOW - timedelta(hours=6))) == 2
    assert await trade_rate(hq, 3, NOW, timedelta(minutes=5)) is None
    plan = type("Plan", (), {"materials": []})()
    assert await feed_rates(hq, plan, NOW) == {}


async def test_more_rows_than_one_answer_are_read_in_pages(monkeypatch):
    monkeypatch.setattr(history, "LEDGER_PAGE", 2)
    hq = hq_over(ledger_cache([entry(-n, n + 1) for n in range(5)]))
    assert [e.amount for e in await hq.ledger()] == [1, 2, 3, 4, 5]
