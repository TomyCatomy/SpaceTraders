"""The command ship's choice between contracts and trading: the measured rates, the rule, and what it asks for."""
from datetime import timedelta
from types import SimpleNamespace

from support.history import hq_over, ledger_cache
from support.startup import config
from support.startup_obs import NOW, observation, pool, progress

from runtime.cache.reader_ledger import LedgerEntry
from scripts.startup.api import AddMembers, RemoveMembers
from scripts.startup.choice import CONTRACT, TRADE, choose_mode
from scripts.startup.contract_window import ContractWindow, window_of
from scripts.startup.income import Income, contract_rate, offer_margin, trade_rate
from scripts.startup.phases import decide as decide_all
from scripts.startup.progress import Phase

HOUR = timedelta(hours=1)


def entry(minutes: float, amount: int, kind: str = "SELL", actor: str = "p1", actor_kind: str = "multi_ship",
          ship: str | None = "A-3", good: str = "COPPER") -> LedgerEntry:
    return LedgerEntry(at=NOW + timedelta(minutes=minutes), kind=kind, amount=amount, ship=ship, good=good, units=1,
                       waypoint=None, actor_id=actor, actor_kind=actor_kind)


def contract(minutes: float, amount: int, id: str = "C1", kind: str = "CONTRACT") -> LedgerEntry:
    return entry(minutes, amount, kind, "c1", "contract_plan", None, id)


def test_the_contract_rate_counts_whole_contracts_only_over_the_window():
    cfg, now = config(), NOW + 2 * HOUR
    assert contract_rate([], now, cfg) == (None, None)
    open_ = [contract(61, -400, kind="PURCHASE"), contract(70, 10_000)]  # accepted, not fulfilled yet
    assert contract_rate(open_, now, cfg) == (None, None)
    done = [*open_, contract(90, 120_000), contract(100, -9_000, kind="PURCHASE", id="C2")]
    rate, at = contract_rate(done, now, cfg)
    assert at == NOW + timedelta(minutes=90) and round(rate) == round(129_600 / 1800 * 3600)  # span 29 min -> 30
    assert contract_rate(done, NOW + 4 * HOUR, cfg) == (None, None)  # older than the window


async def test_the_trade_rate_is_the_net_per_ship_hour_of_the_pools_trades_once_measured_long_enough():
    cfg, now = config(), NOW + HOUR
    trades = [entry(0, -4_000, "PURCHASE"), entry(10, 9_000), entry(0, -1_000, "PURCHASE", ship="A-4"),
              entry(20, 2_000, ship="A-4"), entry(5, 50_000, actor="other")]
    groups = await hq_over(ledger_cache(trades)).ledger_groups("actor_id", "ship", "kind", since=NOW)
    assert round(trade_rate(groups, "p1", now, cfg)) == 3_000  # 6,000 net over two ship-hours
    assert trade_rate(groups, "p1", NOW + timedelta(minutes=10), cfg) is None  # 20 ship-minutes: too short
    assert trade_rate(groups, "none", now, cfg) is None


def obs_with(mode_rates: Income, **kwargs):
    return observation("FPH", income=mode_rates, **kwargs)


def state(mode: str = CONTRACT, since_minutes: float = -60):
    p = progress(Phase.TRADE)
    p.command_mode, p.command_mode_at = mode, NOW + timedelta(minutes=since_minutes)
    return p


def run(finished_minutes: float | None, actual: int | None, status: str = "done", kind: str = "contract"):
    at = None if finished_minutes is None else NOW + timedelta(minutes=finished_minutes)
    return SimpleNamespace(kind=kind, status=status, actual=actual, finished_at=at)


def window_income(*rows, now_hours: float = 0.0) -> Income:
    return Income(contract_window=window_of(list(rows), NOW + timedelta(hours=now_hours), config()))


def test_a_window_sums_only_completed_contract_runs_that_finished_inside_it():
    cfg = config()
    rows = [run(-60, 9_000), run(-120, -4_000), run(-400, -50_000),  # the last one aged out (5 h = 300 min)
            run(None, -80_000, "open"), run(-30, -80_000, "failed"), run(-30, -80_000, "stopped"),
            run(-30, 700, kind="trade")]
    assert window_of(rows, NOW, cfg) == ContractWindow(2, 5_000)
    assert window_of([], NOW, cfg) == ContractWindow()


def test_a_positive_window_stays_with_contracts_and_so_does_one_without_runs():
    cfg = config()
    plus = choose_mode(obs_with(window_income(run(-10, 20_000), run(-20, -5_000))), state(), cfg)
    assert plus.mode == CONTRACT and "2 completed runs" in plus.text and "net 15,000" in plus.text
    assert choose_mode(obs_with(window_income()), state(), cfg).mode == CONTRACT
    assert choose_mode(obs_with(window_income(run(-10, 0))), state(), cfg).mode == CONTRACT  # break-even stays


def test_a_negative_window_leaves_for_trading_with_the_numbers_in_the_text():
    choice = choose_mode(obs_with(window_income(run(-10, 20_000), run(-20, -30_000))), state(), config())
    assert choice.mode == TRADE and "net -10,000" in choice.text and "2 completed runs" in choice.text


def test_an_unfinished_run_is_ignored_entirely():
    cfg = config()
    open_run = run(None, -90_000, "open")  # its goods are bought, its payment not yet received
    assert choose_mode(obs_with(window_income(open_run)), state(), cfg).mode == CONTRACT
    assert choose_mode(obs_with(window_income(run(-10, 4_000), open_run)), state(), cfg).mode == CONTRACT


def test_runs_that_age_out_of_the_window_bring_the_ship_back_to_contracts():
    cfg, rows = config(), [run(-10, -30_000)]
    losing = state(TRADE, since_minutes=-60)
    assert choose_mode(obs_with(window_income(*rows, now_hours=1)), losing, cfg).mode == TRADE
    later = choose_mode(obs_with(window_income(*rows, now_hours=5.5)), losing, cfg)  # finished 5 h 40 min ago
    assert later.mode == CONTRACT and "no longer lose" in later.text


def test_a_choice_holds_for_the_dwell_time_before_it_can_change():
    cfg, bad = config(), window_income(run(-10, -30_000))
    assert choose_mode(obs_with(bad), state(CONTRACT, since_minutes=-5), cfg).mode == CONTRACT  # dwell 30 min
    assert choose_mode(obs_with(bad), state(CONTRACT, since_minutes=-31), cfg).mode == TRADE
    assert choose_mode(obs_with(window_income()), state(TRADE, since_minutes=-5), cfg).mode == TRADE
    assert choose_mode(obs_with(window_income()), state(TRADE, since_minutes=-31), cfg).mode == CONTRACT


def decide(*args) -> list:
    """The decisions without the routine credits refresh."""
    return [a for a in decide_all(*args) if a.key != "fetch:agent"]


def test_the_command_ship_joins_the_pool_when_trading_and_leaves_it_for_contracts_when_empty():
    cfg, running = config(), pool("A-3")
    trading = state(TRADE)
    income = Income(trade_rate=20_000, contract_window=ContractWindow(1, -5_000))
    join = decide(Phase.TRADE, observation("FPH", income=income, running=[running]), trading, cfg)
    assert isinstance(join[0].command, AddMembers) and join[0].command.ships == ["A-1"]
    busy = observation("FPH", income=income, running=[running], leased={"A-1"})
    assert decide(Phase.TRADE, busy, trading, cfg)[0].waiting  # its contract plan still holds it
    switch = decide(Phase.TRADE, observation("FPH", income=Income(trade_rate=1_000), running=[pool("A-1", "A-3")]),
                    trading, cfg)
    assert switch[0].mode == CONTRACT and isinstance(switch[1].command, RemoveMembers)
    assert switch[1].command.ships == ["A-1"] and switch[1].command.release is True
    full = observation("FPH", income=Income(trade_rate=1_000), running=[pool("A-1", "A-3")])
    full.ships["A-1"] = full.ships["A-1"].model_copy(update={"cargo_units": 5})
    assert decide(Phase.TRADE, full, trading, cfg)[1].waiting


def test_an_open_offers_margin_is_its_payments_less_its_goods_at_the_cheapest_known_prices():
    terms = SimpleNamespace(payment=SimpleNamespace(onAccepted=1_000, onFulfilled=9_000),
                            deliver=[SimpleNamespace(tradeSymbol="COPPER", unitsRequired=40, unitsFulfilled=10)])
    reader = SimpleNamespace(cheapest=lambda good, system: [SimpleNamespace(purchase_price=100)] if good == "COPPER"
                             else [])
    assert offer_margin(SimpleNamespace(terms=terms), reader, "X1-TEST") == 10_000 - 30 * 100
    other = SimpleNamespace(terms=SimpleNamespace(payment=terms.payment, deliver=[
        SimpleNamespace(tradeSymbol="GOLD", unitsRequired=1, unitsFulfilled=0)]))
    assert offer_margin(other, reader, "X1-TEST") is None


def test_the_quote_is_capped_in_the_text_when_nothing_is_measured():
    cfg = config()
    choice = choose_mode(obs_with(Income(trade_quote=736_832, contract_window=ContractWindow(1, -1))),
                         state(since_minutes=-61), cfg)
    assert choice.mode == TRADE and f"{cfg.trade_quote_cap:,.0f}/h (quoted)" in choice.text
    assert cfg.trade_quote_cap < 736_832 * cfg.trade_quote_factor
