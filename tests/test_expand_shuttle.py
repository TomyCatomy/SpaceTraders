"""Rule 2: a shuttle only before the first freighter, with no trader idle, under the limit, one an hour."""
from datetime import timedelta
from types import SimpleNamespace

from support.growth import CFG, NOW, Hq, group, look, progress, ship

from scripts.expand import ExpandConfig
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.shuttle import may_buy_shuttle


def _markets(spare=()):
    return Markets(look(ship("S", 40)), {"X1-H": SystemTrade("X1-H", quote=1.0, spare=list(spare))})


async def test_every_condition_of_rule_two():
    state, hq = progress(), Hq()
    assert await may_buy_shuttle(hq, _markets(), state, CFG)
    assert not await may_buy_shuttle(hq, _markets(spare=["S"]), state, CFG)
    assert not await may_buy_shuttle(hq, _markets(), progress(idle_traders=1), CFG)
    assert not await may_buy_shuttle(hq, _markets(), state, ExpandConfig(buy_traders=False))
    hq.share = 0.9
    assert not await may_buy_shuttle(hq, _markets(), state, CFG)
    hq.share = 0.0
    state.growth.freighter_at = NOW - timedelta(days=1)
    assert not await may_buy_shuttle(hq, _markets(), state, CFG)


async def test_one_bought_in_the_last_hour_is_enough():
    hq, asked = Hq(), []

    async def groups(*group_by, since=None):
        asked.append(since)
        return [group(units=1, kind="SHIP_PURCHASE", good=CFG.trader_type)]

    hq.ledger_groups = groups
    assert not await may_buy_shuttle(hq, _markets(), progress(), CFG)
    assert asked == [NOW - timedelta(hours=1)]
    hq.groups = [SimpleNamespace(keys={"kind": "SHIP_PURCHASE", "good": "SHIP_PROBE"}, units=3)]
    del hq.ledger_groups
    assert await may_buy_shuttle(hq, _markets(), progress(), CFG)
