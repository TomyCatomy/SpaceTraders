"""The command ship's choice between contracts and trading: the measured rates, the rule, and what it asks for."""
from datetime import timedelta
from types import SimpleNamespace

from support.startup import config
from support.startup_obs import NOW, observation, pool, progress

from runtime.cache.reader_ledger import LedgerEntry
from runtime.control import AddMembers, RemoveMembers
from scripts.startup.choice import CONTRACT, TRADE, choose_mode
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


def test_the_trade_rate_is_the_net_per_ship_hour_of_the_pools_trades_once_measured_long_enough():
    cfg, now = config(), NOW + HOUR
    trades = [entry(0, -4_000, "PURCHASE"), entry(10, 9_000), entry(0, -1_000, "PURCHASE", ship="A-4"),
              entry(20, 2_000, ship="A-4"), entry(5, 50_000, actor="other")]
    assert round(trade_rate(trades, "p1", now, cfg)) == 3_000  # 6,000 net over two ship-hours
    assert trade_rate(trades, "p1", NOW + timedelta(minutes=10), cfg) is None  # 20 ship-minutes: too short
    assert trade_rate(trades, "none", now, cfg) is None


def obs_with(mode_rates: Income, **kwargs):
    return observation("FPH", income=mode_rates, **kwargs)


def state(mode: str = CONTRACT, since_minutes: float = -60, rate: float | None = None,
          rate_minutes: float | None = None):
    p = progress(Phase.TRADE)
    p.command_mode, p.command_mode_at = mode, NOW + timedelta(minutes=since_minutes)
    p.contract_rate = rate
    p.contract_rate_at = None if rate_minutes is None else NOW + timedelta(minutes=rate_minutes)
    return p


def test_contracts_are_kept_while_ahead_and_while_the_first_is_still_measured():
    cfg = config()
    measuring = choose_mode(obs_with(Income(trade_quote=100_000)), state(), cfg)
    assert measuring.mode == CONTRACT and "measuring" in measuring.text
    ahead = Income(contract_rate=60_000, contract_at=NOW, trade_quote=40_000)  # trading 20,000/h quoted
    assert choose_mode(obs_with(ahead), state(), cfg).mode == CONTRACT
    close = Income(contract_rate=24_000, contract_at=NOW, trade_quote=40_000)  # 24,000 against 20,000: no flapping
    assert choose_mode(obs_with(close), state(), cfg).mode == CONTRACT
    timed_out = state(since_minutes=-cfg.choice_window / 60 - 1)
    assert choose_mode(obs_with(Income(trade_quote=100_000)), timed_out, cfg).mode == TRADE


def test_trading_is_chosen_when_it_earns_more_than_contracts_and_measured_beats_quoted():
    cfg = config()
    slow = Income(contract_rate=10_000, contract_at=NOW, trade_rate=20_000)
    choice = choose_mode(obs_with(slow), state(), cfg)
    assert choice.mode == TRADE and "10,000" in choice.text and "20,000" in choice.text and "measured" in choice.text
    measured = Income(contract_rate=10_000, contract_at=NOW, trade_quote=400_000, trade_rate=5_000)
    assert choose_mode(obs_with(measured), state(), cfg).mode == CONTRACT  # worn down: 5,000 measured, not 200,000
    assert choose_mode(obs_with(Income(contract_rate=0.0, contract_at=NOW)), state(), cfg).mode == CONTRACT  # no route


def test_while_trading_contracts_return_when_ahead_with_a_good_margin_or_after_the_retry_pause():
    cfg, trading = config(), Income(trade_rate=20_000)
    held = state(TRADE, rate=10_000, rate_minutes=-30)
    assert choose_mode(obs_with(trading), held, cfg).mode == TRADE
    assert choose_mode(obs_with(Income(trade_rate=7_000)), held, cfg).mode == CONTRACT  # 10,000 > 7,000 x 1.25
    assert choose_mode(obs_with(Income(trade_rate=20_000, margin=6_000)), held, cfg).mode == CONTRACT  # > 20,000 / 4
    assert choose_mode(obs_with(Income(trade_rate=20_000, margin=4_000)), held, cfg).mode == TRADE
    stale = state(TRADE, rate=10_000, rate_minutes=-cfg.contract_retry / 60 - 1)
    retry = choose_mode(obs_with(trading), stale, cfg)
    assert retry.mode == CONTRACT and "again" in retry.text


def decide(*args) -> list:
    """The decisions without the routine credits refresh."""
    return [a for a in decide_all(*args) if a.key != "fetch:agent"]


def test_the_command_ship_joins_the_pool_when_trading_and_leaves_it_for_contracts_when_empty():
    cfg, running = config(), pool("A-3")
    trading = state(TRADE, rate=10_000, rate_minutes=-30)
    income = Income(trade_rate=20_000)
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


def test_a_huge_unmeasured_quote_does_not_take_the_ship_from_measured_contracts():
    cfg = config()
    live = Income(contract_rate=174_078, contract_at=NOW, trade_quote=736_832)  # the live case
    choice = choose_mode(obs_with(live), state(), cfg)
    assert choice.mode == CONTRACT and "only quoted" in choice.text
    slow = Income(contract_rate=10_000, contract_at=NOW, trade_quote=40_000)  # even a quote that is ahead
    assert choose_mode(obs_with(slow), state(), cfg).mode == CONTRACT


def test_measured_trading_that_is_ahead_still_switches():
    live = Income(contract_rate=100_000, contract_at=NOW, trade_quote=736_832, trade_rate=150_000)
    assert choose_mode(obs_with(live), state(), config()).mode == TRADE


def test_with_nothing_measured_the_quote_is_capped():
    cfg = config()
    timed_out = state(since_minutes=-cfg.choice_window / 60 - 1)
    choice = choose_mode(obs_with(Income(trade_quote=736_832)), timed_out, cfg)
    assert choice.mode == TRADE and f"{cfg.trade_quote_cap:,.0f}/h (quoted)" in choice.text
    assert cfg.trade_quote_cap < 736_832 * cfg.trade_quote_factor
