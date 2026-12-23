"""The market rate estimator: the pure fit on made-up price paths, and market_rate over a reader."""
import math
from datetime import UTC, datetime, timedelta

import pytest
from support.history import hq_over, ledger_cache

from runtime.cache.reader_history import PricePoint
from runtime.cache.reader_ledger import LedgerEntry
from runtime.cache_tables import PriceHistoryRow
from scripts.startup.rates.market import market_rate
from scripts.startup.rates.market_fit import DEFAULT_RECOVERY, DEFAULT_STEP, Seen, fit

T0 = datetime(2026, 1, 1, tzinfo=UTC)
RESTING = 1000


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def bought(minutes: float, price: float, units: int = 20) -> Seen:
    return Seen(at(minutes), price, units=units)


def read(minutes: float, price: float, volume: int = 20) -> Seen:
    return Seen(at(minutes), price, volume)


def path(step: float, rate: float, cycles: int = 6) -> list[Seen]:
    """One lot bought every hour, the price recovering at `rate` in between."""
    seen, price = [read(0, RESTING)], float(RESTING)
    for i in range(cycles):
        seen.append(bought(60 * i + 1, price))
        price *= 1 + step
        seen.append(read(60 * i + 1.1, price))
        price = RESTING + (price - RESTING) * math.exp(-rate * 59.9 / 60)
        seen.append(read(60 * i + 61, price))
    return seen


def test_recovers_step_and_rate_of_a_clean_path():
    result = fit(path(0.12, 0.5, cycles=8), RESTING)
    assert result.step == pytest.approx(0.12, abs=0.005)
    assert result.recovery == pytest.approx(0.5, abs=0.03)
    assert result.samples == 16


def test_no_purchases_gives_defaults():
    result = fit([read(0, RESTING), read(60, RESTING)], RESTING)
    assert (result.step, result.recovery, result.samples) == (DEFAULT_STEP, DEFAULT_RECOVERY, 0)


def test_one_wild_reading_does_not_move_the_median():
    seen = path(0.12, 0.5, cycles=8)
    seen[5] = read(61.1, 5000)  # the read after the second purchase
    assert fit(seen, RESTING).step == pytest.approx(0.12, abs=0.005)


def test_little_data_leans_on_the_default():
    result = fit([read(0, 1000), bought(1, 1000), read(1.1, 1300)], RESTING)
    assert DEFAULT_STEP < result.step < 0.3


def test_partial_lot_is_scaled_and_tiny_one_ignored():
    half = fit([read(0, 1000), bought(1, 1000, units=10), read(1.1, 1000 * 1.1**0.5)], RESTING)
    assert half.step == pytest.approx((0.1 + DEFAULT_STEP) / 2)
    assert fit([read(0, 1000), bought(1, 1000, units=2), read(1.1, 1200)], RESTING).samples == 0


def test_late_price_and_volume_change_measure_no_step():
    assert fit([read(0, 1000), bought(1, 1000), read(30, 1100)], RESTING).step == DEFAULT_STEP
    assert fit([read(0, 1000), bought(1, 1000), read(1.1, 900, volume=25)], RESTING).samples == 0


def test_volume_change_ends_an_idle_stretch():
    seen = [read(0, 2000), read(60, 1000 + 1000 * math.exp(-0.6)), read(61, 1100, volume=25)]
    assert fit(seen, RESTING).recovery == pytest.approx((0.6 + DEFAULT_RECOVERY * 0.5) / 1.5)


def test_back_to_back_purchases_measure_the_step_from_the_prices_paid():
    seen = [read(0, 1000), bought(1, 1000), bought(1.01, 1100), read(1.02, 1210)]
    assert fit(seen, RESTING).step == pytest.approx((0.1 * 2 + DEFAULT_STEP) / 3)


def point(minutes: float, price: int) -> PricePoint:
    return PricePoint(market="M", good="G", at=at(minutes), purchase_price=price, sell_price=price // 2,
                      trade_volume=20, supply=None, activity=None)


def purchase(minutes: float, price: int) -> LedgerEntry:
    return LedgerEntry(at=at(minutes), kind="PURCHASE", amount=-20 * price, ship="S", good="G", units=20,
                       waypoint="M", actor_id=None, actor_kind=None)


def hq(points, entries):
    cache = ledger_cache(entries)
    with cache.engine.begin() as connection:
        for p in points:
            connection.execute(PriceHistoryRow.__table__.insert().values(system="X1", **p.model_dump()))
    return hq_over(cache)


async def test_market_rate_reads_the_history_and_lifts_an_unread_purchase():
    reads = hq([point(0, 1000), point(1.1, 1100)], [purchase(1, 1000), purchase(2, 1100)])
    rate = await market_rate(reads, "G", "M", RESTING, at(10))
    assert (rate.price, rate.lot, rate.resting, rate.samples) == (round(1100 * (1 + rate.step)), 20, RESTING, 1)


async def test_market_rate_is_none_for_a_market_never_read():
    assert await market_rate(hq([], []), "G", "M", RESTING, at(0)) is None
