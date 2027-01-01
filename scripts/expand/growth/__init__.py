"""
Where the earnings are invested (docs/design/growth.md). In order of money: exploring's hourly allowance
(`explore_budget`), shuttles until the first freighter (`../markets/shuttle.py`), another allowance for exploring
(`drop`), a top-up of it from leftover earnings while no freighter seller is known or in the explore mode (`topup`,
`earned`), freighters (`buy`, paced by `pace`, ranked by `rank`, delivered away from their seller only as `spread`
says, ordered by `buy_order`, their yards' prices kept fresh by `yards`, a probe kept at each by `stationing`). After
the first freighter `shed` (with `sell` and `contracts`) sells shuttles while the request limit is reached. Each tick
`watch` measures the freighters and settles the mode: buy, explore only, or stop all investment (`verdict`).
`metrics`: the pure sums.
"""
from scripts.expand.growth.buy import buy_freighters, note_order, owned
from scripts.expand.growth.drop import drop_explore
from scripts.expand.growth.explore_budget import NAME as EXPLORE_BUDGET
from scripts.expand.growth.shed import shed_shuttles
from scripts.expand.growth.stationing import station_probes
from scripts.expand.growth.topup import top_up
from scripts.expand.growth.verdict import EXPLORE, HALT
from scripts.expand.growth.watch import watch
from scripts.expand.growth.yards import keep_yard_prices

__all__ = ["EXPLORE", "EXPLORE_BUDGET", "HALT", "buy_freighters", "drop_explore", "keep_yard_prices", "note_order",
           "owned", "shed_shuttles", "station_probes", "top_up", "watch"]
