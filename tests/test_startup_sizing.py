"""The trade pool's size and the extraction's transports follow what completed trades and sales show."""
import json
from datetime import timedelta

from support.startup import config
from support.startup_obs import NOW, observation, pool, progress

from actors.extraction import ExtractionState, SiteSpec
from scripts.common.api import AddMembers, LedgerEntry, RemoveMembers, TradeRound
from scripts.common.earning.haul import Haul
from scripts.common.earning.haul import measure as measure_haul
from scripts.common.earning.sizing import Sizing, measure
from scripts.startup.phases.pool_size import resize
from scripts.startup.phases.refill import refill
from scripts.startup.phases.transports import transports
from scripts.startup.progress import Phase

TRADERS = ("A-3", "A-4", "A-5", "A-6", "A-7")


def _round(ship: str, minute: int, minutes: int, actual: int, good: str) -> TradeRound:
    start = NOW + timedelta(minutes=minute)
    return TradeRound(ship=ship, started_at=start, finished_at=start + timedelta(minutes=minutes), actual=actual,
                      inputs=json.dumps({"good": good, "buy_market": "B", "sell_market": "S"}))


def _rounds(rich: int, poor: int) -> list[TradeRound]:
    """Over an hour: `rich` ships trading all of it at 60,000/h, `poor` ones at 600/h."""
    return [_round(f"S{n}", minute, 10, 10_000 if n < rich else 100, f"G{n}")
            for n in range(rich + poor) for minute in range(0, 60, 10)]


def _sizing(values: tuple[float, ...], grow: int, keep: int) -> Sizing:
    return Sizing(values, grow, keep, 0.5, 10_000.0, 0.5, keep, 20)


def test_only_ships_that_add_more_than_the_floor_are_kept_whatever_the_fleet():
    for ships in (3, 9):
        seen = measure(_rounds(3, ships - 3), NOW + timedelta(hours=1), ships, config(size_busy_share=1.0))
        assert seen.grow == seen.keep == 3
    assert seen.marginal(1) > 50_000 and seen.marginal(8) < 1_000 and seen.marginal(20) == 0
    assert measure(_rounds(1, 0)[:5], NOW + timedelta(hours=1), 5, config()) is None  # too few rounds


def _judged(seen: Sizing, **kwargs):
    obs = observation("FPHHHHH", running=[pool(*TRADERS)], leased=set(TRADERS), **kwargs)
    obs.sizing = seen
    return obs


def test_the_size_moves_one_ship_an_interval_and_stays_between_grow_and_keep():
    cfg, run = config(), progress(Phase.GATE)
    obs = _judged(_sizing((1e4,) * 3, grow=2, keep=3))
    [line] = resize(obs, run, cfg, Phase.GATE)
    assert run.pool_size == 4 and "size 4" in line.text
    assert resize(obs, run, cfg, Phase.GATE) == []  # within the interval
    obs.now += timedelta(seconds=cfg.size_interval)
    obs.sizing = _sizing((1e4,) * 4, grow=3, keep=4)
    resize(obs, run, cfg, Phase.GATE)
    assert run.pool_size == 4  # between grow and keep: it stays


def test_over_its_size_an_idle_empty_ship_leaves_and_one_with_goods_stays():
    obs = _judged(_sizing((1e4,) * 3, 3, 3))
    obs.running = [obs.running[0].model_copy(update={"idle": ["A-7", "A-6"]})]
    obs.ships["A-7"].cargo_units = 10
    run = progress(Phase.GATE)
    run.pool_size = obs.pool_size = 3
    [leave] = refill(obs, run, config(), Phase.GATE)
    assert isinstance(leave.command, RemoveMembers) and leave.command.ships == ["A-6"] and leave.command.finish_task


def test_a_held_ship_is_never_put_back_into_the_pool():
    obs = observation("FPHHHHHH", running=[pool(*TRADERS)], leased=set(TRADERS), held={"A-8"})
    run = progress(Phase.GATE, extraction_started=NOW)
    assert not any(isinstance(a.command, AddMembers) and a.command.ships == ["A-8"]
                   for a in refill(obs, run, config(), Phase.GATE))


def _sale(minute: int, ship: str, waypoint: str, units: int, price: int) -> LedgerEntry:
    return LedgerEntry(at=NOW + timedelta(minutes=minute), kind="SELL", amount=units * price, ship=ship,
                       good="LIQUID_NITROGEN", units=units, waypoint=waypoint, actor_id="e", actor_kind="extraction")


def _extraction(transports_: list[str]):
    site = SiteSpec(waypoint="X1-TEST-GAS", mode="SIPHON", extractors=["A-6"], sell_at=["X1-TEST-GAS"])
    return ExtractionState(sites=[site], transports=transports_)


def test_the_dumped_units_and_the_price_difference_are_what_a_transport_is_worth():
    obs = observation("FPHHHHHHH", running=[_extraction(["A-9"])])
    [op] = obs.of_kind("extraction")
    entries = [_sale(m, "A-9", "M", 40, 32) for m in (0, 30)] + [_sale(m, "A-6", "X1-TEST-GAS", 100, 2)
                                                                 for m in (0, 30)]
    seen = measure_haul(entries, op, obs.ships, NOW + timedelta(hours=1), config(), 40)
    assert (seen.dumped, seen.hauled, seen.margin) == (200, 80, 30)
    assert 0 < seen.add() < 80 * 30  # one more carries what the best one does, at a lower price


def test_a_spare_ship_joins_while_it_adds_and_one_leaves_for_better_trades():
    haul = Haul(dumped=200, hauled=80, margin=30, throughput=80, fuel=0, ships=2, impact=0.5)
    obs = observation("FPHHHHHHH", running=[pool("A-3"), _extraction(["A-8", "A-9"])], leased={"A-3", "A-8", "A-9"})
    obs.haul, obs.sizing, obs.pool_size = haul, _sizing((1e4,), 1, 1), 1
    cfg, run = config(), progress(Phase.GATE)
    [join] = transports(obs, run, cfg, Phase.GATE)  # 1,200/h: under a drone's rate, more than trading adds (0)
    assert isinstance(join.command, AddMembers) and join.command.role == "transport"
    run.attempts["transports"] = obs.now - timedelta(seconds=cfg.size_interval)
    assert transports(obs, run, cfg, Phase.GATE) == []  # the last one must show in the sales first
    obs.pool_size, obs.sizing = 2, _sizing((1e4, 5e4), 2, 2)
    obs.haul = Haul(dumped=0, hauled=80, margin=30, throughput=80, fuel=0, ships=2, impact=0.5)
    [leave] = transports(obs, progress(Phase.GATE), cfg, Phase.GATE)
    assert isinstance(leave.command, RemoveMembers) and leave.command.ships[0] in ("A-8", "A-9")


def test_a_trade_round_under_way_is_the_last_of_a_ship_told_to_leave():
    from actors.trade import TradeState
    idle = TradeState(ship="A-3", rounds=None)
    assert not idle.stop_after_task() and idle.rounds is None
    loaded = TradeState(ship="A-3", rounds=None, cargo={"IRON": 5})
    assert loaded.stop_after_task() and loaded.rounds == loaded.rounds_done + 1
    assert loaded.stop_after_task() and loaded.rounds == loaded.rounds_done + 1


def test_a_feed_borrows_no_ship_the_pools_measured_size_wants():
    from scripts.startup.phases.feed_crew import _borrow
    from scripts.startup.plan import Feed
    obs = observation("FPHHHHH", running=[pool(*TRADERS)], leased=set(TRADERS))
    obs.running = [obs.running[0].model_copy(update={"idle": ["A-7"]})]
    target = Feed(market="M", good="IRON", material="FAB_MATS", depth=0, source="buy")
    obs.pool_size = len(TRADERS)
    assert _borrow(obs, progress(Phase.GATE), config(), target, True) is None
    obs.pool_size = len(TRADERS) - 1
    assert _borrow(obs, progress(Phase.GATE), config(), target, True).borrow == "A-7"
