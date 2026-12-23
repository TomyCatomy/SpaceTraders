"""The trading and contracts budget: cargo room x average traded price, less the cost of what is aboard."""
from types import SimpleNamespace as NS

from support.startup_obs import NOW, observation

from scripts.startup.config import StartupConfig
from scripts.startup.trade_budget import traders, trading_budget


def _buy(ship, good, units, price, kind="multi_ship"):
    return NS(kind="PURCHASE", ship=ship, good=good, units=units, amount=-units * price, actor_kind=kind)


def _reader(entries, aboard, sells=0, listed=()):
    cargo = {s: NS(value=NS(cargo=NS(capacity=40, inventory=[NS(symbol=g, units=n) for g, n in load])))
             for s, load in aboard.items()}
    market = NS(market=NS(tradeGoods=[NS(symbol="IRON", sellPrice=sells)]))
    return NS(ledger=lambda since, limit=None: entries, ship=cargo.get, market=lambda _: market,
              system_prices=lambda _: [NS(good=g, purchase_price=c) for g, c in listed])


def _cash(obs, reader):
    spec = trading_budget(obs, reader)
    return None if spec is None else spec.cash_target


def test_room_times_price_less_the_goods_aboard_and_a_feeder_load_only_at_a_profit():
    obs = observation("FPHH")
    obs.now = NOW
    command = obs.command_ship()
    assert traders(obs) == [command]
    room = obs.ships[command].cargo_capacity
    entries = [_buy(command, "GOLD", 10, 2_000), _buy("A-9", "IRON", 5, 100, kind="supply_plan")]
    assert _cash(obs, _reader(entries, {command: [("GOLD", 10)]})) == room * 2_000 - 20_000
    assert _cash(obs, _reader(entries, {})) == room * 2_000
    assert _cash(obs, _reader([], {})) is None
    assert _cash(obs, _reader([], {}, listed=[("FUEL", 9), ("GOLD", 1_000), ("IRON", 100)])) == room * 550
    obs.running = [NS(kind="supply_plan", ship="A-3", market="M")]
    entries[1] = _buy("A-3", "IRON", 5, 100, kind="supply_plan")
    loaded = {"A-3": [("IRON", 5)]}
    assert _cash(obs, _reader(entries, loaded, sells=150)) == room * 2_000 - 500
    assert _cash(obs, _reader(entries, loaded, sells=90)) == room * 2_000


def test_the_startup_run_keeps_no_cash_reserve_beside_the_trading_budget():
    cfg = StartupConfig()
    assert (cfg.contract_reserve, cfg.trade_reserve, cfg.gate_reserve) == (0, 0, 0)
